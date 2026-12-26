"""Trusted-master-only pilot for the existing standard Rattle proof cache.

No cache writer, new remote service or downloaded executable is added.
A warm run requires the exact existing master namespace, pinned compiler
and module face. A miss or ineligible layout takes the actual cold path.
The current PR upstream smoke uses a different root action-path namespace;
only the separate external-root experiment is eligible for this cache.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


ROOT=Path(__file__).resolve().parents[1]
REPO="hvckfy/Rattle-Fang"
PIN="3237c1496bb7566637d2bacf51c67d8c984d4e56"
RATTLE_TREE="9493ee9075eac51400db09d3dbdb5c37357a0a0f"
COMPILER_SHA="f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
KEY="rattle-proofs-v1-"+PIN+"-2764a48a8f6bc0ce67835b50d431cd05b1907905109e9a381103a28e4f4cacd5"
ROOT_MODULE="d0bf398fec93f8ad27c0f5162b434bf5d50a9843"
LINT_MODULE="21cc4e806a264266fbb8161ea1f2c219999900a7"
SEED_WORKFLOW="3c58679293005df823ac98a4e5764aa9a76dd2e0"
TOOL_WORKFLOW_ID=465502060
TOOL_COLD_PATHS=("tools/rattle-lint",".bazelversion","MODULE.bazel",
    ".github/workflows/proof-cache.yml",".github/workflows/rattle-lint-tool.yml",
    ".github/workflows/lint-trusted-review.yml","scripts/ci-standard-proof-cache.py",
    "tools/api/trusted_review.py")
HEX40=re.compile(r"[0-9a-f]{40}")
HEX64=re.compile(r"[0-9a-f]{64}")
NUM=re.compile(r"[1-9][0-9]*")
MAX_RAW=64*1024*1024
API_TOKEN=None


def require(ok,reason="invalid exact trusted proof-cache pilot evidence"):
    if not ok:
        raise AssertionError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def git(*args,cwd=ROOT):
    return subprocess.check_output(["git","-C",str(cwd),*args],stderr=subprocess.PIPE,timeout=90)


def json_bytes(value):
    return (json.dumps(value,sort_keys=True,indent=2,ensure_ascii=True)+"\n").encode()


def exact_json(raw):
    def pairs(items):
        result={}
        for key,value in items:
            require(key not in result,"duplicate trusted cache evidence field")
            result[key]=value
        return result
    return json.loads(raw.decode("utf-8",errors="strict"),object_pairs_hook=pairs)


def regular(path):
    require(path.is_file() and not path.is_symlink() and stat.S_ISREG(path.lstat().st_mode),
            "missing exact ordinary trusted source/output")
    return path.read_bytes()


def checked_source(path):
    raw=git("show","HEAD:"+path)
    require(regular(ROOT/path)==raw,"detached trusted source file")
    return raw


def blob(raw):
    return hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()


def trusted_identity():
    head=os.environ["GITHUB_SHA"]
    event=os.environ["GITHUB_EVENT_NAME"]
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ["GITHUB_REPOSITORY"]==REPO
            and os.environ["GITHUB_REF"]=="refs/heads/master" and event in ("workflow_run","push","workflow_dispatch")
            and HEX40.fullmatch(head) and git("rev-parse","HEAD").decode().strip()==head
            and not git("status","--porcelain","--untracked-files=no")
            and os.environ.get("GITHUB_WORKFLOW_SHA")==head
            and os.environ.get("GITHUB_WORKFLOW_REF") in (
                REPO+"/.github/workflows/lint-trusted-review.yml@refs/heads/master",
                REPO+"/.github/workflows/ci-warm-cache-pilot.yml@refs/heads/master"),
            "wrong exact reviewed default-branch source")
    run,attempt=os.environ["GITHUB_RUN_ID"],os.environ["GITHUB_RUN_ATTEMPT"]
    require(NUM.fullmatch(run) and NUM.fullmatch(attempt))
    return {"head":head,"tree":git("rev-parse","HEAD^{tree}").decode().strip(),
            "run_id":run,"run_attempt":attempt,"event":event,"ref":"refs/heads/master"}


def exact_setup():
    rattle=Path(os.environ["RATTLE_WORKSPACE"]).resolve(strict=True)
    require(rattle.name=="rattle" and rattle.is_dir()
            and os.environ["RATTLE_COMMIT"]==PIN
            and git("rev-parse","HEAD",cwd=rattle).decode().strip()==PIN
            and git("rev-parse","HEAD^{tree}",cwd=rattle).decode().strip()==RATTLE_TREE
            and not git("status","--porcelain","--untracked-files=no",cwd=rattle)
            and sha(regular(rattle/"build/rattle"))==COMPILER_SHA,
            "wrong exact installed reviewed Rattle compiler/source")
    require(subprocess.check_output(["bazel","--version"],cwd=ROOT,timeout=90).strip()==b"bazel 9.3.1")
    return rattle


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,msg,headers,newurl):
        return None


def api(path,query):
    # Only the existing trusted workflow's read-only Actions metadata
    # credential is used. Never follow redirects or print tokens/URLs,
    # responses, error text or arbitrary remote content.
    require(path in ("actions/caches","actions/workflows/rattle-lint-tool.yml/runs"))
    require(bool(API_TOKEN))
    url="https://api.github.com/repos/"+REPO+"/"+path+"?"+urllib.parse.urlencode(query)
    request=urllib.request.Request(url,headers={"Authorization":"Bearer "+API_TOKEN,
        "Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28",
        "User-Agent":"Fang-trusted-standard-cache-pilot"})
    with urllib.request.build_opener(NoRedirect()).open(request,timeout=25) as response:
        require(response.status==200)
        raw=response.read(4*1024*1024+1)
        require(len(raw)<=4*1024*1024)
        return exact_json(raw)


def exact_master_cache_page(value):
    rows=value["actions_caches"]
    require(isinstance(rows,list) and type(value.get("total_count")) is int
            and value["total_count"]==len(rows)<=100,
            "truncated or ambiguous master cache metadata page")
    require(all(isinstance(row,dict) for row in rows),"malformed master cache metadata row")
    matches=[row for row in rows if row.get("key")==KEY and row.get("ref")=="refs/heads/master"]
    # The cache action has no ref input. Requiring the actual workflow to
    # run on default master, exact key, no restore-keys and independently
    # matching master metadata prevents PR-ref shadow-cache selection.
    require(len(matches)==1,"missing or ambiguous exact master proof cache")
    row=matches[0]
    require(type(row.get("id")) is int and row["id"]>0
            and type(row.get("size_in_bytes")) is int and row["size_in_bytes"]>0
            and isinstance(row.get("version"),str) and HEX64.fullmatch(row["version"]),
            "malformed exact master cache metadata")
    return {"id":row["id"],"key":KEY,"ref":"refs/heads/master","version":row["version"],
            "size_in_bytes":row["size_in_bytes"]}


def trusted_master_cache():
    return exact_master_cache_page(api("actions/caches",
        {"ref":"refs/heads/master","key":KEY,"per_page":"100"}))


def master_cache_page_controls():
    row={"id":1,"size_in_bytes":10,"version":"a"*64,"key":KEY,"ref":"refs/heads/master"}
    require(exact_master_cache_page({"total_count":1,"actions_caches":[row]})==row)
    corrupt=(
        {"total_count":2,"actions_caches":[row]},
        {"total_count":True,"actions_caches":[row]},
        {"total_count":2,"actions_caches":[row,dict(row,id=2)]},
        {"total_count":1,"actions_caches":[dict(row,ref="refs/pull/1/merge")]},
        {"total_count":1,"actions_caches":[dict(row,key=KEY+"-prefix")]},
        {"total_count":1,"actions_caches":[dict(row,version="wrong")]},
        {"total_count":1,"actions_caches":["invalid"]},
        {"total_count":0,"actions_caches":[]},
    )
    count=0
    for value in corrupt:
        try:
            exact_master_cache_page(value)
        except AssertionError:
            count+=1
        else:
            raise AssertionError("corrupt exact master metadata page accepted")
    return count


def cold_tool_witness():
    commit=git("log","--first-parent","-1","--format=%H","--",*TOOL_COLD_PATHS).decode().strip()
    require(HEX40.fullmatch(commit),"missing exact default-branch tool/pin change")
    # The current cold push workflow is the same source as that exact
    # relevant first-parent commit. Its reviewed master push branch never
    # restores the proof cache, unlike its ordinary PR branch.
    path=".github/workflows/rattle-lint-tool.yml"
    require(git("show",commit+":"+path)==checked_source(path),"wrong current cold witness workflow source")
    value=api("actions/workflows/rattle-lint-tool.yml/runs",
            {"event":"push","head_sha":commit,"status":"success","per_page":"20"})
    matches=[row for row in value["workflow_runs"] if row.get("head_sha")==commit
              and row.get("head_branch")=="master" and row.get("event")=="push"
              and row.get("conclusion")=="success" and row.get("status")=="completed"
              and row.get("workflow_id")==TOOL_WORKFLOW_ID
              and row.get("repository",{}).get("full_name")==REPO]
    require(bool(matches),"no successful exact current trusted tool cold witness")
    row=max(matches,key=lambda item:item["id"])
    require(type(row.get("id")) is int and row["id"]>0
            and type(row.get("run_attempt")) is int and row["run_attempt"]>0)
    return {"head":commit,"workflow_id":TOOL_WORKFLOW_ID,"run_id":row["id"],"run_attempt":row["run_attempt"]}


def tool_source_manifest():
    records={}
    rows=git("ls-tree","-r","-z","--full-tree","HEAD","--","tools/rattle-lint")
    for item in rows.decode("utf-8",errors="strict").split("\0"):
        if not item:
            continue
        meta,path=item.split("\t",1)
        mode,kind,identity=meta.split(" ")
        require(path.startswith("tools/rattle-lint/") and path not in records
                and all(part not in ("",".","..") for part in path.split("/"))
                and mode in ("100644","100755") and kind=="blob" and HEX40.fullmatch(identity),
                "unexpected trusted tool source inventory")
        actual=ROOT/path
        raw=checked_source(path)
        require(actual.resolve(strict=True)==actual and blob(raw)==identity and bool(actual.stat().st_mode&0o111)==(mode=="100755"),
                "wrong exact reviewed native tool source leaf")
        records[path]={"mode":mode,"blob":identity,"sha256":sha(raw)}
    require("tools/rattle-lint/BUILD.bazel" in records and "tools/rattle-lint/cli/main.rt" in records
            and "tools/rattle-lint/src/lib.rt" in records and bool(records),"missing actual trusted tool source")
    return {"files":len(records),"sha256":sha(json_bytes(records))}


def choose(kind,mode,out):
    identity=trusted_identity()
    exact_setup()
    record={"schema":1,"identity":identity,"kind":kind,"requested":mode,"use_cache":False,
            "rattle_commit":PIN,"bazel_version":"9.3.1","compiler_sha256":COMPILER_SHA,
            "finite_cache_decision_rejections":cache_policy_controls(),
            "finite_standard_action_rejections":standard_signature_controls(),
            "finite_master_cache_page_rejections":master_cache_page_controls(),
            "finite_process_telemetry_rejections":telemetry_controls()}
    if kind=="lint":
        record["tool_source_manifest"]=tool_source_manifest()
    if mode=="cold":
        record["reason"]="explicit-cold"
    else:
        try:
            require(kind in ("lint","external-smoke"),"direct upstream action path is not a cache consumer")
            require(os.environ.get("REQUESTED_CACHE_KEY")==KEY,"wrong exact producer cache key")
            require(checked_source(".bazelversion")==b"9.3.1\n"
                    and blob(checked_source("MODULE.bazel"))==ROOT_MODULE
                    and blob(checked_source(".github/workflows/proof-cache.yml"))==SEED_WORKFLOW,
                    "changed reviewed producer module/pins")
            if kind=="lint":
                require(checked_source("tools/rattle-lint/.bazelversion")==checked_source(".bazelversion")
                    and blob(checked_source("tools/rattle-lint/MODULE.bazel"))==LINT_MODULE,
                    "standalone lint tool cache action path/pin mismatch")
                record["cold_tool_witness"]=cold_tool_witness()
            record["master_cache"]=trusted_master_cache()
            record["use_cache"]=True
            record["reason"]="exact-trusted-master-standard-cache"
        except (AssertionError,ValueError,TypeError,KeyError,OSError,urllib.error.URLError,subprocess.SubprocessError):
            # A missing authorization/producer/cold witness/key/layout
            # never licenses a different cache. Continue with the same
            # actual cold build and test path.
            record["reason"]="ineligible-or-unavailable-exact-cache-cold-path"
    with out.open("xb") as file:
        file.write(json_bytes(record))
    with Path(os.environ["GITHUB_OUTPUT"]).open("a",encoding="utf-8") as file:
        file.write("use_cache="+str(record["use_cache"]).lower()+"\n")
    print("Trusted standard cache policy: "+kind+" "+record["reason"],flush=True)


def cache_decision(policy,hit,matched,primary):
    require(hit in ("","false","true"),"malformed cache hit state")
    if not policy["use_cache"]:
        require(not hit and not matched and not primary,"unapproved cache restore result")
        return False
    if hit!="true":
        require(not matched and primary in ("",KEY),"unapproved nonexact cache match")
        return False
    require(primary==matched==KEY and policy["master_cache"]["ref"]=="refs/heads/master"
            and policy["master_cache"]["key"]==KEY,"wrong restored exact trusted master key")
    return True


def cache_policy_controls():
    # Finite cache-decision controls only; no actual cache service or
    # proof result is simulated as trusted evidence.
    cold={"use_cache":False}
    warm={"use_cache":True,"master_cache":{"ref":"refs/heads/master","key":KEY}}
    require(cache_decision(cold,"","","") is False
            and cache_decision(warm,"false","",KEY) is False
            and cache_decision(warm,"true",KEY,KEY) is True)
    variants=(
        (cold,"true",KEY,KEY),(cold,"false","",KEY),
        (warm,"true",KEY+"-wrong",KEY),(warm,"true",KEY,KEY+"-wrong"),
        (warm,"false",KEY,KEY),(warm,"unknown","",KEY),
        ({"use_cache":True,"master_cache":{"ref":"refs/pull/1/merge","key":KEY}},"true",KEY,KEY),
        ({"use_cache":True,"master_cache":{"ref":"refs/heads/master","key":KEY+"-wrong"}},"true",KEY,KEY),
    )
    count=0
    for args in variants:
        try:
            cache_decision(*args)
        except AssertionError:
            count+=1
        else:
            raise AssertionError("corrupt cache provenance decision accepted")
    return count


def cache_flags(policy):
    require(policy["identity"]==trusted_identity() and policy["rattle_commit"]==PIN
            and policy["finite_cache_decision_rejections"]==8
            and policy["finite_standard_action_rejections"]==12
            and policy["finite_master_cache_page_rejections"]==8
            and policy["finite_process_telemetry_rejections"]==10)
    hit=os.environ.get("CACHE_HIT","")
    matched=os.environ.get("CACHE_MATCHED_KEY","")
    primary=os.environ.get("CACHE_PRIMARY_KEY","")
    if not cache_decision(policy,hit,matched,primary):
        return ["--disk_cache=","--remote_cache="],False
    directory=Path.home()/".cache/rattle-proofs"
    require(directory.is_dir() and not directory.is_symlink()
            and directory.resolve(strict=True)==directory,"detached restored standard cache directory")
    # No save action, no broad restore key, no remote endpoint/token.
    # Local additions on this fresh runner are discarded after the job.
    return ["--disk_cache="+str(directory),"--remote_cache="],True


PROCESS_CATEGORIES={"action cache hit","disk cache hit","internal",
                    "processwrapper-sandbox","linux-sandbox","local","worker"}


def process_telemetry(text,must_build):
    # The pinned Bazel emits exactly one ordinary process summary for
    # actual successful builds/runs/tests. Do not count words appearing
    # in arbitrary diagnostics, native output, or repeated summaries.
    rows=re.findall(r"^INFO: ([0-9]+) process(?:es)?(?:: ([^\r\n]*))?\.$",text,re.MULTILINE)
    require(len(rows)<=1 and (bool(rows) or not must_build),"missing or duplicate actual Bazel process summary")
    if not rows:
        return {"reported_processes":None,"reported_non_action_category_sum":None,
                "category_sum_matches_reported_actions":None,"reported_disk_cache_hits":0,
                "reported_action_cache_hits":None,"process_summary_reports":0}
    total,breakdown=rows[0]
    total=int(total)
    require(total>0 or not breakdown,"unexpected breakdown for exact zero-action summary")
    parts=breakdown.split(", ") if breakdown else []
    counts=[re.fullmatch(r"([0-9]+) ([^,]+)",part) for part in parts]
    require(all(counts) and (bool(counts) or total==0),"malformed actual Bazel process category")
    categories={}
    for row in counts:
        category=row.group(2)
        if category in ("disk cache hits","action cache hits"):
            category=category[:-1]
        require(category in PROCESS_CATEGORIES and category not in categories,
                "unreviewed or duplicate actual Bazel process category")
        categories[category]=int(row.group(1))
    # Pinned Bazel9.3.1 SpawnStats.java explicitly warns that its
    # displayed total counts actions, not spawns, excludes action-cache
    # hits, and cache-hit counts are not actually executed processes.
    # A single action may have multiple spawns. Preserve both counts and
    # their discrepancy, not an arithmetic acceptance condition, and
    # never turn these incompatible denominators into a hit ratio.
    actions=categories.pop("action cache hit",None if total==0 and not breakdown else 0)
    subtotal=sum(categories.values())
    return {"reported_processes":total,"reported_non_action_category_sum":subtotal,
            "category_sum_matches_reported_actions":subtotal==total,
            "reported_disk_cache_hits":categories.get("disk cache hit",0),
            "reported_action_cache_hits":actions,"process_summary_reports":1}


def telemetry_controls():
    require(process_telemetry("ignored 99 disk cache hits\nINFO: 90 processes: 56 disk cache hit, 16 internal, 18 processwrapper-sandbox.\n",True)
            =={"reported_processes":90,"reported_non_action_category_sum":90,
                "category_sum_matches_reported_actions":True,"reported_disk_cache_hits":56,
                "reported_action_cache_hits":0,"process_summary_reports":1})
    # Exact observed pinned Bazel summary: successful #39 hosted job
    # 160096768574 had 22 action-cache hits outside its eight actions.
    require(process_telemetry("INFO: 8 processes: 22 action cache hit, 3 internal, 5 processwrapper-sandbox.\n",True)
            =={"reported_processes":8,"reported_non_action_category_sum":8,
                "category_sum_matches_reported_actions":True,"reported_disk_cache_hits":0,
                "reported_action_cache_hits":22,"process_summary_reports":1})
    # Exact observed successful cold direct #442 socket job
    # 160136368084: the number of categories exceeds reported actions.
    require(process_telemetry("INFO: 12 processes: 6 internal, 7 processwrapper-sandbox.\n",True)
            =={"reported_processes":12,"reported_non_action_category_sum":13,
                "category_sum_matches_reported_actions":False,"reported_disk_cache_hits":0,
                "reported_action_cache_hits":0,"process_summary_reports":1})
    require(process_telemetry("INFO: 4 processes: 12 action cache hits, 3 disk cache hits, 1 internal.\n",True)
            =={"reported_processes":4,"reported_non_action_category_sum":4,
                "category_sum_matches_reported_actions":True,"reported_disk_cache_hits":3,
                "reported_action_cache_hits":12,"process_summary_reports":1})
    # Bazel suppresses the complete breakdown for total==0, so no
    # independently reported action-cache count can be inferred there.
    require(process_telemetry("INFO: 0 processes.\n",True)
            =={"reported_processes":0,"reported_non_action_category_sum":0,
                "category_sum_matches_reported_actions":True,"reported_disk_cache_hits":0,
                "reported_action_cache_hits":None,"process_summary_reports":1})
    require(process_telemetry("no process summary",False)["process_summary_reports"]==0)
    count=0
    for value in ("99 disk cache hits","INFO: 1 process.",
                  "INFO: 2 processes: 1 disk cache hit, 1 disk cache hit.",
                  "INFO: 1 process: 1 internal.\nINFO: 1 process: 1 internal.",
                  "INFO: 1 process: bogus.",
                  "INFO: 1 process: 1 unreviewed-runner.",
                  "INFO: 1 process: 1 remote cache hit.",
                  "INFO: 1 process: 2 action cache hit, 3 action cache hits, 1 internal.",
                  "INFO: 2 processes: 1 internal, 1 internal.",
                  "INFO: 1 process: 1 disk cache hit, 1 disk cache hits."):
        try:
            process_telemetry(value,True)
        except AssertionError:
            count+=1
        else:
            raise AssertionError("corrupt actual process telemetry accepted")
    return count


def command(args,cwd,timeout=1800,input_bytes=None,must_build=False):
    start=time.monotonic_ns()
    run=subprocess.run(args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                       input=input_bytes,timeout=timeout)
    elapsed=time.monotonic_ns()-start
    require(len(run.stdout)+len(run.stderr)<=MAX_RAW,"unbounded trusted pilot output")
    combined=run.stdout+b"\n"+run.stderr
    # Logs are ordinary public tool diagnostics; retain only summaries
    # and digests in the scrubbed artifact, not raw stdout or command env.
    text=combined.decode("utf-8",errors="strict")
    summary={"elapsed_ns":elapsed,"exit":run.returncode,"log_sha256":sha(combined),
             **process_telemetry(text,must_build and run.returncode==0)}
    return run,summary


def graph_query(cwd,options,query):
    run,summary=command(["bazel","aquery",*options,"--output=jsonproto","--include_commandline=true",
                         "--include_artifacts=true","--include_param_files=true",query],cwd)
    require(run.returncode==0,"actual graph query failed")
    return exact_json(run.stdout),sha(run.stdout)


class Graph:
    def __init__(self,value):
        self.actions=value["actions"]
        self.artifacts={int(row["id"]):row for row in value["artifacts"]}
        self.fragments={int(row["id"]):row for row in value["pathFragments"]}
        self.targets={int(row["id"]):row["label"] for row in value["targets"]}
        self.deps={int(row["id"]):row for row in value["depSetOfFiles"]}
        require(all(len(value[name])==len(getattr(self,attr)) for name,attr in
                    (("artifacts","artifacts"),("pathFragments","fragments"),("targets","targets"),
                     ("depSetOfFiles","deps"))),"duplicate actual graph identity")
        self.memo={}

    def path(self,number):
        number=int(number)
        identifier=int(self.artifacts[number]["pathFragmentId"])
        seen=set()
        parts=[]
        while identifier:
            require(identifier not in seen and identifier in self.fragments,"invalid actual graph path")
            seen.add(identifier)
            row=self.fragments[identifier]
            label=row["label"]
            require(isinstance(label,str) and label and all(part not in ("",".","..") for part in label.split("/")))
            parts.append(label)
            identifier=int(row.get("parentId",0))
        return "/".join(reversed(parts))

    def inputs(self,action):
        def visit(identifier,active):
            if identifier in self.memo:
                return self.memo[identifier]
            require(identifier not in active and identifier in self.deps,"invalid actual input depset")
            row=self.deps[identifier]
            ids={int(i) for i in row.get("directArtifactIds",[])}
            for child in row.get("transitiveDepSetIds",[]):
                ids.update(visit(int(child),active|{identifier}))
            self.memo[identifier]=ids
            return ids
        ids=set()
        for identifier in action.get("inputDepSetIds",[]):
            ids.update(visit(int(identifier),set()))
        return sorted(self.path(i) for i in ids)

    def args(self,action):
        parameters={}
        for row in action.get("paramFiles",[]):
            require(row["execPath"] not in parameters)
            parameters[row["execPath"]]=row["arguments"]
        def expand(words,active):
            for word in words:
                if word.startswith("@"):
                    key=word[1:]
                    require(key in parameters and key not in active,"unknown action parameter file")
                    yield from expand(parameters[key],active|{key})
                else:
                    yield word
        return list(expand(action["arguments"],set()))

    def owner(self,action):
        return self.targets[int(action["targetId"])]

    def outputs(self,action):
        return [self.path(i) for i in action.get("outputIds",[])]


# Pinned Rattle bazel/BUILD.bazel and logic.bzl declare these exact
# logical hash/checked-logic producers and the compiler copy recipe.
# The action-layout pilot must include all seven, not just library
# theorem actions or generic shell actions that happen to match.
STANDARD_FIXED_ACTIONS={
    "rattle+//:bootstrapped":("Genrule","rattle"),
    "rattle+//bazel:compiler_logic":("Action","bazel/compiler_logic.hashes"),
    "rattle+//bazel:stated_logic":("Action","bazel/stated_logic.hashes"),
    "rattle+//bazel:logic":("Action","bazel/logic.hashes"),
    "rattle+//bazel:linux_logic":("Action","bazel/linux_logic.hashes"),
    "rattle+//bazel:checked_logic":("RattleLogic","bazel/checked_logic"),
    "rattle+//bazel:checked_linux_logic":("RattleLogic","bazel/checked_linux_logic"),
}
STANDARD_MNEMONICS={"RattleInterface","RattleBodies","RattleContracts",
                    "RattleTheorem","RattleTyping","RattleLogic","Action","Genrule"}
STANDARD_OUTPUT=re.compile(r"bazel-out/([^/]+)/bin/external/rattle\+/(.+)")


def standard_inventory(records,claims):
    seen=set()
    fixed={}
    for row in records:
        owner,role,outputs=row["owner"],row["role"],row["outputs"]
        require(bool(outputs) and len(outputs)==len(set(outputs))
                and all(STANDARD_OUTPUT.fullmatch(path) for path in outputs),
                "different actual standard action path namespace")
        for path in outputs:
            require(path not in seen and claims.get(path)==[(owner,role)],
                    "competing exact selected standard output producer")
            seen.add(path)
        if owner in STANDARD_FIXED_ACTIONS:
            expected_role,expected_output=STANDARD_FIXED_ACTIONS[owner]
            require(owner not in fixed and role==expected_role and len(outputs)==1
                    and STANDARD_OUTPUT.fullmatch(outputs[0]).group(2)==expected_output,
                    "wrong exact standard fixed action owner/role/output")
            fixed[owner]={"role":role,"output":outputs[0]}
        elif role in ("RattleLogic","Action","Genrule"):
            # Only the seven pinned actual compiler/logic producers are
            # considered in this scoped layout signature. Other selected
            # library action roles cannot stand in for one of them.
            require(not any(STANDARD_OUTPUT.fullmatch(path).group(2)==expected
                            for path in outputs for _,expected in STANDARD_FIXED_ACTIONS.values()),
                    "wrong exact fixed standard producer owner")
    require(set(fixed)==set(STANDARD_FIXED_ACTIONS)
            and len({STANDARD_OUTPUT.fullmatch(row["output"]).group(1) for row in fixed.values()})==1
            and any(row["role"]=="RattleTheorem" for row in records)
            and any(row["role"]=="RattleTyping" for row in records),
            "missing exact selected standard action roles")
    return fixed


def standard_signature_controls():
    # Finite corruption controls for the same actual output-ownership
    # inventory function. The synthetic rows are never actual evidence.
    records=[{"owner":owner,"role":role,"outputs":["bazel-out/k8-fastbuild/bin/external/rattle+/"+output]}
             for owner,(role,output) in STANDARD_FIXED_ACTIONS.items()]
    records += [{"owner":"rattle+//library/std:std","role":role,
                 "outputs":["bazel-out/k8-fastbuild/bin/external/rattle+/library/std/std."+suffix]}
                for role,suffix in (("RattleTheorem","theorem"),("RattleTyping","typing"))]
    def claims_for(rows):
        result={}
        for row in rows:
            for path in row["outputs"]:
                result.setdefault(path,[]).append((row["owner"],row["role"]))
        return result
    require(len(standard_inventory(records,claims_for(records)))==7)
    bad=[]
    for owner in ("rattle+//bazel:checked_logic","rattle+//bazel:checked_linux_logic",
                  "rattle+//bazel:linux_logic","rattle+//:bootstrapped"):
        bad.append([dict(row) for row in records if row["owner"]!=owner])
    for key,value in (("role","Action"),("owner","rattle+//bazel:other"),
                      ("outputs",["bazel-out/k8-fastbuild/bin/external/rattle+/bazel/wrong"]),
                      ("outputs",[records[5]["outputs"][0],records[5]["outputs"][0]+"-extra"]),
                      ("outputs",["bazel-out/k8-fastbuild/bin/bazel/checked_logic"])):
        rows=[dict(row) for row in records]
        rows[5][key]=value
        bad.append(rows)
    duplicate=[dict(row) for row in records]
    duplicate.append(dict(records[5],outputs=[records[5]["outputs"][0].replace("k8-fastbuild","other-config")]))
    bad.append(duplicate)
    wrong_config=[dict(row) for row in records]
    wrong_config[5]["outputs"]=[records[5]["outputs"][0].replace("k8-fastbuild","other-config")]
    bad.append(wrong_config)
    count=0
    for rows in bad:
        try:
            standard_inventory(rows,claims_for(rows))
        except AssertionError:
            count+=1
        else:
            raise AssertionError("corrupt standard fixed action inventory accepted")
    foreign=claims_for(records)
    foreign[records[5]["outputs"][0]].append(("rattle+//other:unselected","Other"))
    try:
        standard_inventory(records,foreign)
    except AssertionError:
        count+=1
    else:
        raise AssertionError("competing unselected producer accepted")
    require(count==12)
    return count


def standard_signature(value):
    # This is an action-layout comparison, not a new independent proof
    # verdict for every standard library theorem. Actual builds/tests
    # still execute and the existing std-only seed remains unchanged.
    graph=Graph(value)
    records=[]
    claims={}
    for action in graph.actions:
        owner=graph.owner(action).lstrip("@")
        role=action["mnemonic"]
        outputs=graph.outputs(action)
        for path in outputs:
            if STANDARD_OUTPUT.fullmatch(path):
                claims.setdefault(path,[]).append((owner,role))
        if not re.fullmatch(r"@{1,2}rattle\+//(?:library/[^:]+:[^:]+|bazel:[^:]+|:bootstrapped)",
                            graph.owner(action)):
            continue
        if role not in STANDARD_MNEMONICS:
            continue
        args=graph.args(action)
        environment=action.get("environmentVariables",[])
        require(len(environment)==len({row["key"] for row in environment}),
                "duplicate actual standard action environment key")
        records.append({"owner":owner,"role":role,"outputs":sorted(outputs),
            "argv_sha256":sha(json_bytes(args)),
            "inputs_sha256":sha(json_bytes(graph.inputs(action))),
            "environment_sha256":sha(json_bytes(sorted(environment,key=lambda row:row["key"])))})
    fixed=standard_inventory(records,claims)
    records.sort(key=lambda row:(row["owner"],row["role"],row["outputs"]))
    return {"signature_sha256":sha(json_bytes(records)),"selected_action_count":len(records),
            "fixed_action_inventory":fixed,"external_root":"rattle+"}


def native_publication(value,cwd,target):
    graph=Graph(value)
    def unique(label,suffix,role):
        rows=[(path,act) for act in graph.actions for path in graph.outputs(act)
              if PurePosixPath(path).name==suffix and graph.owner(act)==label]
        require(len(rows)==1 and rows[0][1]["mnemonic"]==role,"missing actual native producer")
        return rows[0]
    verdict,act=unique("//:"+target,target+".verdict","RattleVerdict")
    published,pub=unique("//:"+target,target,"RattlePublish")
    parent=PurePosixPath(verdict).parent
    require(len(parent.parts)==3 and parent.parts[0]=="bazel-out" and parent.parts[-1]=="bin"
            and published==str(parent/target),"wrong actual native configured output")
    argv=graph.args(act)
    require(argv.count("--no-fallback")==1
            and not any(word=="--axiom" or word.startswith("--axiom=") or word in ("--fallback","--if-io-tests")
                        for word in argv)
            and all(not path.endswith(".verdict.axioms") for path in graph.outputs(act))
            and graph.args(pub)==["/bin/bash","-c",'cp "$1" "$2"',"",verdict,published]
            and graph.inputs(pub)==[verdict] and graph.outputs(pub)==[published],
            "weakened or detached actual native graph")
    a,b=cwd/verdict,cwd/published
    bin_alias=cwd/"bazel-bin"
    require(a.is_file() and not a.is_symlink() and b.is_file() and not b.is_symlink()
            and bin_alias.resolve(strict=True)==a.parent.resolve(strict=True)==b.parent.resolve(strict=True)
            and (bin_alias/(target+".verdict")).samefile(a)
            and (bin_alias/target).samefile(b)
            and not a.samefile(b) and bool(b.stat().st_mode&0o111),
            "detached actual materialized native output/copy")
    for ledger in (bin_alias/(target+".verdict.axioms"),a.parent/(target+".verdict.axioms")):
        require(not ledger.is_symlink()
                and (not ledger.exists() or ledger.is_file() and ledger.stat().st_size==0),
                "nonzero or detached actual native axiom ledger")
    left,right=regular(a),regular(b)
    require(len(left)>=64 and left[:6]==b"\x7fELF\x02\x01" and left[18:20]==b"\x3e\x00"
            and left==right,"actual x86-64 ELF verdict/publication bytes differ")
    return {"byte_equal":True,"bytes":len(left),"sha256":sha(left),"no_fallback":True,
            "declared_axiom_ledger":False}


def run_lint(policy,out):
    rattle=exact_setup()
    require(policy["kind"]=="lint" and policy["tool_source_manifest"]==tool_source_manifest())
    flags,used=cache_flags(policy)
    cwd=ROOT/"tools/rattle-lint"
    require(checked_source("tools/rattle-lint/.bazelversion")==b"9.3.1\n"
            and subprocess.check_output(["bazel","--version"],cwd=cwd,timeout=90).strip()==b"bazel 9.3.1")
    options=["--override_module=rattle="+str(rattle),"--sandbox_default_allow_network=false",
             "--color=no","--curses=no","--remote_download_regex=^bazel-out/[^/]+/bin/rattle_lint_cli([.]verdict)?$",*flags]
    run,build=command(["bazel","build",*options,"//:rattle_lint_cli"],cwd,must_build=True)
    # Preserve the actual trusted native build and verdict. No final CLI
    # binary cache or downloaded executable is used by this pilot.
    sys.stdout.write(run.stdout.decode("utf-8",errors="strict"))
    sys.stderr.write(run.stderr.decode("utf-8",errors="strict"))
    require(run.returncode==0,"actual trusted native CLI build failed")
    require(used or build["reported_disk_cache_hits"]==0,"unexpected actual disk hit on cold lint path")
    graph,digest=graph_query(cwd,options,"deps(//:rattle_lint_cli)")
    report={"schema":1,"policy":policy,"cache_used":used,
            "cache_effective":used and build["reported_disk_cache_hits"]>0,"build":build,
            "raw_graph_sha256":digest,"native_publication":native_publication(graph,cwd,"rattle_lint_cli")}
    with out.open("xb") as file:
        file.write(json_bytes(report))


def run_smoke(policy,out):
    rattle=exact_setup()
    direct=policy["kind"]=="direct-smoke"
    require(direct or policy["kind"]=="external-smoke")
    flags,used=cache_flags(policy)
    if direct:
        require(not used,"direct root action namespace cannot use external proof cache")
        cwd=rattle
        prefix="//"
        options=["--color=no","--curses=no",*flags]
    else:
        # Exact same root module and external rattle+ override layout as
        # the master std-only seed; no candidate source dependency.
        cwd=Path(os.environ["RUNNER_TEMP"])/"fang-external-rattle-smoke"
        cwd.mkdir(mode=0o700)
        for name in ("MODULE.bazel",".bazelversion"):
            (cwd/name).write_bytes(checked_source(name))
        require(blob(regular(cwd/"MODULE.bazel"))==ROOT_MODULE)
        prefix="@rattle//"
        options=["--override_module=rattle="+str(rattle),"--sandbox_default_allow_network=false",
                 "--color=no","--curses=no",*flags]
    cat,cat_summary=command(["bazel","run",*options,prefix+"tests/programs/cat"],cwd,input_bytes=b"hello\n",must_build=True)
    require(cat.returncode==0 and cat.stdout.splitlines()==[b"hello"],"actual upstream exact echo mismatch")
    sockets,sockets_summary=command(["bazel","test",*options,"--nocache_test_results","--test_output=all",
                                    prefix+"tests/library/net:sockets_test"],cwd,must_build=True)
    socket_log=(sockets.stdout+b"\n"+sockets.stderr).decode("utf-8",errors="strict")
    require(sockets.returncode==0
            and len(re.findall(r"^Executed 1 out of 1 test: 1 test passes\.$",socket_log,re.MULTILINE))==1
            and len(re.findall(r"^(?:@{1,2}rattle\+?)?//tests/library/net:sockets_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$",socket_log,re.MULTILINE))==1,
            "actual upstream native TCP loopback execution failed")
    actual_hits=cat_summary["reported_disk_cache_hits"]+sockets_summary["reported_disk_cache_hits"]
    require(used or actual_hits==0,"unexpected actual disk hit on cold smoke path")
    value={"schema":1,"policy":policy,"cache_used":used,"cache_effective":used and actual_hits>0,
           "layout":"direct-upstream" if direct else "external-standard-seed",
           "echo":cat_summary,"tcp_loopback":sockets_summary,"actual_echo_exact":True,
           "actual_native_loopback_exit":sockets.returncode}
    if not direct:
        graph,digest=graph_query(cwd,options,"deps(@rattle//library/std + @rattle//bazel:checked_linux_logic)")
        smoke_graph,smoke_digest=graph_query(cwd,options,
            "deps(@rattle//tests/programs/cat + @rattle//tests/library/net:sockets_test)")
        seed_signature=standard_signature(graph)
        smoke_signature=standard_signature(smoke_graph)
        require(seed_signature==smoke_signature,"actual smoke standard closure differs from reviewed seed layout")
        value["raw_standard_graph_sha256"]=digest
        value["raw_smoke_graph_sha256"]=smoke_digest
        value["standard_action_signature"]=seed_signature
        value["actual_smoke_standard_action_signature"]=smoke_signature
    with out.open("xb") as file:
        file.write(json_bytes(value))
    print("Actual upstream echo and uncached TCP loopback passed; "+value["layout"],flush=True)


def main():
    global API_TOKEN
    # Match the existing trusted lint review boundary: the read-only
    # metadata token must never reach Git, Bazel or any native child.
    API_TOKEN=os.environ.pop("GH_TOKEN",None)
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("fixtures")
    select=sub.add_parser("select")
    select.add_argument("--kind",required=True,choices=["lint","direct-smoke","external-smoke"])
    select.add_argument("--mode",required=True,choices=["cold","warm"])
    select.add_argument("--out",type=Path,required=True)
    for action in ("lint-build","smoke"):
        run=sub.add_parser(action)
        run.add_argument("--policy",type=Path,required=True)
        run.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    if args.action=="fixtures":
        counts=(cache_policy_controls(),master_cache_page_controls(),standard_signature_controls(),telemetry_controls())
        require(counts==(8,8,12,10))
        print("Finite trusted-cache policy/metadata/graph/telemetry controls passed: 8/8/12/10")
    elif args.action=="select":
        choose(args.kind,args.mode,args.out)
    else:
        policy=exact_json(regular(args.policy))
        require(policy["identity"]==trusted_identity())
        if args.action=="lint-build":
            run_lint(policy,args.out)
        else:
            run_smoke(policy,args.out)


if __name__=="__main__":
    try:
        main()
    except (AssertionError,ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as error:
        print("Trusted proof-cache pilot refused evidence ("+type(error).__name__+")",file=sys.stderr)
        raise SystemExit(1) from None
