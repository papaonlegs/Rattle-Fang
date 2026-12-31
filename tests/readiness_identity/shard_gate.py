"""Bind two isolated proof-control shards to one required current-run gate.

The existing production graph and mutation/native checkers remain the
proof authority. This envelope prevents a missing, skipped, duplicate,
wrong-revision/attempt, mismatched-source or detached artifact from
substituting for those successful actual checks. It is not a trusted
base workflow; its code has the same reviewed PR trust boundary as the
original readiness workflow and never executes downloaded artifacts.
"""
import argparse
import ast
import copy
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import stat
import subprocess
import sys
import warnings
import zipfile


ROOT = Path(__file__).resolve().parents[2]
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
ROLES = {
    "readiness-identity": ("tests/readiness_identity/check_proofs.py", "src/pool/identity.rt",
                          ("advance","advance","pack","pack","pack","pack","same_turn","same_turn")),
    "extra-budget": ("tests/extra_budget/check_proofs.py", "src/pool/extra_budget/extra_policy.rt",
                     ("reserve","reserve","reserve","reserve","reserve","refund","refund","refund","refund",
                      "combine","completion_charge","completion_charge","completion_charge","completion_charge",
                      "reserve_bytes","reserve_bytes","refund_bytes","refund_bytes","next_nonce","next_nonce","append_within","append_within",
                      "may_advance","may_advance","may_advance")),
}
WORKFLOW = ".github/workflows/readiness-identity-proofs.yml"
SELF = "tests/readiness_identity/shard_gate.py"
GRAPH_ROLES = {
    "fang.theorem": ("//:fang","RattleTheorem","theorem","fang",False),
    "fang.tests.theorem": ("//:fang.tests","RattleTheorem","theorem","fang",True),
    "fang.tests.linked-theorem": ("//:fang.tests","RattleTheorem","theorem","fang",True),
    "fang.typing": ("//:fang","RattleTyping","typing","fang",False),
    "protocol_test_harness.theorem": ("//:protocol_test_harness","RattleTheorem","theorem","protocol_test_harness",False),
    "protocol_test_harness.verdict": ("//:protocol_test_harness","RattleVerdict","verdict","protocol_test_harness",False),
    "fang.tests.contracts": ("//:fang.tests","RattleContracts","contracts","fang",True),
    "fang.contracts": ("//:fang","RattleContracts","contracts","fang",False),
}
MEMBERS = {"graph.json","mutation.json","baseline.json","receipt.json"}
HASH = re.compile(r"[0-9a-f]{64}")
REV = re.compile(r"[0-9a-f]{40}")
NUM = re.compile(r"[1-9][0-9]*")
MAX_FILE = 16 * 1024 * 1024
MAX_BUNDLE = 32 * 1024 * 1024


def require(ok, reason="invalid exact current proof shard evidence"):
    if not ok:
        raise AssertionError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def hash_value(value):
    return isinstance(value,str) and HASH.fullmatch(value) is not None


def strict_positive_int(value):
    return type(value) is int and value>0


def exact_json(raw):
    def pairs(items):
        result={}
        for key,value in items:
            require(key not in result,"duplicate shard JSON member")
            result[key]=value
        return result
    def forbidden(_):
        raise AssertionError("nonfinite proof shard number")
    return json.loads(raw.decode("utf-8",errors="strict"),object_pairs_hook=pairs,
                      parse_constant=forbidden,parse_float=forbidden)


def encoded(value):
    return (json.dumps(value,sort_keys=True,indent=2,ensure_ascii=True)+"\n").encode()


def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),*args],stderr=subprocess.PIPE,timeout=90)


def pinned_regular(path):
    location=ROOT/path
    require(location.is_file() and not location.is_symlink() and location.resolve(strict=True)==location,
            "detached exact shard source file")
    raw=git("show","HEAD:"+path)
    require(location.read_bytes()==raw,"modified exact shard source file")
    return raw


def exact_constants(raw, role):
    # Derive the precise mutation anchors from the actual committed
    # script, without importing/executing a downloaded artifact or
    # trusting its self-declared roster. The current reviewed names and
    # counts are fixed by ROLES; future change must update this gate.
    require(role in ROLES, "wrong exact proof-suite role")
    wanted={"INPUTS","CASES","EQUIVALENT"}
    if role=="readiness-identity":
        wanted.add("NATIVE_NAMES")
    else:
        wanted.update(("COMPLETION_EQUIVALENT","STATE_EQUIVALENT"))
    result={}
    for node in ast.parse(raw.decode("utf-8",errors="strict")).body:
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
            key=node.targets[0].id
            if key in wanted:
                require(key not in result,"duplicate exact proof-suite constant")
                result[key]=ast.literal_eval(node.value)
    require(set(result)==wanted and result["INPUTS"]==INPUTS,"wrong exact proof-suite source manifest")
    return result


def substitute(original, old, new):
    require(isinstance(old,str) and isinstance(new,str) and old!=new and original.count(old)==1,
            "wrong exact proof mutation anchor")
    return original.replace(old,new,1)


def variant(original, old, new):
    return sha(substitute(original,old,new).encode("utf-8"))


def expected_source():
    head=os.environ["FANG_PROOF_HEAD"]
    base=os.environ.get("FANG_PROOF_BASE","")
    run=os.environ["GITHUB_RUN_ID"]
    attempt=os.environ["GITHUB_RUN_ATTEMPT"]
    event=os.environ["GITHUB_EVENT_NAME"]
    require(REV.fullmatch(head) and (not base or REV.fullmatch(base))
            and NUM.fullmatch(run) and NUM.fullmatch(attempt)
            and event in ("pull_request","workflow_dispatch")
            and (bool(base)==(event=="pull_request"))
            and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
            and os.environ.get("GITHUB_ACTIONS")=="true"
            and git("rev-parse","HEAD").decode().strip()==head,
            "wrong exact workflow-run/head/base association")
    tree=git("rev-parse","HEAD^{tree}").decode().strip()
    require(REV.fullmatch(tree) and pinned_regular(".bazelversion")==b"9.3.1\n")
    source_paths={WORKFLOW,SELF,".bazelversion"}
    for script,policy,_ in ROLES.values():
        source_paths.update((script,policy))
    source_files={path:sha(pinned_regular(path)) for path in sorted(source_paths)}
    snapshot=sha(git("archive","HEAD","--",*INPUTS))
    native_names=exact_constants(pinned_regular(ROLES["readiness-identity"][0]),
                                 "readiness-identity")["NATIVE_NAMES"]
    require(type(native_names) is tuple and len(native_names)==len(set(native_names))==411
            and native_names==tuple(sorted(native_names))
            and all(isinstance(name,str) and re.fullmatch(r"fang::(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*",name)
                    for name in native_names),"wrong reviewed complete serving native roster")
    native_inventory_sha256=sha(encoded(list(native_names)))
    expected={}
    for role,(script,policy,names) in ROLES.items():
        constants=exact_constants(pinned_regular(script),role)
        cases=constants["CASES"]
        require(type(cases) is tuple and tuple(row[0] for row in cases)==names
                and all(type(row) is tuple and len(row)==3 for row in cases)
                and len(set(cases))==len(cases),"wrong exact mutation roster")
        original=pinned_regular(policy).decode("utf-8",errors="strict")
        original_sha=sha(original.encode())
        equivalent=constants["EQUIVALENT"]
        require(type(equivalent) is tuple and len(equivalent)==2)
        equivalent_sha=variant(original,*equivalent)
        positives={"equivalent_policy_sha256":equivalent_sha}
        if role=="extra-budget":
            completion=constants["COMPLETION_EQUIVALENT"]
            require(type(completion) is tuple and len(completion)==2)
            state=constants["STATE_EQUIVALENT"]
            require(type(state) is tuple and len(state)==2)
            positives["completion_equivalent_policy_sha256"]=variant(substitute(original,*completion),*state)
        mutations=[{"index":index,"name":name,"policy_sha256":variant(original,old,new)}
                   for index,(name,old,new) in enumerate(cases)]
        all_policies=[original_sha,*positives.values(),*(case["policy_sha256"] for case in mutations)]
        require(len(set(all_policies))==len(all_policies),"non-distinct exact proof mutations")
        expected[role]={"policy":policy,"original_policy_sha256":original_sha,**positives,
                        "mutations":mutations,"native_test_count":len(native_names),
                        "native_inventory_sha256":native_inventory_sha256}
    return {"schema":1,"head_sha":head,"base_sha":base or None,"tree":tree,"run_id":run,
            "run_attempt":attempt,"event":event,"rattle_commit":PIN,"bazel_version":"9.3.1",
            "source_manifest_sha256":sha(encoded(source_files)),"snapshot_sha256":snapshot,"roles":expected}


def publication(value):
    require(type(value) is dict and set(value)=={"byte_equal","bytes","sha256"}
            and value["byte_equal"] is True and strict_positive_int(value["bytes"])
            and hash_value(value["sha256"]),"missing exact materialized native publication")


def verify_graph(graph, expected):
    require(type(graph) is dict and set(graph)=={"head_sha","base_sha","rattle_commit",
                "bazel_version","raw_graph_sha256","checked_actions"})
    for key in ("head_sha","base_sha","rattle_commit","bazel_version"):
        require(graph[key]==expected[key],"wrong baseline graph head/base/pin")
    require(hash_value(graph["raw_graph_sha256"]))
    records=graph["checked_actions"]
    require(type(records) is list and len(records)==len(GRAPH_ROLES))
    seen=set()
    ids=set()
    verdict=None
    for row in records:
        require(type(row) is dict and isinstance(row.get("output"),str))
        out=PurePosixPath(row["output"])
        require(len(out.parts)==4 and out.parts[0]=="bazel-out" and out.parts[2]=="bin"
                and all(part not in ("",".","..") for part in out.parts)
                and out.name in GRAPH_ROLES and out.name not in seen
                and strict_positive_int(row.get("output_id")) and row["output_id"] not in ids,
                "wrong configured baseline graph role")
        role=GRAPH_ROLES[out.name]
        require((row.get("owner"),row.get("mnemonic"),row.get("step"),row.get("crate"),row.get("tests"))==role
                and type(row.get("tests")) is bool and hash_value(row.get("expanded_arguments_sha256")),
                "wrong exact baseline graph identity")
        seen.add(out.name)
        ids.add(row["output_id"])
        if out.name.endswith(".verdict"):
            require(row.get("explicit_no_fallback") is True and row.get("explicit_axioms")==[]
                    and row.get("declared_axiom_ledger") is False,
                    "weakened baseline verdict proof or axioms")
            publication(row.get("actual_native_publication_bytes"))
            published=row.get("exact_native_publication")
            require(type(published) is dict and published.get("mnemonic")=="RattlePublish"
                    and published.get("owner")=="//:protocol_test_harness"
                    and published.get("output")==str(out.parent/"protocol_test_harness")
                    and published.get("verdict_input")==row["output"]
                    and published.get("verdict_input_id")==row["output_id"]
                    and strict_positive_int(published.get("output_id"))
                    and published["output_id"]!=row["output_id"]
                    and strict_positive_int(published.get("target_id"))
                    and hash_value(published.get("arguments_sha256")),
                    "detached exact baseline native publication")
            verdict=row
    require(seen==set(GRAPH_ROLES) and verdict is not None
            and verdict["exact_native_publication"]["output_id"] not in ids)
    return verdict["actual_native_publication_bytes"]


POSITIVE_KEYS={"policy_sha256","build_exit","build_decoded_log_sha256","native_exit",
               "native_decoded_log_sha256","raw_graph_sha256","publication","explicit_no_fallback",
               "explicit_axioms","declared_axiom_ledger","native_roster"}

def verify_roster(value):
    keys={"output","output_id","owner","mnemonic","raw_graph_sha256","list_sha256",
          "test_count","inventory_sha256"}
    require(type(value) is dict and set(value)==keys and value["owner"]=="//:fang.tests"
            and value["mnemonic"]=="RattleTestList"
            and isinstance(value["output"],str)
            and re.fullmatch(r"bazel-out/[^/]+/bin/fang\.tests\.test-list",value["output"])
            and strict_positive_int(value["output_id"]) and strict_positive_int(value["test_count"])
            and all(hash_value(value[key]) for key in ("raw_graph_sha256","list_sha256","inventory_sha256")),
            "detached exact configured RattleTestList receipt")
    return value["test_count"],value["inventory_sha256"]


def verify_positive(value, expected_sha):
    require(type(value) is dict and set(value)==POSITIVE_KEYS and value["policy_sha256"]==expected_sha
            and type(value["build_exit"]) is int and value["build_exit"]==0
            and type(value["native_exit"]) is int and value["native_exit"]==0
            and all(hash_value(value[key]) for key in ("build_decoded_log_sha256","native_decoded_log_sha256","raw_graph_sha256"))
            and value["explicit_no_fallback"] is True and value["explicit_axioms"]==[]
            and value["declared_axiom_ledger"] is False,"missing or weakened positive native proof evidence")
    publication(value["publication"])
    return verify_roster(value["native_roster"])


def verify_mutation(report, role, expected):
    suite=expected["roles"][role]
    keys={"schema","role","policy","snapshot_sha256","original_policy_sha256","mutations","equivalent","restored"}
    if role=="extra-budget":
        keys.update(("diagnostic_controls","completion_equivalent"))
    require(type(report) is dict and set(report)==keys
            and type(report["schema"]) is int and report["schema"]==1 and report["role"]==role
            and report["policy"]==suite["policy"]
            and report["snapshot_sha256"]==expected["snapshot_sha256"]
            and report["original_policy_sha256"]==suite["original_policy_sha256"],
            "wrong exact mutation shard source identity")
    if role=="extra-budget":
        require(report["diagnostic_controls"] is True,"missing actual bounded diagnostic controls")
    equivalent_roster=verify_positive(report["equivalent"],suite["equivalent_policy_sha256"])
    restored_roster=verify_positive(report["restored"],suite["original_policy_sha256"])
    expected_roster=(suite["native_test_count"],suite["native_inventory_sha256"])
    require(equivalent_roster==restored_roster==expected_roster,
            "equivalent/restored actual native inventories differ from the exact serving roster")
    if role=="extra-budget":
        completion_roster=verify_positive(report["completion_equivalent"],
                                          suite["completion_equivalent_policy_sha256"])
        require(completion_roster==expected_roster,
                "completion equivalent actual native inventory differs from the exact serving roster")
    rows=report["mutations"]
    require(type(rows) is list and len(rows)==len(suite["mutations"]),"missing or duplicate proof mutant")
    for row,reference in zip(rows,suite["mutations"]):
        keys={"index","name","policy_sha256","compiler_exit","owners","owner_diagnostics","diagnostic_count","decoded_log_sha256"}
        require(type(row) is dict and set(row)==keys
                and type(row["index"]) is int and row["index"]==reference["index"]
                and row["name"]==reference["name"] and row["policy_sha256"]==reference["policy_sha256"]
                and type(row["compiler_exit"]) is int and row["compiler_exit"]==1
                and row["owners"]==["//:fang","//:fang.tests"]
                and type(row["owner_diagnostics"]) is dict
                and set(row["owner_diagnostics"])=={"//:fang","//:fang.tests"}
                and all(strict_positive_int(value) for value in row["owner_diagnostics"].values())
                and (role!="extra-budget" or set(row["owner_diagnostics"].values())=={1})
                and type(row["diagnostic_count"]) is int
                and row["diagnostic_count"]==sum(row["owner_diagnostics"].values())
                and hash_value(row["decoded_log_sha256"]),"detached exact counted dual-owner proof rejection")
    return len(rows),sum(row["diagnostic_count"] for row in rows),equivalent_roster


def expected_identity(expected):
    return {key:value for key,value in expected.items() if key!="roles"}


BASELINE_KEYS={"schema","role","build_exit","native_exit","build_log_sha256","native_log_sha256",
               "native_test_count","native_inventory_sha256","finite_log_rejections","native_roster"}

def baseline_from_logs(role, build_raw, native_raw):
    require(role in ROLES and 0<len(build_raw)<=MAX_FILE and 0<len(native_raw)<=MAX_FILE,
            "missing actual baseline build/native log")
    # The Bash step's pipefail enforces actual success. Independently
    # require the reviewed native runner's unique complete success block,
    # matching group count, and actual Bazel build/test completion. Do
    # not retain raw logs or test source text in the artifact.
    build=build_raw.decode("utf-8",errors="strict")
    native=native_raw.decode("utf-8",errors="strict")
    prefix=r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
    for text in (build,native):
        require(not re.search(prefix+r"(?:ERROR:|fatal\b|panic(?:ked)?\b|internal compiler error\b|segmentation fault\b|killed\b)",
                              text,re.MULTILINE|re.IGNORECASE)
                and len(re.findall(r"^INFO: Build completed successfully, [1-9]\d* total actions?$",text,re.MULTILINE))==1,
                "unsafe or missing actual baseline build completion")
    start=list(re.finditer(r"^=+ Test output for //:protocol_test:$",native,re.MULTILINE))
    end=list(re.finditer(r"^=+$",native,re.MULTILINE))
    require(len(start)==len(end)==1 and end[0].start()>start[0].end(),"missing or repeated native success block")
    body=native[start[0].end():end[0].start()].splitlines()
    require(bool(body) and body[0]=="" and len(body)>=3)
    body=body[1:]
    summary=re.fullmatch(r"([1-9]\d*) passed, 0 failed",body[-1])
    require(summary is not None, "missing successful baseline native group count")
    names=[]
    for line in body[:-1]:
        name=re.fullmatch(r"ok[ \t]+(fang::[A-Za-z0-9_:]+)",line)
        require(name is not None,"failed, missing, ignored or unrelated native group")
        names.append(name[1])
    require(len(names)==len(set(names))==int(summary[1])
            and len(re.findall(prefix+r"\d+ passed, \d+ failed[^\n]*$",native,re.MULTILINE))==1
            and len(re.findall(prefix+r"(?:ok|failed|ignored|skipped)\b[^\n]*$",native,re.MULTILINE|re.IGNORECASE))==len(names)
            and len(re.findall(r"^//:protocol_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$",native,re.MULTILINE))==1
            and len(re.findall(r"^Executed 1 out of 1 test: 1 test passes\.$",native,re.MULTILINE))==1,
            "wrong complete actual baseline native result")
    return {"schema":1,"role":role,"build_exit":0,"native_exit":0,
            "build_log_sha256":sha(build_raw),"native_log_sha256":sha(native_raw),
            "native_test_count":len(names),"native_inventory_sha256":sha(encoded(sorted(names)))}


def baseline_log_controls(role,build_raw,native_raw):
    baseline=baseline_from_logs(role,build_raw,native_raw)
    value=native_raw.decode("utf-8",errors="strict")
    first=re.search(r"^ok[ \t]+fang::[A-Za-z0-9_:]+$",value,re.MULTILINE)
    summary=re.search(r"^"+str(baseline["native_test_count"])+r" passed, 0 failed$",value,re.MULTILINE)
    passed=re.search(r"^//:protocol_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$",value,re.MULTILINE)
    terminal=re.search(r"^INFO: Build completed successfully, [1-9]\d* total actions?$",value,re.MULTILINE)
    require(None not in (first,summary,passed,terminal),"missing actual baseline corruption locus")
    negatives=(
        value[:first.start()]+value[first.end()+1:],
        value[:first.end()]+"\n"+first.group()+value[first.end():],
        value[:summary.start()]+"0 passed, 0 failed"+value[summary.end():],
        value[:passed.start()]+passed.group().replace("//:protocol_test","//:wrong",1)+value[passed.end():],
        value[:terminal.start()]+value[terminal.end()+1:],
        value[:terminal.start()]+"[8 / 9] ERROR: unrelated synthetic gate defect\n"+value[terminal.start():],
        value[:terminal.start()]+"fatal: unrelated synthetic gate defect\n"+value[terminal.start():],
        value+"\nExecuted 1 out of 1 test: 1 test passes.\n",
    )
    count=0
    for bad in negatives:
        require(bad!=value)
        try:
            baseline_from_logs(role,build_raw,bad.encode("utf-8"))
        except AssertionError:
            count+=1
        else:
            raise AssertionError("corrupt actual baseline log accepted")
    baseline["finite_log_rejections"]=count
    return baseline


def verify_baseline(report,role):
    require(type(report) is dict and set(report)==BASELINE_KEYS and type(report["schema"]) is int
            and report["schema"]==1 and report["role"]==role
            and type(report["build_exit"]) is int and report["build_exit"]==0
            and type(report["native_exit"]) is int and report["native_exit"]==0
            and strict_positive_int(report["native_test_count"])
            and type(report["finite_log_rejections"]) is int and report["finite_log_rejections"]==8
            and all(hash_value(report[key]) for key in ("build_log_sha256","native_log_sha256","native_inventory_sha256")),
            "missing or detached actual baseline native receipt")
    require(verify_roster(report["native_roster"])==(report["native_test_count"],report["native_inventory_sha256"]),
            "actual baseline native log and configured roster differ")
    return report


def receipt_for(role, expected, raw):
    require(role in ROLES and set(raw)=={"graph.json","mutation.json","baseline.json"})
    graph=exact_json(raw["graph.json"])
    mutation=exact_json(raw["mutation.json"])
    baseline=verify_baseline(exact_json(raw["baseline.json"]),role)
    proved=verify_graph(graph,expected)
    cases,diagnostics,positive_roster=verify_mutation(mutation,role,expected)
    require(positive_roster==verify_roster(baseline["native_roster"]),
            "equivalent/restored actual native inventories differ from clean baseline")
    result={"schema":1,"role":role,"identity":expected_identity(expected),
            "baseline_native_publication":proved,"baseline_native":baseline,"mutation_count":cases,
            "dual_owner_diagnostics":diagnostics,"equivalent_and_restored":True,
            "files":{name:{"bytes":len(content),"sha256":sha(content)}
                     for name,content in sorted(raw.items())}}
    if role=="extra-budget":
        result["completion_equivalent"]=True
    return result


def read_regular(path):
    require(path.is_file() and not path.is_symlink() and stat.S_ISREG(path.lstat().st_mode)
            and 0<path.stat().st_size<=MAX_FILE,"missing or unbounded proof shard evidence file")
    return path.read_bytes()


def assemble(role, directory, build_log, native_log, expected):
    require(role in ROLES and directory.is_dir() and not directory.is_symlink()
            and {path.name for path in directory.iterdir()}=={"graph.json","mutation.json"},
            "unexpected shard evidence directory")
    build_raw,native_raw=read_regular(build_log),read_regular(native_log)
    baseline=baseline_log_controls(role,build_raw,native_raw)
    actual_graph=exact_json(read_regular(directory/"graph.json"))
    verify_graph(actual_graph,expected)
    verdict,=(row for row in actual_graph["checked_actions"] if row["step"]=="verdict")
    checker=runpy.run_path(str(ROOT/"tests/readiness_identity/check_proofs.py"))
    options=["--override_module=rattle="+os.environ["RATTLE_WORKSPACE"],
             "--sandbox_default_allow_network=false","--color=no","--curses=no",checker["NATIVE_DOWNLOAD"]]
    baseline["native_roster"]=checker["actual_test_roster"](ROOT,native_raw.decode("utf-8",errors="strict"),verdict,options)
    with (directory/"baseline.json").open("xb") as file:
        file.write(encoded(baseline))
    raw={name:read_regular(directory/name) for name in ("graph.json","mutation.json","baseline.json")}
    receipt=encoded(receipt_for(role,expected,raw))
    with (directory/"receipt.json").open("xb") as file:
        file.write(receipt)
    # This output binds the separately verified upload ZIP and exact
    # identity receipt. The upload action provides its own artifact ID
    # and byte digest; the aggregate requires both.
    with Path(os.environ["GITHUB_OUTPUT"]).open("a",encoding="utf-8") as file:
        file.write("receipt_sha256="+sha(receipt)+"\n")
    print("Exact current proof shard receipt: "+role+" "+sha(receipt),flush=True)


def validate_needs(needs):
    require(type(needs) is list and len(needs)==len(ROLES),"missing expected proof shard result")
    roles=set()
    ids=set()
    digests=set()
    for item in needs:
        require(type(item) is dict and set(item)=={"role","result","artifact_id","artifact_digest","receipt_sha256"}
                and item["role"] in ROLES and item["role"] not in roles and item["result"]=="success"
                and isinstance(item["artifact_id"],str) and NUM.fullmatch(item["artifact_id"])
                and item["artifact_id"] not in ids and hash_value(item["artifact_digest"])
                and item["artifact_digest"] not in digests and hash_value(item["receipt_sha256"]),
                "missing/skipped/failed/duplicate proof shard artifact")
        roles.add(item["role"])
        ids.add(item["artifact_id"])
        digests.add(item["artifact_digest"])
    require(roles==set(ROLES))


def current_needs():
    result=[]
    for role,stem in (("readiness-identity","READINESS"),("extra-budget","EXTRA")):
        result.append({"role":role,"result":os.environ.get(stem+"_RESULT",""),
                       "artifact_id":os.environ.get(stem+"_ARTIFACT_ID",""),
                       "artifact_digest":os.environ.get(stem+"_ARTIFACT_DIGEST",""),
                       "receipt_sha256":os.environ.get(stem+"_RECEIPT_SHA256","")})
    validate_needs(result)
    return result


def read_bundle(data,item):
    require(0<len(data)<=MAX_BUNDLE and sha(data)==item["artifact_digest"],"wrong actual uploaded archive digest")
    try:
        with zipfile.ZipFile(io.BytesIO(data),"r") as archive:
            members=archive.infolist()
            require(len(members)==len(MEMBERS) and {member.filename for member in members}==MEMBERS
                    and sum(member.file_size for member in members)<=MAX_BUNDLE,
                    "missing/duplicate/extra proof shard ZIP members")
            files={}
            for member in members:
                mode=(member.external_attr>>16)&0o170000
                require(not member.is_dir() and mode in (0,stat.S_IFREG)
                        and not member.flag_bits&1 and 0<member.file_size<=MAX_FILE
                        and 0<member.compress_size<=MAX_BUNDLE,"invalid proof shard ZIP member")
                raw=archive.read(member)
                require(len(raw)==member.file_size,"truncated proof shard ZIP member")
                files[member.filename]=raw
    except (zipfile.BadZipFile,RuntimeError,OSError) as exc:
        raise AssertionError("invalid proof shard ZIP") from None
    require(sha(files["receipt.json"])==item["receipt_sha256"],"wrong exact shard receipt bytes")
    return files


def verify_bundle(data,item,expected):
    files=read_bundle(data,item)
    actual=exact_json(files["receipt.json"])
    expected_receipt=receipt_for(item["role"],expected,{name:files[name] for name in ("graph.json","mutation.json","baseline.json")})
    require(actual==expected_receipt and files["receipt.json"]==encoded(expected_receipt),
            "wrong exact canonical proof shard file/role/head/base/attempt association")
    return expected_receipt,files


def single_archive(directory):
    require(directory.is_dir() and not directory.is_symlink(),"missing current run download directory")
    paths=list(directory.iterdir())
    require(len(paths)==1 and paths[0].is_file() and not paths[0].is_symlink()
            and stat.S_ISREG(paths[0].lstat().st_mode) and 0<paths[0].stat().st_size<=MAX_BUNDLE,
            "unexpected current run downloaded archive count or type")
    return paths[0].read_bytes()


def repack(files, duplicate=None):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_DEFLATED) as archive:
        for name,value in files.items():
            archive.writestr(name,value)
        if duplicate is not None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore",UserWarning)
                archive.writestr(duplicate,files[duplicate])
    return stream.getvalue()


def rejection_controls(needs,accepted,expected):
    count=0
    def refuses(action):
        nonlocal count
        try:
            action()
        except AssertionError:
            count+=1
        else:
            raise AssertionError("malformed exact proof shard accepted")
    for state in ("skipped","cancelled","failure",""):
        bad=copy.deepcopy(needs)
        bad[0]["result"]=state
        refuses(lambda n=bad:validate_needs(n))
    refuses(lambda:validate_needs(needs[:-1]))
    refuses(lambda:validate_needs(needs+[needs[0]]))
    for key in ("role","artifact_id","artifact_digest"):
        bad=copy.deepcopy(needs)
        bad[1][key]=bad[0][key]
        refuses(lambda n=bad:validate_needs(n))
    for key in ("artifact_id","artifact_digest","receipt_sha256"):
        bad=copy.deepcopy(needs)
        bad[0][key]=""
        refuses(lambda n=bad:validate_needs(n))

    for item,(original,files) in zip(needs,accepted):
        bad=dict(item,artifact_digest="0"*64)
        refuses(lambda:verify_bundle(original,bad,expected))
        bad=dict(item,receipt_sha256="0"*64)
        refuses(lambda:verify_bundle(original,bad,expected))

        def correlated(changed, duplicate=None):
            data=repack(changed,duplicate)
            meta=dict(item,artifact_digest=sha(data),
                      receipt_sha256=sha(changed.get("receipt.json",b"")))
            refuses(lambda:verify_bundle(data,meta,expected))

        correlated({name:value for name,value in files.items() if name!="mutation.json"})
        correlated(dict(files,**{"extra.json":b"{}"}))
        correlated(files,"graph.json")
        # A duplicate JSON key is never an equivalent receipt, even if
        # the two values happen to be equal and the archive was rehashed.
        duplicate_receipt=files["receipt.json"].replace(b"{\n",b"{\n  \"schema\": 1,\n",1)
        require(duplicate_receipt!=files["receipt.json"])
        correlated(dict(files,**{"receipt.json":duplicate_receipt}))
        raw=exact_json(files["receipt.json"])
        for key,value in (("head_sha","1"*40),("base_sha","2"*40),
                          ("run_id",expected["run_id"]+"0"),("run_attempt",expected["run_attempt"]+"0"),
                          ("source_manifest_sha256","3"*64),("snapshot_sha256","4"*64)):
            changed=copy.deepcopy(raw)
            changed["identity"][key]=value
            correlated(dict(files,**{"receipt.json":encoded(changed)}))
        wrong=copy.deepcopy(raw)
        wrong["role"]=next(role for role in ROLES if role!=item["role"])
        correlated(dict(files,**{"receipt.json":encoded(wrong)}))
        wrong=copy.deepcopy(raw)
        wrong["files"]["graph.json"]["sha256"]="5"*64
        correlated(dict(files,**{"receipt.json":encoded(wrong)}))
        baseline=exact_json(files["baseline.json"])
        wrong=copy.deepcopy(baseline)
        wrong["native_exit"]=1
        correlated(dict(files,**{"baseline.json":encoded(wrong)}))
        wrong=copy.deepcopy(baseline)
        wrong["native_roster"]["owner"]="//:other"
        correlated(dict(files,**{"baseline.json":encoded(wrong)}))
        mutation=exact_json(files["mutation.json"])
        for key in ("equivalent","restored"):
            wrong=copy.deepcopy(mutation)
            wrong[key]["publication"]["byte_equal"]=False
            correlated(dict(files,**{"mutation.json":encoded(wrong)}))
        wrong=copy.deepcopy(mutation)
        wrong["equivalent"]["native_roster"]["inventory_sha256"]="6"*64
        correlated(dict(files,**{"mutation.json":encoded(wrong)}))
        # Correlate an alternate roster across every positive and baseline.
        # Matching counts/digests cannot replace the exact serving roster.
        common_wrong=copy.deepcopy(mutation)
        common_baseline=copy.deepcopy(baseline)
        altered_digest="7"*64
        require(altered_digest!=expected["roles"][item["role"]]["native_inventory_sha256"])
        slots=["equivalent","restored"]+(["completion_equivalent"] if item["role"]=="extra-budget" else [])
        for slot in slots:
            common_wrong[slot]["native_roster"]["inventory_sha256"]=altered_digest
        common_baseline["native_inventory_sha256"]=altered_digest
        common_baseline["native_roster"]["inventory_sha256"]=altered_digest
        correlated(dict(files,**{"mutation.json":encoded(common_wrong),
                                 "baseline.json":encoded(common_baseline)}))
        if item["role"]=="extra-budget":
            wrong=copy.deepcopy(mutation)
            wrong.pop("completion_equivalent")
            correlated(dict(files,**{"mutation.json":encoded(wrong)}))
            for key,value in (("policy_sha256","8"*64),("native_exit",1)):
                wrong=copy.deepcopy(mutation)
                wrong["completion_equivalent"][key]=value
                correlated(dict(files,**{"mutation.json":encoded(wrong)}))
            wrong=copy.deepcopy(mutation)
            wrong["completion_equivalent"]["publication"]["byte_equal"]=False
            correlated(dict(files,**{"mutation.json":encoded(wrong)}))
            wrong=copy.deepcopy(mutation)
            wrong["completion_equivalent"]["native_roster"]["inventory_sha256"]="9"*64
            correlated(dict(files,**{"mutation.json":encoded(wrong)}))
        wrong=copy.deepcopy(mutation)
        wrong["mutations"].pop()
        correlated(dict(files,**{"mutation.json":encoded(wrong)}))
        wrong=copy.deepcopy(mutation)
        wrong["mutations"][0]["owners"]=["//:fang"]
        correlated(dict(files,**{"mutation.json":encoded(wrong)}))
        wrong=copy.deepcopy(mutation)
        wrong["mutations"][0]["diagnostic_count"]+=1
        correlated(dict(files,**{"mutation.json":encoded(wrong)}))
        wrong=copy.deepcopy(mutation)
        wrong["mutations"][0]["owner_diagnostics"]["//:fang.tests"]=0
        correlated(dict(files,**{"mutation.json":encoded(wrong)}))
        graph=exact_json(files["graph.json"])
        wrong=copy.deepcopy(graph)
        verdict=next(row for row in wrong["checked_actions"] if row["step"]=="verdict")
        verdict["explicit_no_fallback"]=False
        correlated(dict(files,**{"graph.json":encoded(wrong)}))
    require(count==67,"wrong exact aggregate corruption control inventory")
    return count


def aggregate(readiness,extra,out,expected,needs):
    archives={"readiness-identity":readiness,"extra-budget":extra}
    accepted=[]
    receipts=[]
    for item in needs:
        data=single_archive(archives[item["role"]])
        receipt,files=verify_bundle(data,item,expected)
        accepted.append((data,files))
        receipts.append(receipt)
    require(len(receipts)==2 and {item["role"] for item in receipts}==set(ROLES)
            and all(item["identity"]==expected_identity(expected) for item in receipts)
            and len({(row["baseline_native"]["native_test_count"],row["baseline_native"]["native_inventory_sha256"])
                     for row in receipts})==1,"baseline native inventories differ across exact same source shards")
    # Cross-shard artifact SHA values need not be byte-identical native
    # binaries on different runner instances; each is independently
    # graph-bound to its exact same source snapshot. Compare records,
    # never substitute one build's verdict for the other.
    count=rejection_controls(needs,accepted,expected)
    report={"schema":1,"identity":expected_identity(expected),"completed_shards":needs,
            "actual_receipts":receipts,"finite_aggregate_rejection_controls":count}
    with out.open("xb") as file:
        file.write(encoded(report))
    print("Exact current readiness and extra-budget shards accepted; aggregate corruption controls rejected: "+str(count),flush=True)


def fixture_signal(expected):
    # Synthetic envelope/control fixture only; never upload or treat
    # these records as actual theorem, graph or native test evidence.
    digest=sha(b"public synthetic envelope fixture")
    publication_shape={"byte_equal":True,"bytes":11,"sha256":digest}
    graph={"head_sha":expected["head_sha"],"base_sha":expected["base_sha"],"rattle_commit":PIN,
           "bazel_version":"9.3.1","raw_graph_sha256":digest,"checked_actions":[]}
    for index,(name,(owner,mnemonic,step,crate,tests)) in enumerate(GRAPH_ROLES.items(),1):
        output="bazel-out/k8-fastbuild/bin/"+name
        row={"owner":owner,"mnemonic":mnemonic,"step":step,"crate":crate,"tests":tests,
             "output":output,"output_id":index,"expanded_arguments_sha256":digest}
        if step=="verdict":
            row.update(explicit_no_fallback=True,explicit_axioms=[],declared_axiom_ledger=False,
                actual_native_publication_bytes=publication_shape,
                exact_native_publication={"owner":"//:protocol_test_harness","mnemonic":"RattlePublish",
                    "output":"bazel-out/k8-fastbuild/bin/protocol_test_harness","output_id":99,
                    "target_id":13,"verdict_input":output,"verdict_input_id":index,
                    "arguments_sha256":digest})
        graph["checked_actions"].append(row)
    needs,accepted=[],[]
    for number,role in enumerate(ROLES,1):
        spec=expected["roles"][role]
        roster={"output":"bazel-out/k8-fastbuild/bin/fang.tests.test-list","output_id":100,
                "owner":"//:fang.tests","mnemonic":"RattleTestList","raw_graph_sha256":digest,
                "list_sha256":digest,"test_count":spec["native_test_count"],
                "inventory_sha256":spec["native_inventory_sha256"]}
        def positive(policy):
            return {"policy_sha256":policy,"build_exit":0,"native_exit":0,
                    "build_decoded_log_sha256":digest,"native_decoded_log_sha256":digest,
                    "raw_graph_sha256":digest,"publication":publication_shape,
                    "explicit_no_fallback":True,"explicit_axioms":[],"declared_axiom_ledger":False,"native_roster":roster}
        mutation={"schema":1,"role":role,"policy":spec["policy"],
                  "snapshot_sha256":expected["snapshot_sha256"],
                  "original_policy_sha256":spec["original_policy_sha256"],
                  "equivalent":positive(spec["equivalent_policy_sha256"]),
                  "restored":positive(spec["original_policy_sha256"]),"mutations":[]}
        if role=="extra-budget":
            mutation["diagnostic_controls"]=True
            mutation["completion_equivalent"]=positive(spec["completion_equivalent_policy_sha256"])
        for expected_row in spec["mutations"]:
            # Genuine counted readiness fixture: one owner has two
            # different diagnostics, the other has one. The historical
            # checker intentionally admits this; the envelope must
            # record 3 rather than falsify the evidence as 2.
            owner_count=2 if role=="readiness-identity" and expected_row["index"]==0 else 1
            mutation["mutations"].append({**expected_row,"compiler_exit":1,
                "owners":["//:fang","//:fang.tests"],"owner_diagnostics":{"//:fang":owner_count,"//:fang.tests":1},
                "diagnostic_count":owner_count+1,"decoded_log_sha256":digest})
        baseline={"schema":1,"role":role,"build_exit":0,"native_exit":0,
                  "build_log_sha256":digest,"native_log_sha256":digest,
                  "native_test_count":spec["native_test_count"],
                  "native_inventory_sha256":spec["native_inventory_sha256"],
                  "finite_log_rejections":8,"native_roster":roster}
        files={"graph.json":encoded(graph),"mutation.json":encoded(mutation),"baseline.json":encoded(baseline)}
        receipt=receipt_for(role,expected,files)
        require(receipt["dual_owner_diagnostics"]==2*len(spec["mutations"])+(1 if role=="readiness-identity" else 0))
        files["receipt.json"]=encoded(receipt)
        archive=repack(files)
        item={"role":role,"result":"success","artifact_id":str(number),
              "artifact_digest":sha(archive),"receipt_sha256":sha(files["receipt.json"])}
        verified,actual_files=verify_bundle(archive,item,expected)
        require(verified==receipt)
        needs.append(item)
        accepted.append((archive,actual_files))
    validate_needs(needs)
    count=rejection_controls(needs,accepted,expected)
    print("Finite synthetic shard-envelope controls accepted exact counted positives and rejected "
          +str(count)+" corruptions; no actual proof run",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    job=sub.add_parser("assemble")
    job.add_argument("--role",choices=sorted(ROLES),required=True)
    job.add_argument("--directory",type=Path,required=True)
    job.add_argument("--build-log",type=Path,required=True)
    job.add_argument("--native-log",type=Path,required=True)
    sub.add_parser("preflight")
    sub.add_parser("fixtures")
    combined=sub.add_parser("aggregate")
    combined.add_argument("--readiness",type=Path,required=True)
    combined.add_argument("--extra",type=Path,required=True)
    combined.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    expected=expected_source()
    if args.action=="assemble":
        require(os.environ["RATTLE_COMMIT"]==PIN)
        assemble(args.role,args.directory,args.build_log,args.native_log,expected)
    elif args.action=="preflight":
        current_needs()
    elif args.action=="fixtures":
        fixture_signal(expected)
    else:
        aggregate(args.readiness,args.extra,args.out,expected,current_needs())


if __name__=="__main__":
    try:
        main()
    except (AssertionError,ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError) as error:
        # Never render an untrusted artifact value, path, environment or
        # arbitrary exception. A static failure remains a failed check.
        print("Exact readiness shard gate refused evidence ("+type(error).__name__+")",file=sys.stderr)
        raise SystemExit(1) from None
