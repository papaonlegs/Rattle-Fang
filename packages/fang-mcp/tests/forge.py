"""Independent loopback checks for the opt-in tools-only wire profile."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time


def check(ok, label):
    if not ok:
        raise AssertionError(label)


@contextmanager
def serve(binary, profile="full"):
    child = subprocess.Popen([binary, profile], stdout=subprocess.PIPE)
    try:
        port = int(child.stdout.readline())
        yield child, ("127.0.0.1", port)
    finally:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        child.stdout.close()


def exchange(address, body, who="reader", expected=200, headers=None, verb="POST", path="/mcp"):
    fields = {"Content-Type": "application/json", **(headers or {})}
    if who:
        fields["Authorization"] = "Bearer " + who
    conn = HTTPConnection(*address, timeout=12)
    try:
        conn.request(verb, path, body, fields)
        reply = conn.getresponse()
        data = reply.read()
        check(reply.status == expected, f"{path} expected {expected}, got {reply.status}")
        if path == "/mcp":
            check(reply.getheader("Cache-Control") == "private, no-store", "cache")
            check(len(data) <= 1048576, "oversize response")
            if expected == 401:
                check(reply.getheader("WWW-Authenticate") == "Bearer", "challenge")
        return data
    finally:
        conn.close()


def rpc(address, method, params=None, credential="reader", expected=200, ident="test", headers=None):
    msg = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        msg["params"] = params
    body = exchange(address, json.dumps(msg), credential, expected, headers)
    if expected != 200:
        check(not body, "unexpected body after refusal")
        return
    reply = json.loads(body)
    check(reply["id"] == ident and reply["jsonrpc"] == "2.0", "rpc identity")
    return reply["result"]


def call(address, name, args=None, who="reader", failed=False):
    result = rpc(address, "tools/call", {"name": name, "arguments": args or {}}, who)
    check(result["isError"] is failed, name)
    [part] = result["content"]
    check(part["type"] == "text", "content type")
    return part["text"]


def verify(address):
    # Check all supported versions independently of the downstream sequence.
    rpc(address, "tools/list", credential=None, expected=401)
    rpc(address, "tools/list", headers={"Origin": "https://invalid.example"}, expected=403)
    for version in ("2025-11-25", "2025-03-26", "2025-06-18"):
        hello = rpc(address, "initialize", {"protocolVersion": version, "capabilities": {},
                                           "clientInfo": {"name": "smoke", "version": "1"}})
        check(hello["protocolVersion"] == version and hello["capabilities"] == {"tools": {}}, "initialize")
        check(hello["serverInfo"] == {"name": "Forge demo", "version": "0.1.0"}, "identity")
        check("Never repeat" in hello["instructions"], "instructions")
        ro = rpc(address, "tools/list")["tools"]
        check(len(ro) == 30 and all(t["annotations"]["readOnlyHint"] for t in ro), "reads")
        check({"tree", "pull", "issue", "runs", "manual_help", "board"} <= {t["name"] for t in ro}, "catalog")
        check(not exchange(address, '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                           expected=202), "notification")
        check(rpc(address, "ping", ident=17, headers={"MCP-Protocol-Version": version}) == {}, "ping")
    rpc(address, "ping", expected=400, headers={"MCP-Protocol-Version": "2000-01-01"})
    rpc(address, "ping", expected=400, ident=True)
    full = {row["name"]: row for row in rpc(address, "tools/list", credential="writer")["tools"]}
    check(len(full) == 55 and not full["create_issue"]["annotations"]["readOnlyHint"], "writes")
    schema = full["issue"]["inputSchema"]
    check(schema["additionalProperties"] is False and schema["required"] == ["owner", "repo", "number"], "required")
    check(schema["properties"]["number"] == {"type": "integer", "minimum": 1}, "min")
    args = {"owner": "alice", "repo": "Demo.v1", "number": 2}
    check(call(address, "issue", args) == "alice/Demo.v1/2:0:", "typed")
    check(call(address, "issue", dict(args, page=1, comment="ok")) == "alice/Demo.v1/2:1:ok", "optional")
    hidden = call(address, "create_issue", args, failed=True)
    check(hidden == call(address, "private_name", failed=True), "hidden action")
    check("delete_issue" not in full and "browser" in call(address, "delete_issue", failed=True), "manual")
    for bad in [{}, dict(args, unknown="x"), dict(args, number=0), dict(args, owner=7),
                dict(args, page=-1), dict(args, number="2"), dict(args, number=True),
                dict(args, comment=None), dict(args, number=1.5), ["bad"]]:
        call(address, "create_issue", bad, "writer", True)
    duplicate = (r'{"jsonrpc":"2.0","method":"tools/call","id":9,"params":{"name":"create_issue",'
                 r'"arguments":{"owner":"alice","repo":"demo","number":1,"n\u0075mber":2}}}')
    check(json.loads(exchange(address, duplicate, "writer"))["result"]["isError"] is True, "duplicate")
    exchange(address, duplicate.replace('"id":9,', ''), "writer", 400)
    check(call(address, "health") == "0", "invalid write dispatched")
    check(call(address, "create_issue", args, "writer") == "alice/Demo.v1/2:0:", "write")
    check(call(address, "health") == "1", "write repeated")
    check("Review" in call(address, "public", failed=True), "public text")
    check(call(address, "too_long", failed=True) == call(address, "fail", failed=True), "redaction")
    value = "x" * 49152
    check(call(address, "echo", {"input": value}) == value, "upload boundary")
    call(address, "echo", {"input": value + "x"}, failed=True)
    check(call(address, "output", {"input": "near"}) == '"' * 524224, "escaped response")
    call(address, "output", {"input": "over"}, failed=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        identities = list(pool.map(lambda who: call(address, "identity", who=who), ["reader", "writer"] * 15))
        check(identities == ["7-1", "7-2"] * 15, "per-request credential")
        parked = pool.submit(rpc, address, "tools/call", {"name": "pause", "arguments": {}}, "writer", 401)
        end = time.monotonic() + 4
        while exchange(address, b"", verb="GET", path="/waiting") != b"yes":
            check(time.monotonic() < end, "call did not start")
            time.sleep(.005)
        check(call(address, "identity") == "7-1", "concurrent reader")
        exchange(address, b"", path="/revoke")
        parked.result(timeout=3)
    rpc(address, "tools/list", credential="writer", expected=401)
    check(call(address, "health") == "1", "write count after withdrawal")
    print("PASS tools, closed schemas, limits, per-credential grants and withdrawal")


def smoke(address):
    # RattleForge 4619a1422b8c93291a7da035fead59bb277fcddf, tests/smoke.py:719-801.
    # Replace the account settings UI and membership controls with fixture
    # controls. Keep the MCP requests, order and downstream assertions.
    token = "owner"
    member_token = "member"

    def rpc(method, params=None, *, credential=token, expected=200, origin=None):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if credential:
            headers["Authorization"] = "Bearer " + credential
        if origin is not None:
            headers["Origin"] = origin
        message = {"jsonrpc": "2.0", "id": "test", "method": method}
        if params is not None:
            message["params"] = params
        conn = HTTPConnection(*address, timeout=15)
        try:
            conn.request("POST", "/mcp", json.dumps(message), headers)
            reply = conn.getresponse()
            body = reply.read()
            check(reply.status == expected, f"MCP {method}: expected {expected}, got {reply.status}")
            check(reply.getheader("Cache-Control") == "private, no-store", "MCP reply can be cached")
            if expected == 200:
                result = json.loads(body)
                check(result["id"] == "test", "MCP lost the JSON-RPC ID")
                if method == "tools/call":
                    check(type(result["result"]["isError"]) is bool, "MCP isError must be explicit")
                return result["result"]
        finally:
            conn.close()

    rpc("tools/list", credential=None, expected=401)
    rpc("tools/list", origin="https://invalid.example", expected=403)
    hello = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                               "clientInfo": {"name": "smoke", "version": "1"}})
    check(hello["protocolVersion"] == "2025-11-25", "Wrong MCP version")
    check(hello["serverInfo"] == {"name": "RattleForge", "version": "0.1.0"}, "MCP identity")
    check(hello["capabilities"] == {"tools": {}} and "manual_help" in hello["instructions"], "MCP capabilities")
    ro = rpc("tools/list")["tools"]
    check(len(ro) == 30, "Read catalog size")
    check({"tree", "pull", "issue", "runs", "manual_help", "board"} <= {t["name"] for t in ro}
          and all(t["annotations"]["readOnlyHint"] for t in ro), "Read-only MCP catalog exposed mutations")

    def call(tool, fields, who=token):
        return rpc("tools/call", {"name":tool, "arguments":fields}, credential=who)

    project = {"owner": "alice", "repo":"Demo.v1"}
    repo = json.loads(call("repository", project)["content"][0]["text"])
    write = dict(project, repo_id=repo["id"])
    check(call("create_issue", dict(write, title="Forbidden")).get("isError"), "Read token mutated the project")
    args = {"owner": "alice", "repo": "Demo.v1", "path": "docs", "branch": "main"}
    listing = rpc("tools/call", {"name": "repositories", "arguments": {}})
    check(any(r["name"] == "Demo.v1" for r in json.loads(listing["content"][0]["text"])["repositories"]),
          "MCP repository listing missing visible repository")
    result = rpc("tools/call", {"name": "tree", "arguments": args})
    check("a+b & 1.txt" in result["content"][0]["text"], "MCP tree read failed")
    prior = rpc("tools/call", {"name": "tree", "arguments": args}, credential=member_token)
    check("a+b & 1.txt" in prior["content"][0]["text"], "MCP did not honor repository membership")
    check("alice/Demo.v1" in call("search", {"query":"Demo"}, member_token)["content"][0]["text"],
          "MCP search missed a visible repository")
    check(exchange(address, b"", who=None, path="/withdraw") == b"ok", "Withdraw membership")
    after = call("search", {"query":"Demo"}, member_token)
    check(not after["isError"] and "alice/Demo.v1" not in after["content"][0]["text"],
          "MCP search retained a revoked repository")
    denied = rpc("tools/call", {"name": "tree", "arguments": args}, credential=member_token)
    check(denied.get("isError"), "MCP retained access after membership removal")
    writer = exchange(address, b"", who=None, path="/rotate").decode("ascii")
    rpc("tools/list", expected=401)
    tools = {t["name"] for t in rpc("tools/list", credential=writer)["tools"]}
    check(len(tools) == 55, "Write catalog size")
    check({"create_issue", "move_issue", "launch_run", "edit_file", "configure_board", "review"} <= tools
          and not any("delete" in name for name in tools), "Unexpected write tools")
    for restricted in ("delete_issue", "delete_repository", "invite_member", "add_user", "get_secret", "remove_runner"):
        check(restricted not in tools, "Manual-only action was advertised")
        blocked = call(restricted, write, writer)
        check(blocked["isError"] and "Скажите" in blocked["content"][0]["text"], "Missing manual instructions")
    picture = {"display":"Alice","bio":"CI profile"}
    for illegal in ("","f","0011","bad!"):
        check(call("update_profile",dict(picture,avatar_hex=illegal),writer)["isError"], "Invalid MCP avatar")
    png = ("89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02"
           "0000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082")
    check(not call("update_profile",dict(picture,avatar_hex=png),writer)["isError"], "Profile write")
    check(call("avatar", {"name":"alice"},writer)["content"][0]["text"].lower()==png, "MCP avatar round trip")
    for mode in ("on","off"):
        check(not call("pin_repository",dict(write,mode=mode),writer)["isError"], "MCP pin")
    release = dict(write,name="mcp-test",branch="main",sha=json.loads(result["content"][0]["text"])["commit"],
                   notes="MCP release",filename="build.bin",asset_hex="0100ff")
    check(call("publish_release",dict(release,filename="../file"),writer)["isError"], "Invalid attachment name")
    check(not call("publish_release",release,writer)["isError"], "Publish MCP release")
    asset = call("release_asset",dict(project,name="mcp-test"),writer)
    check(not asset["isError"] and asset["content"][0]["text"].lower()=="0100ff", "MCP attachment round trip")
    # Five profile attempts, two pin changes and two release attempts. Neither
    # the read-only write nor a manual action may reach the mutation handler.
    check(exchange(address, b"", who=None, verb="GET", path="/changes") == b"9 4 false", "MCP write counts")
    print("PASS RattleForge MCP sequence with synthetic accounts and project state")


def cpu(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def measure(binary):
    for method, params in [("tools/list", {}), ("tools/call", {"name": "issue", "arguments": {
            "owner": "alice", "repo": "Demo.v1", "number": 2}})]:
        body = json.dumps({"method": method, "params": params, "jsonrpc": "2.0", "id": 13})
        for pair in range(4):
            for size in (["small", "full"] if pair % 2 == 0 else ["full", "small"]):
                with serve(binary, size) as (child, address):
                    expected = exchange(address, body, "writer")
                    check(json.loads(expected)["id"] == 13, "bad RPC")
                    if method == "tools/list":
                        check(len(json.loads(expected)["result"]["tools"]) == (8 if size == "small" else 55), "scope")
                    else:
                        check(json.loads(expected)["result"]["isError"] is False, "call")
                    for _ in range(50):
                        check(exchange(address, body, "writer") == expected, "warmup")
                    samples = []
                    start = cpu(child.pid)
                    for _ in range(1500):
                        then = time.perf_counter_ns()
                        result = exchange(address, body, "writer")
                        samples.append(time.perf_counter_ns() - then)
                        check(result == expected, "different output")
                    elapsed = cpu(child.pid) - start
                    status = Path(f"/proc/{child.pid}/status").read_text().splitlines()
                    peak = next(int(s.split()[1]) for s in status if s.startswith("VmHWM:"))
                    print(json.dumps(dict(profile=size, method=method, pair=pair, count=len(samples),
                                          wire_bytes=len(expected), cpu_us=elapsed * 1e6 / len(samples),
                                          p99_us=sorted(samples)[math.ceil(.99 * len(samples)) - 1] / 1000,
                                          median_us=statistics.median(samples) / 1000,
                                          peak_kib=peak, raw_ns=samples)), flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[2] == "--measure":
        measure(sys.argv[1])
    elif len(sys.argv) == 2:
        with serve(sys.argv[1]) as (_, endpoint):
            verify(endpoint)
        with serve(sys.argv[1], "smoke") as (_, endpoint):
            smoke(endpoint)
    else:
        sys.exit("forge.py BINARY [--measure]")
