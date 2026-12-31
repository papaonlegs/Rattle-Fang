"""Finite transport client using only Python's standard library."""
import http.client
import json
import select
import subprocess
import sys

VERSION = "2026-07-28"
LEGACY = "2025-11-25"
INFO = {"name": "fixture", "version": "1"}


def send(method, values=None, *, status=200, modern=True, extra=None, notify=False, number="r-1"):
    params = dict(values or {})
    body = {"jsonrpc": "2.0", "method": method, "params": params}
    if not notify:
        body["id"] = number
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if modern:
        headers.update({"MCP-Protocol-Version": VERSION, "Mcp-Method": method})
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": VERSION,
                           "io.modelcontextprotocol/clientInfo": INFO,
                           "io.modelcontextprotocol/clientCapabilities": {}}
        if method in ("tools/call", "prompts/get", "resources/read"):
            key = params.get("uri" if method == "resources/read" else "name")
            if isinstance(key, str):
                headers["Mcp-Name"] = key
    elif method != "initialize":
        headers["MCP-Protocol-Version"] = LEGACY
    headers.update(extra or {})
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("POST", "/mcp", json.dumps(body).encode(), headers)
        res = conn.getresponse()
        data = res.read()
        assert res.status == status, (method, res.status, data[:256])
        if status in (401, 403, 202):
            if status in (202, 401):
                assert not data
            if status == 401:
                assert res.getheader("WWW-Authenticate") == "Bearer"
            return
        assert res.getheader("Content-Type").startswith("application/json")
        assert res.getheader("Cache-Control") == "no-store"
        obj = json.loads(data)
        assert obj["jsonrpc"] == "2.0" and obj["id"] == number
        return obj
    finally:
        conn.close()


def error_case(document, code, *, status=400, request_id=None, extra=(), media="application/json"):
    """Use raw JSON and repeated field lines where dictionaries would normalize the case."""
    data = document.encode() if isinstance(document, str) else json.dumps(document).encode()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest("POST", "/mcp")
        conn.putheader("Content-Type", media)
        conn.putheader("Accept", "application/json, text/event-stream")
        conn.putheader("Content-Length", str(len(data)))
        for key, value in extra:
            conn.putheader(key, value)
        conn.endheaders(data)
        res = conn.getresponse()
        payload = res.read()
        assert res.status == status and res.getheader("Cache-Control") == "no-store"
        assert res.getheader("Content-Type").startswith("application/json")
        decoded = json.loads(payload)
        assert decoded["id"] == request_id and decoded["jsonrpc"] == "2.0"
        assert "result" not in decoded and decoded["error"]["code"] == code
        assert b"private-marker" not in payload
    finally:
        conn.close()


def refusal_cases():
    ping = {"jsonrpc": "2.0", "id": 13, "method": "ping"}
    error_case("{", -32700)
    error_case("[" * 33 + "0" + "]" * 33, -32600)
    error_case(ping, -32600, status=415, media="text/plain")
    for value in ([], [ping], {}, {"jsonrpc": "2.0", "method": 0, "id": 13},
                  {**ping, "result": "private-marker"}, {**ping, "error": {}},
                  {**ping, "id": None}, {**ping, "id": False}, {**ping, "id": 1.5},
                  {**ping, "id": "a" * 511}, {**ping, "id": 2**63},
                  r'{"jsonrpc":"2.0","method":"ping","id":13,"\u0069d":13}',
                  r'{"jsonrpc":"2.0","id":13,"method":"ping","method":"private-marker"}'):
        error_case(value, -32600)
    error_case(ping, -32020, request_id=13)
    version = ("MCP-Protocol-Version", VERSION)
    method = ("Mcp-Method", "ping")
    error_case(ping, -32020, request_id=13, extra=(version, version))
    error_case(ping, -32020, request_id=13, extra=(version, method))
    meta = {"io.modelcontextprotocol/protocolVersion": VERSION,
            "io.modelcontextprotocol/clientInfo": INFO,
            "io.modelcontextprotocol/clientCapabilities": {}}
    modern = {**ping, "params": {"_meta": meta}}
    error_case(modern, -32020, request_id=13, extra=(version, method, method))
    error_case(modern, -32020, request_id=13, extra=(version, method, ("Mcp-Name", "private-marker")))
    error_case(modern, -32020, request_id=13, extra=(("MCP-Protocol-Version", LEGACY),))
    for key in ("io.modelcontextprotocol/clientInfo", "io.modelcontextprotocol/clientCapabilities"):
        malformed = {**ping, "params": {"_meta": {**meta, key: "private-marker"}}}
        error_case(malformed, -32602, status=200, request_id=13, extra=(version, method))
    unsupported = send("ping", extra={"MCP-Protocol-Version": "2000-01-01"}, status=400)["error"]
    assert unsupported["code"] == -32022 and VERSION in unsupported["data"]["supported"]
    bad_init = send("initialize", {"clientInfo": {}, "capabilities": {}, "protocolVersion": LEGACY}, modern=False)
    assert bad_init["error"]["code"] == -32602
    assert send("ping", number="a" * 510)["result"] == {}
    assert send("ping", number=-(2**63))["result"] == {}
    for value in [False, {}, [], "é" * 2049]:
        tool = {"name": "fang_example", "arguments": {"input": value}}
        assert send("tools/call", tool)["error"]["code"] == -32602
    maximum = "é" * 2048
    prompt = send("prompts/get", {"name": "review_contract", "arguments": {"input": maximum}})
    assert prompt["result"]["messages"][0]["content"]["text"].endswith(maximum)
    rejected = send("tools/call", {"name": "fang_example", "arguments": {"input": "private-marker"}})
    assert rejected["result"]["isError"] is True and "private-marker" not in str(rejected)
    assert send("tools/call", {"name": "fang_evidence", "arguments": []})["error"]["code"] == -32602
    for action in ("tools/call", "prompts/get", "resources/read"):
        assert send(action, {})["error"]["code"] == -32602
    assert send("ping")["result"] == {}


with subprocess.Popen([sys.argv[1]], stdout=subprocess.PIPE, text=True) as server:
    try:
        if not select.select([server.stdout], [], [], 10)[0]:
            raise TimeoutError("MCP listener did not become ready")
        host, port = server.stdout.readline().strip().split(":")
        assert host == "127.0.0.1"
        port = int(port)
        init = send("initialize", {"clientInfo": INFO, "capabilities": {},
                                  "protocolVersion": LEGACY}, modern=False, number=0)
        assert init["result"]["protocolVersion"] == LEGACY
        send("notifications/initialized", status=202, modern=False, notify=True)
        assert len(send("tools/list", modern=False)["result"]["tools"]) == 2
        discovery = send("server/discover")["result"]
        assert VERSION in discovery["supportedVersions"]
        assert {"tools", "resources", "prompts"} == set(discovery["capabilities"])
        for group in ("tools", "resources", "prompts"):
            assert send(group + "/list")["result"][group]
        call = {"name": "fang_example", "arguments": {"input": "json"}}
        example = send("tools/call", call)["result"]["content"][0]["text"]
        assert "json_tree" in example and "ApplicationError::BadRequest" in example
        setup = send("tools/call", {"name": "fang_example", "arguments": {"input": "app"}})
        assert "RequestValues" in setup["result"]["content"][0]["text"]
        evidence = send("tools/call", {"name": "fang_evidence"})["result"]["content"][0]["text"]
        assert "3940fba0369e02903afc6f233d429991dba9bbaa" in evidence
        assert "51212738249/job/158183441209" in evidence
        assert "content_length::decode" in evidence and "outside that contract" in evidence
        res = send("resources/read", {"uri": "fang://docs/index"})["result"]
        assert "GUARANTEES" in res["contents"][0]["text"]
        strange = 'a☃\r\n"\\'
        prompt = send("prompts/get", {"name": "review_contract", "arguments": {"input": strange}})
        assert prompt["result"]["messages"][0]["content"]["text"].endswith(strange)
        send("ping", extra={"Authorization": "Bearer synthetic"}, status=401)
        send("ping", extra={"Origin": "https://invalid.example"}, status=403)
        assert send("ping", extra={"Mcp-Method": "initialize"}, status=400)["error"]["code"] == -32020
        assert send("tools/call", call, extra={"Mcp-Name": "x"}, status=400)["error"]["code"] == -32020
        assert send("unknown", status=404)["error"]["code"] == -32601
        assert send("tools/call", {"name": "unknown"})["error"]["code"] == -32602
        assert send("tools/call", {"name": "fang_example"})["error"]["code"] == -32602
        call["arguments"]["input"] = "x"*4097
        assert send("tools/call", call)["error"]["code"] == -32602
        assert send("ping", number=42)["result"] == {}
        refusal_cases()
        print("MCP loopback scenarios passed")
    finally:
        server.terminate()
