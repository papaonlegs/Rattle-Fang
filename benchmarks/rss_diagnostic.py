#!/usr/bin/env python3
"""Private #536 source-only, one-cell ordinary RSS mechanism diagnostic.

No automatic workflow, arbitrary matrix, profiler injection or release gate.
Only run after independently reviewed exact original-image admission.
Optional strict provenance is distinct. Memory collection occurs outside
actual timed client subprocess.
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import resource
import stat
import statistics
import subprocess
import sys
import tempfile
import time

HERE=Path(__file__).resolve().parent
PROJECT=HERE.parent
sys.dont_write_bytecode=True
BASE="0ac4f9b311b0a93e0e9fdaa22212db64a89a003b"
HEAD="14c820e3206cb9e540116cc9311a23e92b488ef9"
TREES={"base":"06f33ac83f03f0060dad890393bc4a575cabf4d3","head":"e7251b02428ac109613835bf053edd75a74cb4a1"}
ORIGIN={"run":"51821707142","attempt":"1","id":"17863272636",
        "sha256":"2110c85d4f35507424565ff5b5cd360314a96a3d36a29bd9b740072ec4e38d88"}
# Independently replayed exact original image identities (run51821707142).
ORIGINAL_BINARIES={
  "base": {
    "bytes": 600704,
    "sha256": "ee6b90beebc85e2eca2e8422c38cebcdcea9a436317291e3e56eaceeb659dff5"
  },
  "head": {
    "bytes": 645424,
    "sha256": "d6b3781507f2af2e5b10be7c3377606e7a8a6e9d4091b66734d052eadfb7889a"
  },
  "client": {
    "bytes": 5948269,
    "sha256": "235710413c24f734c45eb874392d6f4b465d4e8412e5d59abeb0b348e76fc729"
  }
}
ORIGINAL_HOST={
  "cpu_model": "AMD EPYC 9V45 96-Core Processor",
  "affinity": [
    0,
    1,
    2,
    3
  ],
  "logical_cpus": 4,
  "physical_cores": 2,
  "scope": "shared",
  "kernel_release": "7.0.0-1020-azure",
  "image_version": "20261129.29.1",
  "open_file_soft_limit": 65536
}
# #528 is still an unmerged draft at this source snapshot. It can build both
# revisions with profile keep-alive and measure=false. Independently review
# the exact final trusted adapter, then repin its commit/tree and set True.
STRICT_REVIEWED=False
STRICT_REVISION="3ab18c593ac6c40169994b66d842138d3e077cfb"
STRICT_TREE=None
ORIGINAL_INPUTS={
  ".github/workflows/controlled-benchmark.yml": {
    "sha256": "d76ee61670e960f6afab9aff3ecc30b834f9fdefaa9f48d025dd5e5907c8562a",
    "bytes": 6613
  },
  "benchmarks/BUILD.bazel": {
    "sha256": "c67559edb7d2032e842901574bec7a0df140e776003685865baa8b0562c640b6",
    "bytes": 500
  },
  "benchmarks/MODULE.bazel": {
    "sha256": "f6b2f2d50f3923a95adde32ac73b51c59d40c6bfaeedd44d07a5a3f5eef13f75",
    "bytes": 153
  },
  "benchmarks/fang_server.rt": {
    "sha256": "b3a96773dd0af065751a2273eab461f79e4142a00e54fef1b13c2da11fc12d57",
    "bytes": 4982
  },
  "benchmarks/client/main.go": {
    "sha256": "411972aafb26aa6186a3345b1f57886d1555eb4b1b1c35388ace31a5176b96b6",
    "bytes": 12779
  },
  "benchmarks/client/main_test.go": {
    "sha256": "4e048ab5d51727d8f12de8e63e7daf199f678569448bc5323376ad66f1b49576",
    "bytes": 9348
  },
  "benchmarks/gin/go.mod": {
    "sha256": "3e873982d4e351bf164cd2fd8ddab4753b85dc47c0724921356e2a1fd3350c69",
    "bytes": 1822
  },
  ".bazelversion": {
    "sha256": "ea5c03ac72d50565d704d4bb619237f8cdbd0f1f72f91c49762e66521e9a6126",
    "bytes": 6
  },
  "benchmarks/.bazelversion": {
    "sha256": "ea5c03ac72d50565d704d4bb619237f8cdbd0f1f72f91c49762e66521e9a6126",
    "bytes": 6
  }
}
RUN_SHA="b954630153cf6864f0cf1dabb0cab62582775f9905a00dc554db2e3f93255c46"
CONTROLLED_SHA="af44f09ffce49a7abf891fd73f2897261f23d238c4667e18ef617135be1567bb"
PROF_SHA="4f4f84686e81a4fa6f47cc3835a8424b5d5faec5be1da5725f365f0ede3af5a0"
MAX_FILE=128*1024*1024
MAX_JSON=16*1024*1024
REPS=8
WORKLOAD="json"
CLIENTS=256
ARMS=("base-1","head-1","base-2","head-2")
SQUARE=((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
PHASES=("ready","warm","after")
SAFE_ENV={"PATH":"/usr/bin:/bin","LANG":"C","LC_ALL":"C","TZ":"UTC","GOMAXPROCS":"4"}
HEX64=re.compile(r"[0-9a-f]{64}\Z")
COMMIT=re.compile(r"[0-9a-f]{40}\Z")
ID=re.compile(r"[1-9][0-9]*\Z")

def require(ok,reason):
    if not ok:raise ValueError(reason)

def canonical(value):
    return (json.dumps(value,sort_keys=True,indent=2,allow_nan=False)+"\n").encode()

def regular(path,maximum=MAX_FILE):
    before=path.lstat()
    require(stat.S_ISREG(before.st_mode) and not path.is_symlink() and 0<before.st_size<=maximum,
            "wrong exact regular receipt/image")
    stamp=lambda x:(x.st_dev,x.st_ino,x.st_size,x.st_mode,x.st_mtime_ns,x.st_ctime_ns)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as file:
        require(stamp(os.fstat(file.fileno()))==stamp(before),"file identity changed")
        data=file.read(maximum+1)
        require(len(data)==before.st_size and stamp(os.fstat(file.fileno()))==stamp(before) and
                stamp(path.lstat())==stamp(before),"file identity changed during read")
    return data

def sha(data):
    return hashlib.sha256(data).hexdigest()

def identity(data):
    return {"bytes":len(data),"sha256":sha(data)}

def exact_json(data):
    def pairs(rows):
        result={}
        for key,value in rows:
            require(key not in result,"duplicate JSON key");result[key]=value
        return result
    def nonfinite(_):raise ValueError("nonfinite JSON value")
    return json.loads(data,object_pairs_hook=pairs,parse_constant=nonfinite)

def keys(value,expected):
    require(type(value) is dict and set(value)==set(expected),"wrong exact receipt schema")

def write(path,data):
    with path.open("xb") as file:file.write(data)

def save(path,value):
    temp=path.with_suffix(".tmp")
    temp.write_bytes(canonical(value));temp.replace(path)

def fresh(path):
    require(not path.exists() and not path.is_symlink(),"output already exists")
    path.mkdir(parents=True)
    return path

def labeled_build_event(event):
    if type(event) is not dict:return False
    try:
        return (event.get("action")=="labeled" and event.get("label",{}).get("name")=="rss-diagnostic-build" and
            event.get("repository",{}).get("full_name")=="hvckfy/Rattle-Fang" and
            event.get("pull_request",{}).get("state")=="open" and
            event["pull_request"].get("head",{}).get("repo",{}).get("full_name")=="hvckfy/Rattle-Fang" and
            event["pull_request"].get("base",{}).get("repo",{}).get("full_name")=="hvckfy/Rattle-Fang" and
            event["pull_request"]["base"].get("ref")=="master")
    except (AttributeError,KeyError,TypeError):return False

def hosted(build_only=False):
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_OS")=="Linux" and
            os.environ.get("RUNNER_ARCH")=="X64" and os.environ.get("GITHUB_REPOSITORY")=="hvckfy/Rattle-Fang",
            "same-repo hosted Linux x64 only")
    event=os.environ.get("GITHUB_EVENT_NAME")
    if event=="pull_request" and build_only:
        raw=regular(Path(os.environ["GITHUB_EVENT_PATH"]),1024*1024)
        require(labeled_build_event(exact_json(raw)),"same-repo exact build-only label required")
    else:
        require(event=="workflow_dispatch","manual dispatch required for this stage")
    run,attempt=os.environ.get("GITHUB_RUN_ID",""),os.environ.get("GITHUB_RUN_ATTEMPT","")
    require(ID.fullmatch(run) is not None and ID.fullmatch(attempt) is not None,"missing hosted run identity")
    return run,attempt

def verify_origin(value):
    keys(value,("origin","binaries","strict_proof"))
    require(value["origin"]==ORIGIN and value["binaries"]==ORIGINAL_BINARIES,"different original measured images")
    keys(value["strict_proof"],("run","attempt","id","sha256"))
    require(all(type(value["strict_proof"][k]) is str and ID.fullmatch(value["strict_proof"][k])
                for k in ("run","attempt","id")) and
            HEX64.fullmatch(value["strict_proof"]["sha256"]) is not None,"wrong reviewed proof artifact identity")
    require(all(type(v["bytes"]) is int and 0<v["bytes"]<=MAX_FILE and HEX64.fullmatch(v["sha256"])
                for v in ORIGINAL_BINARIES.values()),"original binary identity unresolved")
    return value

def git(root,*args):
    return subprocess.check_output(["git","-C",str(root),*args],env=SAFE_ENV,timeout=60).strip()

def import_module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

def admit(args):
    build_run,build_attempt=hosted()
    require(STRICT_REVIEWED is True and type(STRICT_TREE) is str and COMMIT.fullmatch(STRICT_TREE),
            "final independent #528 build adapter review/repin pending")
    # Only this trusted, independently reviewed read-only artifact stage is
    # given a token. Never expose it to git, candidate, client or server.
    token=os.environ.pop("STRICT_ARTIFACT_TOKEN",None)
    require(type(token) is str and 0<len(token)<4096,"missing read-only proof artifact token")
    os.environ.clear();os.environ.update(SAFE_ENV)
    raw=regular(args.approval,65536)
    require(HEX64.fullmatch(args.approval_sha256) is not None and sha(raw)==args.approval_sha256,
            "independently reviewed exact approval missing")
    approved=verify_origin(exact_json(raw))
    root=args.strict_root.resolve(strict=True)
    require(git(root,"rev-parse","HEAD").decode()==STRICT_REVISION and
            git(root,"rev-parse","HEAD^{tree}").decode()==STRICT_TREE and
            not git(root,"status","--porcelain","--untracked-files=all"),
            "wrong independently reviewed clean strict adapter checkout")
    # Direct reuse of the full existing strict graph/source/mutation/actual
    # ELF replay. No weaker diagnostic proof recipe or matrix re-run.
    sys.path.insert(0,str(root/"benchmarks"))
    strict=import_module("rss_strict_admission",root/"benchmarks/strict_admission.py")
    out=fresh(args.output)
    try:
        with tempfile.TemporaryDirectory() as work:
            scratch=Path(work)
            pair=strict.validate_proof(strict.GitHub(token),approved["strict_proof"],scratch)
            del token
            require(pair["harness"]==STRICT_REVISION and pair["harness_tree"]==STRICT_TREE and
                    pair["base"]==BASE and pair["head"]==HEAD and pair["base_tree"]==TREES["base"] and
                    pair["head_tree"]==TREES["head"] and pair["profile"]=="keep-alive" and
                    pair["identical_builds"] is False and pair["binaries"]==ORIGINAL_BINARIES,
                    "strict images not byte-identical to original comparison")
            proof=scratch/"proof"
            for side in ("base","head"):
                data=regular(proof/side/"fang_server.elf")
                require(identity(data)==ORIGINAL_BINARIES[side],"different strict installed server")
                for arm in (side+"-1",side+"-2"):
                    write(out/arm,data);(out/arm).chmod(0o755)
            data=regular(proof/"client.elf")
            require(identity(data)==ORIGINAL_BINARIES["client"],"different strict installed client")
            write(out/"client",data);(out/"client").chmod(0o755)
            receipt={"schema":1,"origin":ORIGIN,"base":BASE,"head":HEAD,"trees":TREES,
                     "binaries":ORIGINAL_BINARIES,"provenance":{"kind":"strict-no-fallback-byte-identical",
                     "strict_proof":approved["strict_proof"],"strict_harness":STRICT_REVISION,"strict_tree":STRICT_TREE,
                     "strict_pair_sha256":sha(regular(proof/"pair.json",MAX_JSON)),
                     "approval_sha256":args.approval_sha256},
                     "admission_run":build_run,"admission_attempt":build_attempt}
            write(out/"receipt.json",canonical(receipt))
    except (OSError,ValueError,TypeError,KeyError,IndexError,subprocess.SubprocessError) as error:
        # Fixed category, no original artifact ZIP/graph/raw paths or token.
        save(out/"admission-refusal.json",{"status":"refused","kind":type(error).__name__})
        raise ValueError("exact RSS diagnostic admission refused") from None

def original_source(root,side):
    revision=BASE if side=="base" else HEAD
    require(git(root,"rev-parse","HEAD").decode()==revision and
            git(root,"rev-parse","HEAD^{tree}").decode()==TREES[side] and
            not git(root,"status","--porcelain","--untracked-files=all"),
            "wrong exact clean original revision checkout")
    for path,expected in ORIGINAL_INPUTS.items():
        require(identity(regular(root/path))==expected,"original build input changed")

def admit_original(args):
    build_run,build_attempt=hosted(build_only=True)
    # Existing historical target used proved O3 with fallback default. This
    # accepts exact byte identity, never asserts strict no-fallback provenance.
    require("STRICT_ARTIFACT_TOKEN" not in os.environ,"unexpected token in original build admission")
    for side in ("base","head"):
        original_source(getattr(args,side+"_root").resolve(strict=True),side)
    sources={side:getattr(args,side+"_image") for side in ("base","head","client")}
    images={side:regular(path) for side,path in sources.items()}
    require(all(identity(data)==ORIGINAL_BINARIES[side] for side,data in images.items()),
            "rebuild differs from exact original measured binary")
    out=fresh(args.output)
    for side,data in images.items():
        names=(side+"-1",side+"-2") if side!="client" else ("client",)
        for name in names:
            write(out/name,data);(out/name).chmod(0o755)
    receipt={"schema":1,"origin":ORIGIN,"base":BASE,"head":HEAD,"trees":TREES,
             "binaries":ORIGINAL_BINARIES,"provenance":{"kind":"original-byte-equivalent",
                "original_recipe":ORIGINAL_INPUTS[".github/workflows/controlled-benchmark.yml"],
                "strict_no_fallback":False},
             "admission_run":build_run,"admission_attempt":build_attempt}
    write(out/"receipt.json",canonical(receipt))

def verified_images(root,digest):
    require(HEX64.fullmatch(digest) is not None and
            {p.name for p in root.iterdir()}==set(ARMS)|{"client","receipt.json"},
            "wrong admitted image inventory")
    raw=regular(root/"receipt.json",65536)
    require(sha(raw)==digest,"independently reviewed receipt SHA required")
    r=exact_json(raw)
    keys(r,("schema","origin","base","head","trees","binaries","provenance","admission_run","admission_attempt"))
    require(type(r["schema"]) is int and r["schema"]==1 and r["origin"]==ORIGIN and
            r["base"]==BASE and r["head"]==HEAD and r["trees"]==TREES and
            r["binaries"]==ORIGINAL_BINARIES and all(ID.fullmatch(r[k]) for k in
            ("admission_run","admission_attempt")),"wrong exact admitted original identity")
    proof=r["provenance"]
    if proof.get("kind")=="original-byte-equivalent":
        require(proof=={"kind":"original-byte-equivalent",
                        "original_recipe":ORIGINAL_INPUTS[".github/workflows/controlled-benchmark.yml"],
                        "strict_no_fallback":False},"false original proof scope")
    else:
        keys(proof,("kind","strict_proof","strict_harness","strict_tree","strict_pair_sha256","approval_sha256"))
        require(STRICT_REVIEWED is True and proof["kind"]=="strict-no-fallback-byte-identical" and
                proof["strict_harness"]==STRICT_REVISION and proof["strict_tree"]==STRICT_TREE and
                all(HEX64.fullmatch(proof[k]) for k in ("strict_pair_sha256","approval_sha256")),
                "wrong exact independent strict proof scope")
        verify_origin({"origin":r["origin"],"binaries":r["binaries"],"strict_proof":proof["strict_proof"]})
    paths={name:root/name for name in (*ARMS,"client")}
    for name,p in paths.items():
        data=regular(p);require(identity(data)==ORIGINAL_BINARIES[name.split("-")[0]],
                                "different exact admitted image")
        require(data[:6]==b"\x7fELF\x02\x01" and data[18:20]==b"\x3e\x00" and p.stat().st_mode&stat.S_IXUSR,
                "wrong x86-64 executable")
    require(len({(p.stat().st_dev,p.stat().st_ino) for p in paths.values()})==len(paths),
            "physical A/A copies not independent")
    return paths,r

def helpers():
    for path,expected in ((HERE/"run.py",RUN_SHA),(HERE/"controlled.py",CONTROLLED_SHA),
                          (PROJECT/"tools/fang-prof/fang_prof.py",PROF_SHA)):
        require(sha(regular(path))==expected,"original trusted benchmark/profiler helper changed")
    # controlled.py imports its adjacent "run" once and keeps that module
    # object. Bind only while loading the exact pinned helper, then restore
    # the caller's module/path state even if an import or check raises.
    # Otherwise unittest discovery retains functions from its old run
    # module while patch("run...") silently targets our replacement.
    missing=object();previous_run=sys.modules.get("run",missing);previous_path=sys.path[:]
    try:
        sys.path.insert(0,str(HERE))
        run=import_module("run",HERE/"run.py");sys.modules["run"]=run
        ctl=import_module("rss_controlled",HERE/"controlled.py")
        prof=import_module("rss_fang_prof",PROJECT/"tools/fang-prof/fang_prof.py")
        require(ctl.run is run and ctl.ARMS==ARMS and ctl.SQUARE==SQUARE and ctl.REQUESTS==65536 and
                (WORKLOAD,CLIENTS) in ctl.CELLS,"different original ordinary cell/helper binding")
        return run,ctl,prof
    finally:
        sys.path[:]=previous_path
        if previous_run is missing:sys.modules.pop("run",None)
        else:sys.modules["run"]=previous_run

def field(mapping,name):
    x=mapping.get(name)
    if type(x) is not dict or x.get("status")!="measured":return None
    v=x.get("value")
    return v if type(v) is int and v>=0 else None

def numeric_group(value,names):
    if type(value) is not dict or value.get("status")!="measured":
        return {name:None for name in names}
    return {name:field(value["value"],name) for name in names}

STATUS=("VmRSS","VmHWM","RssAnon","RssFile","RssShmem")
ROLLUP=("Rss","Pss","Pss_Anon","Pss_File","Pss_Shmem","Anonymous","Shared_Clean",
        "Shared_Dirty","Private_Clean","Private_Dirty","Swap")
METRICS=("Size","Rss","Pss","Anonymous","Private_Dirty")
MAP_HEADER=re.compile(r"^([0-9a-f]+)-([0-9a-f]+)\s+([r-][w-][x-][ps])\s+"
                      r"([0-9a-f]+)\s+([0-9a-f]+):([0-9a-f]+)\s+([0-9]+)(?:\s+(.*))?$")

def smaps_groups(text,device,inode):
    # Raw maps remain only in supervisor memory. Return aggregate totals and
    # internal structural fingerprints used only for stability comparison.
    groups={};layout=[];current=None
    def finish(row):
        if row is None:return
        require(set(row["metrics"])==set(METRICS),"missing selected smaps fields")
        v=row["metrics"];require(v["Size"]==row["end"]-row["begin"] and
                                all(v[k]<=v["Size"] for k in METRICS[1:]) and
                                all(v[k]<=v["Rss"] for k in ("Pss","Anonymous","Private_Dirty")),
                                "invalid selected smaps residency")
        kind=row["kind"];g=groups.setdefault(kind,{"count":0,**{k:0 for k in METRICS}})
        g["count"]+=1
        for k in METRICS:g[k]+=v[k]
    for line in text.splitlines():
        hit=MAP_HEADER.fullmatch(line)
        if hit:
            finish(current)
            a,b,perms,off,major,minor,ino,name=hit.groups();begin,end=int(a,16),int(b,16)
            dev=(int(major,16),int(minor,16));no=int(ino)
            require(0<end-begin and (not layout or begin>=layout[-1][1]) and len(layout)<16384,
                    "invalid overlapping/oversized smaps inventory")
            layout.append((begin,end,perms,off,dev,no,name or ""))
            if dev==device and no==inode:
                kind="exe-rx" if perms[2]=="x" else "exe-rw" if perms[1]=="w" else "exe-other"
            elif name=="[heap]":kind="heap"
            elif name=="[stack]":kind="main-stack"
            elif no==0 and perms[-1]=="p" and (not name or name.startswith("[anon:")):kind="anonymous-private"
            elif no==0 and perms[-1]=="s":kind="anonymous-shared"
            elif name and name.startswith("["):kind="special"
            else:kind="other-file-device"
            current={"begin":begin,"end":end,"kind":kind,"metrics":{}}
            continue
        key,sep,tail=line.partition(":")
        if sep and key in METRICS:
            parts=tail.split()
            require(current is not None and key not in current["metrics"] and len(parts)==2 and
                    re.fullmatch(r"(?:0|[1-9][0-9]*)",parts[0]) is not None and parts[1]=="kB" and
                    int(parts[0])<2**53,"invalid duplicate or malformed selected smaps field")
            current["metrics"][key]=int(parts[0])*1024
        elif re.match(r"^[0-9a-f]+-[0-9a-f]+\s",line):
            raise ValueError("malformed smaps map header")
    finish(current)
    require(layout and groups,"missing selected procfs map inventory")
    return groups,layout

def detail_snapshot(pid,proc,run,prof,cohort):
    root=proc/str(pid)
    try:
        exe=(root/"exe").stat()
        dev=(os.major(exe.st_dev),os.minor(exe.st_dev))
        text=prof.bounded_text(root/"smaps")
        groups,layout=smaps_groups(text,dev,exe.st_ino)
        stack=run.stack_mapping_residency(pid,text,proc)
        after_text=prof.bounded_text(root/"smaps")
        _,after_layout=smaps_groups(after_text,dev,exe.st_ino)
        threads_after=prof.thread_snapshot(root)
        require(layout==after_layout and threads_after[1]==0 and set(threads_after[0])==cohort,
                "changed mapping/thread snapshot identity")
        raw=stack.get("value") if stack.get("status")=="measured" else stack
        coverage=raw.get("coverage",{})
        names=("threads","sampled","matched","running","inaccessible","malformed","outside_candidate","capped")
        safe={k:coverage.get(k) if type(coverage.get(k)) is int and coverage[k]>=0 else None for k in names}
        full=(safe["threads"]==safe["sampled"]==safe["matched"]==len(cohort) and
              all(safe[k]==0 for k in names[3:]))
        values={k:raw.get(k) if type(raw.get(k)) is int and raw[k]>=0 else None for k in
                ("unique_mappings","size_bytes","rss_bytes","pss_bytes","private_dirty_bytes")}
        full=full and all(v is not None for v in values.values()) and 0<values["unique_mappings"]<=len(cohort)
        return {"status":"measured","resident_groups_bytes":groups,
                "stack_containing_mappings":{"status":"full-observed-cohort" if full else "partial/unavailable",
                "coverage":safe,"values":values if full else None}}
    except (OSError,ValueError,TypeError,KeyError,IndexError):
        return {"status":"unavailable","reason":"map-or-thread-observation-unavailable"}

def mask(text):
    match=re.findall(r"(?m)^Cpus_allowed_list:\s*([0-9,-]+)$",text)
    require(len(match)==1,"missing observed thread affinity")
    out=set()
    for part in match[0].split(","):
        a,*b=part.split("-")
        lo=int(a);hi=int(b[0]) if b else lo
        require(len(b)<=1 and 0<=lo<=hi<=65535 and not out&set(range(lo,hi+1)),
                "wrong observed thread affinity")
        out.update(range(lo,hi+1))
    return sorted(out)

def cgroup_membership(text):
    """Only internal canonical membership identity; never retained raw."""
    rows=[];hierarchies=set();controllers_seen=set()
    for line in text.splitlines():
        bits=line.split(":",2)
        require(len(bits)==3,"malformed cgroup membership")
        number,controllers,path=bits
        require(re.fullmatch(r"(?:0|[1-9][0-9]*)",number) is not None and number not in hierarchies and
                0<len(path)<=4096 and path.startswith("/") and not path.startswith("//") and
                (path=="/" or (not path.endswith("/") and all(x not in ("",".","..") for x in path[1:].split("/")))) and
                "\x00" not in path,"wrong cgroup membership identity")
        hierarchies.add(number)
        names=controllers.split(",") if controllers else []
        require(((number=="0")==(not names)) and len(names)==len(set(names)) and
                all(re.fullmatch(r"(?:name=)?[A-Za-z0-9._-]+",name) is not None for name in names) and
                not controllers_seen.intersection(names),"wrong cgroup controller identity")
        controllers_seen.update(names);rows.append((int(number),tuple(sorted(names)),path))
    require(0<len(rows)<=128,"missing/oversized cgroup membership")
    return tuple(sorted(rows))

def cgroup_identity(pid,prof,proc=Path("/proc")):
    try:
        root=proc/str(pid)
        namespace=os.readlink(root/"ns/cgroup")
        require(re.fullmatch(r"cgroup:\[[1-9][0-9]*\]",namespace) is not None,"wrong cgroup namespace identity")
        membership=cgroup_membership(prof.bounded_text(root/"cgroup",65536))
        require(os.readlink(root/"ns/cgroup")==namespace and
                cgroup_membership(prof.bounded_text(root/"cgroup",65536))==membership,
                "changed cgroup namespace/membership during observation")
        return namespace,membership
    except (OSError,ValueError,TypeError):
        return None

def cgroup_envelope(initial,supervisor_before,server_before,supervisor_after,server_after,supervisor_end):
    def equal(a,b):return a==b if a is not None and b is not None else None
    values={"preflight_supervisor_known":initial is not None,"supervisor_before_known":supervisor_before is not None,
            "server_before_known":server_before is not None,"supervisor_after_known":supervisor_after is not None,
            "server_after_known":server_after is not None,"supervisor_end_known":supervisor_end is not None,
            "preflight_matches_before":equal(initial,supervisor_before),
            "same_before":equal(supervisor_before,server_before),"same_after":equal(supervisor_after,server_after),
            "supervisor_stable":equal(supervisor_before,supervisor_after),"server_stable":equal(server_before,server_after),
            "supervisor_end_stable":equal(initial,supervisor_end)}
    comparisons=[values[k] for k in ("preflight_matches_before","same_before","same_after","supervisor_stable",
                                      "server_stable","supervisor_end_stable")]
    values["status"]="known-mismatch" if False in comparisons else "unavailable" if None in comparisons else "known-equal-stable"
    return values

def inode_identity(path):
    value=path.stat()
    require(stat.S_ISREG(value.st_mode),"wrong copied executable file kind")
    return (value.st_dev,value.st_ino)

def fresh_copy_receipt(paths,images,immutable,previous=None):
    require(set(paths)==set(images)==set(ARMS)|{"client"} and all(
            images[name]==ORIGINAL_BINARIES[name.split("-")[0]] for name in paths),"different copied executable identities")
    current={name:inode_identity(path) for name,path in paths.items()}
    roots={inode_identity(path) for path in immutable.values()}
    require(len(set(current.values()))==len(current) and
            not roots.intersection(current[a] for a in ARMS),"shared physically copied executable")
    if previous is not None:
        require(all(current[a]!=previous[a] for a in ARMS) and current["client"]==previous["client"],
                "same prior-arm inode or changed common client")
    return current,{"status":"fresh-exact-copies","exact_original_sha_sizes":images,"physically_distinct_arms":4,
                    "same_arm_previous_inode_reused":0 if previous is not None else None,
                    "common_client_unchanged":current["client"]==previous["client"] if previous is not None else None}

def actual_exe(pid,path,proc=Path("/proc")):
    expected=path.stat();observed=(proc/str(pid)/"exe").stat()
    stamp=lambda v:(v.st_dev,v.st_ino,v.st_mode,v.st_size,v.st_mtime_ns,v.st_ctime_ns)
    require(stamp(expected)==stamp(observed),"measured process executable differs from admitted physical copy")
    return True

def start_identity(pid,prof,workers,proc=Path("/proc")):
    root=proc/str(pid);deadline=time.monotonic()+10
    last=None
    while time.monotonic()<deadline:
        state=prof.stat_fields(prof.bounded_text(root/"stat",65536))
        # Main plus stdin control and exactly W fixed worker threads.
        if state["threads"]==workers+2:
            threads,skipped=prof.thread_snapshot(root)
            if skipped==0 and len(threads)==workers+2:
                roster=(state["start_ticks"],frozenset(threads))
                if roster==last:return state["start_ticks"],set(threads)
                last=roster
        else:last=None
        time.sleep(.025)
    raise ValueError("fixed worker cohort did not stabilize")

def observed_affinity(pid,cohort,cpus,prof,proc=Path("/proc"),supervisor=None):
    own=supervisor or (lambda:sorted(os.sched_getaffinity(0)))
    require(own()==cpus,"changed supervisor CPU affinity")
    for tid,start in cohort:
        task=proc/str(pid)/"task"/tid
        before=prof.stat_fields(prof.bounded_text(task/"stat",65536))
        require(before["start_ticks"]==start and mask(prof.bounded_text(task/"status",65536))==cpus,
                "wrong observed worker CPU mask or identity")
        after=prof.stat_fields(prof.bounded_text(task/"stat",65536))
        require(after["start_ticks"]==start,"worker identity changed during mask observation")
    require(own()==cpus,"changed supervisor CPU affinity during mask observation")
    return True

def phase_snapshot(pid,start,cohort,cpus,run,prof,detail,proc=Path("/proc")):
    data,threads=prof.snapshot(pid,start,proc)
    require(threads is not None and threads[1]==0 and set(threads[0])==cohort and
            data["threads"]==len(cohort),"changed fixed worker cohort")
    observed_affinity(pid,set(threads[0]),cpus,prof,proc)
    status=numeric_group(data["status_memory_bytes"],STATUS)
    rollup=numeric_group(data["smaps_rollup_bytes"],ROLLUP)
    require(status["VmRSS"] is not None and status["VmRSS"]>0 and
            status["VmHWM"] is not None and status["VmHWM"]>=status["VmRSS"],"missing current/peak RSS")
    report={"status_memory_bytes":status,"smaps_rollup_bytes":rollup,"observed_threads":len(cohort),
            "observed_affinity":cpus,"supervisor_and_both_cohort_masks_verified":True,
            "process_ticks":[data["user_ticks"],data["system_ticks"]],
            "monotonic_ns":data["monotonic_ns"]}
    if detail:report["detail"]=detail_snapshot(pid,proc,run,prof,cohort)
    end=prof.stat_fields(prof.bounded_text(proc/str(pid)/"stat",65536))
    after=prof.thread_snapshot(proc/str(pid))
    require(end["start_ticks"]==start and after[1]==0 and set(after[0])==cohort,
            "worker identity changed during observation")
    observed_affinity(pid,set(after[0]),cpus,prof,proc)
    return report,threads[0]

def activity(before,after):
    require(set(before)==set(after),"not the same observed worker cohort")
    values=[after[k][2]+after[k][3]-before[k][2]-before[k][3] for k in before]
    require(all(v>=0 for v in values),"regressed observed thread ticks")
    return {"cohort":len(values),"threads_with_positive_ticks":sum(v>0 for v in values),
            "total_ticks":sum(values),"minimum":min(values),"maximum":max(values)}


def safe_result(value):
    """Existing runner returns optional reasons that may contain proc paths."""
    if type(value) is dict:
        return {k:("unavailable-or-failed" if k=="reason" and v is not None else safe_result(v))
                for k,v in value.items()}
    if type(value) is list:return [safe_result(x) for x in value]
    require(value is None or type(value) in (str,int,float,bool),"wrong retained scalar")
    return value

def raw_phase(path,expected,connections,summary):
    raw=regular(path,MAX_JSON);row=exact_json(raw)
    keys(row,("elapsed_ns","connections","latency_ns","errors"))
    require(type(row["elapsed_ns"]) is int and row["elapsed_ns"]>0 and
            type(row["connections"]) is int and row["connections"]==connections and row["errors"]==[] and
            type(row["latency_ns"]) is list and len(row["latency_ns"])==expected and
            all(type(n) is int and 0<n<=row["elapsed_ns"] for n in row["latency_ns"]),
            "wrong exact raw ordinary client count or latency")
    require(summary["status"]=="passed" and summary["successes"]==expected and summary["errors"]==0 and
            summary["unattempted"]==0 and summary["connections"]==connections and summary["client_exit_code"]==0,
            "wrong original phase report")
    times=sorted(row["latency_ns"])
    for percent in (50,95,99):
        v=times[math.ceil(expected*percent/100)-1]/1e6
        require(math.isclose(v,summary["latency_ms"]["p"+str(percent)],rel_tol=1e-12),"raw latency mismatch")
    require(math.isclose(expected*1e9/row["elapsed_ns"],summary["requests_per_second"],rel_tol=1e-12),
            "raw rate mismatch")
    return raw

def snapshot_swap(report,before,after):
    a=report["memory"][before]["status_memory_bytes"];b=report["memory"][after]["status_memory_bytes"]
    require(b["VmHWM"]>=a["VmHWM"],"regressed lifetime peak")

def one_sample(paths,out,rep,arm,cpus,workers,detail,run,ctl,prof,calibration,clock_origin,
               initial_cgroup,copy_receipt):
    name=f"{rep:02d}-{arm}";target=out/name;target.mkdir()
    started=time.monotonic()-clock_origin
    report={"framework":arm,"workload":WORKLOAD,"clients":CLIENTS,"mode":"keep-alive","repetition":rep,
            "max_requests_per_connection":16,"logs":name,"status":"failed","reason":None,"server_exit_code":None,
            "diagnostic":ctl.options_of(False),"lead_in":False,"started_seconds":started,"memory":{},
            "workers":workers,"detail_requested":detail,"raw_sha256":{},"fresh_block_images":copy_receipt,
            "actual_executable_before":False,"actual_executable_after":False}
    super_before=server_before=super_after=server_after=super_end=None
    stage="launch"
    try:
        # Keep raw stderr/READY and any failed client body/error out of the
        # retained artifact. Only successful exact synthetic raw latency
        # arrays and their checked summaries leave this temporary directory.
        with tempfile.TemporaryDirectory() as logs_name:
            logs=Path(logs_name);stdout=logs/"server.stdout"
            opts={} if workers==64 else {"workers":workers}
            command=run.server_command(str(paths[arm]),opts)
            with stdout.open("w") as outlog,(logs/"server.stderr").open("w") as errlog:
                server=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=outlog,stderr=errlog,env=SAFE_ENV)
                try:
                    stage="ready"
                    port=run.await_port(server,stdout)
                    start,cohort=start_identity(server.pid,prof,workers)
                    report["actual_executable_before"]=actual_exe(server.pid,paths[arm])
                    super_before=cgroup_identity("self",prof);server_before=cgroup_identity(server.pid,prof)
                    stage="before-cgroup-membership"
                    require(initial_cgroup is not None and super_before==server_before==initial_cgroup,
                            "unknown or changed initial CPU cgroup membership")
                    listener=run.listener_context(server.pid,port,calibration)
                    run.verify_backlog(listener,4096)
                    report["verified_backlog"]=4096
                    for phase,(clients,requests,batch) in ctl.phases(CLIENTS).items():
                        stage=phase
                        timed=phase=="measurement"
                        measured,cpu=run.request_phase(str(paths["client"]),port,WORKLOAD,clients,requests,
                            batch,logs,phase,SAFE_ENV,server.pid if timed else None,
                            report["diagnostic"] if timed else None)
                        if timed:
                            report["server_cpu_percent"]=cpu
                            report["server_peak_rss_bytes"]=run.peak_rss(server.pid)
                        # Independent exact raw replay before retaining data.
                        raw=raw_phase(logs/(phase+".json"),clients*requests,clients*math.ceil(requests/batch),measured)
                        write(target/(phase+".json"),raw);report["raw_sha256"][phase]=sha(raw)
                        report[phase]=safe_result(measured)
                        stage=phase+"-memory"
                        key={"readiness":"ready","warmup":"warm","measurement":"after"}[phase]
                        snap,threads=phase_snapshot(server.pid,start,cohort,cpus,run,prof,detail)
                        report["memory"][key]=snap
                        if key=="ready":ready_threads=threads
                        elif key=="warm":
                            warm_threads=threads
                            report["warm_cohort_activity"]=activity(ready_threads,warm_threads)
                            snapshot_swap(report,"ready","warm")
                        else:
                            report["measured_cohort_activity"]=activity(warm_threads,threads)
                            snapshot_swap(report,"warm","after")
                            peak=report["server_peak_rss_bytes"]
                            require(peak["status"]=="measured" and type(peak["value"]) is int and
                                    0<peak["value"]<=snap["status_memory_bytes"]["VmHWM"],
                                    "wrong measured current/lifetime peak receipt")
                    stage="after-cgroup-executable"
                    report["actual_executable_after"]=actual_exe(server.pid,paths[arm])
                    super_after=cgroup_identity("self",prof);server_after=cgroup_identity(server.pid,prof)
                    require(super_after==server_after==initial_cgroup and initial_cgroup is not None,
                            "unknown or changed CPU cgroup membership")
                    require(sorted(os.sched_getaffinity(0))==cpus,"changed supervisor CPU affinity at end")
                finally:
                    try:server.stdin.close()
                    except BrokenPipeError:pass
                    try:report["server_exit_code"]=server.wait(timeout=run.SERVER_TIMEOUT)
                    except subprocess.TimeoutExpired:
                        server.kill();report["server_exit_code"]=server.wait()
                        report["server_stop_timeout"]=True
            stage="stop"
            require(report["server_exit_code"]==0 and not report.get("server_stop_timeout"),
                    "unclean diagnostic server stop")
        stage="supervisor-end-observation"
        super_end=cgroup_identity("self",prof)
        require(cgroup_envelope(initial_cgroup,super_before,server_before,super_after,server_after,super_end)["status"]==
                "known-equal-stable" and sorted(os.sched_getaffinity(0))==cpus,
                "changed/unknown ending CPU cgroup or affinity")
        report["status"]="passed";report["finished_seconds"]=time.monotonic()-clock_origin
        stage="ordinary-accounting"
        ctl.check_sample(report);ctl.analyze(report,len(cpus))
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError) as error:
        report.update(status="failed",reason=stage,failure_class=type(error).__name__)
    report["finished_seconds"]=time.monotonic()-clock_origin
    report["cgroup_membership"]=cgroup_envelope(initial_cgroup,super_before,server_before,super_after,server_after,super_end)
    save(target/"sample.json",report)
    return report

def schedule():
    for rep in range(1,REPS+1):
        for i in SQUARE[(rep-1)%len(SQUARE)]:yield rep,ARMS[i]

def paired(values):
    require(set(values)==set(ARMS),"wrong paired arm inventory")
    if any(type(n) not in (int,float) or not math.isfinite(n) for n in values.values()):return None
    b1,h1,b2,h2=(values[a] for a in ARMS)
    return {"base_AA":b2-b1,"head_AA":h2-h1,"head_base_AB":((h1+h2)-(b1+b2))/2}

def observations(row):
    values={"measured_peak_rss_bytes":row["server_peak_rss_bytes"]["value"]}
    for phase in PHASES:
        memory=row["memory"][phase]
        status=memory["status_memory_bytes"];rollup=memory["smaps_rollup_bytes"]
        for name,value in status.items():values[phase+"/status/"+name]=value
        for name,value in rollup.items():values[phase+"/rollup/"+name]=value
        # Only current RSS (not lifetime high-water) decomposes into these
        # status categories. Pss is distinct and stack groups overlap them.
        v=[status[n] for n in ("VmRSS","RssAnon","RssFile","RssShmem")]
        values[phase+"/status/current_decomposition_residual"]=(v[0]-sum(v[1:]) if None not in v else None)
        detail=memory.get("detail",{})
        if detail.get("status")=="measured":
            groups=detail["resident_groups_bytes"]
            for name in ("exe-rx","exe-rw","exe-other","heap","main-stack","anonymous-private",
                         "anonymous-shared","special","other-file-device"):
                for k in METRICS:values[phase+"/map/"+name+"/"+k]=groups.get(name,{}).get(k,0)
            for k in METRICS:values[phase+"/map-total/"+k]=sum(g[k] for g in groups.values())
            stack=detail["stack_containing_mappings"]
            if stack["status"]=="full-observed-cohort":
                for k,value in stack["values"].items():values[phase+"/stack-containing/"+k]=value
    for name in ("warm_cohort_activity","measured_cohort_activity"):
        values[name+"/threads_with_positive_ticks"]=row[name]["threads_with_positive_ticks"]
    return values

def comparable(row):
    return (row.get("status")=="passed" and row.get("actual_executable_before") is True and
            row.get("actual_executable_after") is True and row.get("cgroup_membership",{}).get("status")=="known-equal-stable" and
            row.get("fresh_block_images",{}).get("status")=="fresh-exact-copies" and
            row["fresh_block_images"].get("same_arm_previous_inode_reused")==0 and
            row["fresh_block_images"].get("common_client_unchanged") is True and
            all(row.get("memory",{}).get(phase,{}).get("supervisor_and_both_cohort_masks_verified") is True
                for phase in PHASES))

def summaries(rows):
    by={(r["repetition"],r["framework"]):r for r in rows}
    require(len(by)==len(rows),"duplicate diagnostic sample")
    blocks=[]
    for rep in range(1,REPS+1):
        if any((rep,a) not in by or not comparable(by[rep,a]) for a in ARMS):
            blocks.append({"repetition":rep,"complete":False});continue
        obs={a:observations(by[rep,a]) for a in ARMS}
        inventory=set().union(*(v.keys() for v in obs.values()))
        contrasts={}
        for name in sorted(inventory):
            values={a:obs[a].get(name) for a in ARMS}
            contrasts[name]={"values":values,"delta":paired(values)}
        blocks.append({"repetition":rep,"complete":True,"observations":contrasts})
    complete=[r for r in blocks if r["complete"]]
    result={}
    if len(complete)==REPS:
        names=set().union(*(r["observations"].keys() for r in complete))
        for name in sorted(names):
            candidates=[r["observations"].get(name,{}).get("delta") for r in complete]
            if any(v is None for v in candidates):
                result[name]={"status":"unavailable-in-one-or-more-blocks"};continue
            summary={}
            for key in ("base_AA","head_AA","head_base_AB"):
                values=[v[key] for v in candidates]
                summary[key]={"median":statistics.median(values),"min":min(values),"max":max(values)}
            result[name]={"status":"diagnostic-paired-deltas","descriptive":summary}
    return {"schema":2,"complete_blocks":len(complete),"expected_blocks":REPS,"blocks":blocks,
            "diagnostic_descriptive_deltas":result,"performance_ranking_allowed":False}

def measure(args):
    out=fresh(args.output);stage="hosted"
    try:
        run_id,attempt=hosted()
        require(os.geteuid()!=0,"unprivileged isolated supervisor required")
        image_version=os.environ.get("ImageVersion","")
        require(not image_version or re.fullmatch(r"[A-Za-z0-9._-]{1,80}",image_version),"wrong host image label")
        # Strip all inherited token/config variables even before ss helper.
        os.environ.clear();os.environ.update(SAFE_ENV)
        stage="reviewed-image-receipt"
        paths,receipt=verified_images(args.images.resolve(strict=True),args.receipt_sha256)
        stage="pinned-helpers"
        run,ctl,prof=helpers()
        stage="shared-host"
        cpus=sorted(os.sched_getaffinity(0));require(len(cpus)==4,"expected four shared logical CPUs")
        require({line.split(":",1)[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]}=={"lo"},
                "expected isolated loopback namespace")
        topology=run.placements(cpus)
        actual_model=next((l.split(":",1)[1].strip() for l in Path("/proc/cpuinfo").read_text().splitlines()
                           if l.startswith("model name")),None)
        require(type(actual_model) is str and 0<len(actual_model)<=256,"missing actual CPU model")
        stage="cgroup-membership"
        initial_cgroup=cgroup_identity("self",prof)
        require(initial_cgroup is not None,"unknown supervisor CPU cgroup membership")
        stage="backlog"
        cal=run.calibrate_send_q();require(cal["status"]=="passed" and cal["somaxconn"]>=4096,
                                           "unverified loopback backlog")
        metadata={"schema":2,"origin":ORIGIN,"image_receipt_sha256":args.receipt_sha256,"proof_scope":receipt["provenance"],
                  "base":BASE,"head":HEAD,"binaries":ORIGINAL_BINARIES,"host":{"run":run_id,"attempt":attempt,
                  "cpu_model":actual_model,"affinity":cpus,"physical_cores":topology["shared"]["cores"],
                  "placement":"shared","kernel_release":os.uname().release,"image_version":image_version or None,
                  "page_bytes":os.sysconf("SC_PAGE_SIZE"),"open_file_soft_limit":resource.getrlimit(resource.RLIMIT_NOFILE)[0],
                  "original_context":ORIGINAL_HOST,"supervisor_cgroup_identity_known":True,
                  "matches_original_cpu_model_and_topology":
                  actual_model==ORIGINAL_HOST["cpu_model"] and cpus==ORIGINAL_HOST["affinity"] and
                  topology["shared"]["cores"]==ORIGINAL_HOST["physical_cores"],
                  "matches_original_kernel":os.uname().release==ORIGINAL_HOST["kernel_release"],
                  "matches_original_runner_image":image_version==ORIGINAL_HOST["image_version"],
                  "matches_original_open_file_soft_limit":resource.getrlimit(resource.RLIMIT_NOFILE)[0]==ORIGINAL_HOST["open_file_soft_limit"],
                  "cpu_quota":"not established (original root unknown); no throughput ranking claimed"},
                  "cell":{"workload":WORKLOAD,"clients":CLIENTS,"requests":ctl.REQUESTS,"workers":args.workers,
                  "queue_capacity":1024,"batch":16,"rate":"closed-loop original","repetitions":REPS,"detail":args.detail},
                  "scope":"read-only memory mechanism diagnostic, not official A/B or fairness clearance"}
        save(out/"metadata.json",metadata)
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError) as error:
        refusal={"status":"refused","stage":stage,"kind":type(error).__name__,
                 "samples_started":0,"performance_ranking_allowed":False}
        if stage=="cgroup-membership":refusal["supervisor_cgroup_identity_known"]=False
        save(out/"preflight.json",refusal)
        raise ValueError("fixed RSS diagnostic preflight refused") from None
    save(out/"preflight.json",{"status":"eligible-to-attempt","samples_started":0,"performance_ranking_allowed":False})
    origin=time.monotonic();rows=[];copy_stage="immutable-copy-setup";rep=0
    try:
        # Exact original controlled.copy_builds: write+fsync new file
        # before replacing its previous same-arm file on every repetition.
        # Keep immutable original images and common client in a disposable
        # sibling directory, not in diagnostic output. No raw inode export.
        with tempfile.TemporaryDirectory(dir=out.parent) as scratch:
            bin_dir=Path(scratch)
            immutable={"base":bin_dir/BASE,"head":bin_dir/HEAD}
            for side,path in immutable.items():
                data=regular(paths[side+"-1"])
                require(identity(data)==ORIGINAL_BINARIES[side],"admitted server image changed")
                write(path,data);path.chmod(0o755)
            client=bin_dir/"client";data=regular(paths["client"])
            require(identity(data)==ORIGINAL_BINARIES["client"],"admitted client image changed")
            write(client,data);client.chmod(0o755)
            copies,initial_images,renew=ctl.copy_builds(bin_dir,{"base":BASE,"head":HEAD})
            previous,_=fresh_copy_receipt(copies,initial_images,immutable)
            active_rep=0;block_receipt=None
            for rep,arm in schedule():
                copy_stage="fresh-block-copies"
                if rep!=active_rep:
                    images=renew()
                    previous,block_receipt=fresh_copy_receipt(copies,images,immutable,previous)
                    save(out/f"block-{rep:02d}-copy-receipt.json",block_receipt)
                    active_rep=rep
                copy_stage="pre-sample-copy-identity"
                for name in (arm,"client"):
                    require(identity(regular(copies[name]))==ORIGINAL_BINARIES[name.split("-")[0]] and
                            inode_identity(copies[name])==previous[name],"admitted current image changed")
                row=one_sample(copies,out,rep,arm,cpus,args.workers,args.detail,run,ctl,prof,cal,origin,
                               initial_cgroup,block_receipt)
                rows.append(row);save(out/"samples.json",rows)
                if row["status"]!="passed":break
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError) as error:
        save(out/"copy-refusal.json",{"status":"refused","stage":copy_stage,"repetition":rep,
                                     "samples_started":len(rows),"kind":type(error).__name__})
    result=summaries(rows);save(out/"paired.json",result)
    require(len(rows)==REPS*len(ARMS) and result["complete_blocks"]==REPS,
            "incomplete diagnostic; retained rows are not a performance result")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    original=sub.add_parser("admit-original")
    for name in ("base-root","head-root","base-image","head-image","client-image","output"):
        original.add_argument("--"+name,type=Path,required=True)
    strict=sub.add_parser("admit-strict")
    for name in ("strict-root","approval","output"):strict.add_argument("--"+name,type=Path,required=True)
    strict.add_argument("--approval-sha256",required=True)
    diag=sub.add_parser("measure")
    diag.add_argument("--images",type=Path,required=True)
    diag.add_argument("--receipt-sha256",required=True)
    diag.add_argument("--output",type=Path,required=True)
    diag.add_argument("--workers",type=int,choices=(64,256),default=64)
    diag.add_argument("--detail",action="store_true",help="separate optional per-map/stack observation")
    args=parser.parse_args()
    {"admit-original":admit_original,"admit-strict":admit,"measure":measure}[args.command](args)

if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError):
        print("RSS_DIAGNOSTIC_REFUSED",file=sys.stderr)
        sys.exit(1)
