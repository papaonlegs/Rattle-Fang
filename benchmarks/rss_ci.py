#!/usr/bin/env python3
"""Trusted #536 build-only artifact and exact manual sample admission.

No project execution here. The workflow runs original compilation separately;
the admitted diagnostic images must be the exact original measured bytes.
"""
import argparse
from datetime import datetime
import io
import os
from pathlib import Path
import platform
import re
import resource
import stat
import subprocess
import sys
import zipfile

sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parent))
import rss_diagnostic as d

REPO="hvckfy/Rattle-Fang"
REPO_ID=1503609059
REPO_URL=f"https://api.github.com/repos/{REPO}"
WORKFLOW=".github/workflows/rss-diagnostic.yml"
RATTLE="3237c1496bb7566637d2bacf51c67d8c984d4e56"
BAZEL="9.3.1"
GO="go1.26.12"
IMAGE_NAMES=set(d.ARMS)|{"client","receipt.json"}
LOG_NAMES={"go-build.log","fang-build.log"}
FILES={f"images/{name}" for name in IMAGE_NAMES}|LOG_NAMES
MEMBERS=FILES|{"build.json"}
MAX_LOG=16*1024*1024
MAX_BUNDLE=64*1024*1024
SOURCE_FILES={"benchmarks/rss_diagnostic.py","benchmarks/test_rss_diagnostic.py",
              "benchmarks/rss_ci.py","benchmarks/rss-diagnostic.md",WORKFLOW}
JOB="Build exact original RSS images"
STEPS=("Verify exact diagnostic branch source", "Verify exact original source revisions",
       "Run finite diagnostic controls", "Build the original Go generator",
       "Build both original proof-enabled O3 images", "Bind exact original images and build evidence",
       "Retain exact original RSS build artifact")
CREDENTIAL=re.compile(rb"(?i)(github_pat_|gh[psour]_[a-z0-9]{12,}|xox[baprs]-[a-z0-9]|"
                      rb"-----BEGIN [^-]*PRIVATE KEY|Authorization:\s*Bearer\s+[a-z0-9])")

def check_log(path):
    raw=d.regular(path,MAX_LOG)
    d.require(CREDENTIAL.search(raw) is None,"unexpected sensitive build log marker")
    return raw

GO_OK=re.compile(r"ok +\tcommand-line-arguments\t(?:0|[1-9][0-9]*)\.[0-9]{3}s\Z")
BAZEL_OK=re.compile(r"INFO: Build completed successfully, [1-9][0-9]* total actions\Z")
# Bazelisk can download the pinned Bazel on the FIRST version check.
# This exact stderr shape was present in actual job160243684634 before
# the first "bazel 9.3.1"; it is neither a compiler terminal nor an error.
BAZELISK_FETCH=re.compile(r"[1-9][0-9]{3}/(?:0[1-9]|1[0-2])/(?:0[1-9]|[12][0-9]|3[01]) "
                          r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9] Downloading "
                          r"https://releases\.bazel\.build/9\.3\.1/release/bazel-9\.3\.1-linux-x86_64\.\.\.\Z")
BAZELISK_HINT=re.compile(r"(?i)(?:^\s*[0-9]{4}/[0-9]{1,2}/[0-9]{1,2} [0-9:]+ Downloading\b|"
                         r"Downloading https://releases\.bazel\.build/)")
# Refuse actual compiler/tool terminal failures, including progress-prefix
# diagnostics. The original scope is fallback-default, not a proof claim.
FATAL=re.compile(r"(?i)^(?:\[[0-9]+ / [0-9]+\] )?(?:(?:INFO|WARNING): )?"
                 r"(?:error(?:s|:|\b)|fatal(?:s|:|\b)|fail(?:ed|ure|:|\b)|panic(?:ed|:|\b)|"
                 r"build did not complete successfully\b|build failed\b|found [1-9][0-9]* errors?\b|compilation aborted\b|aborted\b|::error::)")
TERMINAL_HINT=re.compile(r"(?i)build completed|target .+up.to.date|"
                         r"^\s*bazel-bin/fang_server\b|^\s*rss_(?:go|server)_build_|^[0-9a-f]{64}[ \t]")
PATH_LINE=re.compile(r"([0-9a-f]{64})  (/[A-Za-z0-9._/-]+)\Z")

def digest_path(line,kind):
    match=PATH_LINE.fullmatch(line)
    tail={"base":d.BASE,"head":d.HEAD,"client":"client"}[kind]
    d.require(match is not None and match[1]==d.ORIGINAL_BINARIES[kind]["sha256"],
              "missing exact actual built binary SHA log witness")
    path=match[2];parts=path[1:].split("/")
    d.require(len(parts)>=3 and all(p not in ("",".","..") for p in parts) and
              parts[-2:]==["controlled-bin",tail],
              "wrong exact built binary digest path suffix")
    return "/"+"/".join(parts[:-1])

def bazelisk_fetch(line):
    if BAZELISK_FETCH.fullmatch(line) is None:return False
    try:datetime.strptime(line[:19],"%Y/%m/%d %H:%M:%S")
    except ValueError:return False
    return True

def envelope(side,rows):
    rev={"base":d.BASE,"head":d.HEAD}[side]
    suffix=f"revision={rev} tree={d.TREES[side]}"
    d.require(len(rows)>=7 and rows[0]=="RSS_SERVER_BUILD_BEGIN "+suffix and
              rows[-1]=="RSS_SERVER_BUILD_OK "+suffix,"wrong ordered original Bazel envelope")
    version_at=1
    if side=="base" and bazelisk_fetch(rows[1]):
        version_at=2
    d.require(rows[version_at]=="bazel "+BAZEL,"wrong exact original Bazel version preface")
    parent=digest_path(rows[-2],side)
    compile_rows=rows[version_at+1:-2]
    targets=[i for i,line in enumerate(compile_rows) if line=="Target //:fang_server up-to-date:"]
    success=[i for i,line in enumerate(compile_rows) if BAZEL_OK.fullmatch(line)]
    d.require(len(targets)==len(success)==1 and targets[0]+1<success[0] and
              compile_rows[targets[0]+1]=="  bazel-bin/fang_server",
              "missing ordered actual Bazel build success")
    # Bazel's pinned output may emit empty INFO rows after the final
    # success. Never accept another action/diagnostic/terminal after it.
    d.require(all(line in ("","INFO: ") for line in compile_rows[success[0]+1:]),
              "unexpected post-terminal Bazel output")
    for i,line in enumerate(compile_rows):
        d.require(FATAL.search(line.lstrip()) is None and
                  (TERMINAL_HINT.search(line) is None or i in (targets[0],targets[0]+1,success[0])) and
                  line!="bazel "+BAZEL and PATH_LINE.fullmatch(line) is None and
                  BAZELISK_HINT.search(line) is None,
                  "unexpected fatal, malformed or misplaced Bazel terminal")
    return parent

def log_lines(raw):
    d.require(raw.endswith(b"\n") and b"\r" not in raw and b"\x00" not in raw,
              "wrong exact LF build log")
    return raw.decode("utf-8",errors="strict").split("\n")[:-1]

def check_logs(root,expected_bin_dir=None):
    go=check_log(root/"go-build.log");fang=check_log(root/"fang-build.log")
    g=log_lines(go)
    d.require(len(g)==5 and g[:2]==["RSS_GO_BUILD_BEGIN","go version go1.26.12 linux/amd64"] and
              GO_OK.fullmatch(g[2]) is not None and g[-1]=="RSS_GO_BUILD_OK",
              "missing ordered actual Go test success")
    parent=digest_path(g[3],"client")
    lines=log_lines(fang)
    marker=f"RSS_SERVER_BUILD_BEGIN revision={d.HEAD} tree={d.TREES['head']}"
    d.require(lines.count(marker)==1,"missing/repeated exact candidate build envelope")
    cut=lines.index(marker)
    d.require(envelope("base",lines[:cut])==parent==envelope("head",lines[cut:]) and
              (expected_bin_dir is None or parent==expected_bin_dir),
              "different exact original build output directory")
    return {"go-build.log":d.identity(go),"fang-build.log":d.identity(fang)}

def code_identity(root):
    return {name:d.identity(d.regular(root/name)) for name in sorted(SOURCE_FILES)}

def runner():
    cpus=sorted(os.sched_getaffinity(0))
    d.require(len(cpus)==4,"expected original four-logical-CPU runner class")
    topology=set()
    for cpu in cpus:
        root=Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        topology.add((int((root/"physical_package_id").read_text()),int((root/"core_id").read_text())))
    cpu=next((x.split(":",1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
              if x.startswith("model name")),None)
    image=os.environ.get("ImageVersion","")
    d.require(type(cpu) is str and 0<len(cpu)<=256 and
              (not image or re.fullmatch(r"[A-Za-z0-9._-]{1,80}",image) is not None),"wrong actual hosted CPU/image")
    return {"cpu_model":cpu,"cpu_affinity":cpus,"physical_cores":len(topology),
            "kernel_release":platform.release(),"page_bytes":os.sysconf("SC_PAGE_SIZE"),
            "image_version":image or None,"open_file_soft_limit":resource.getrlimit(resource.RLIMIT_NOFILE)[0],
            "scope":"observed hosted build identity, not proof of later sampling host"}

def positive(value):
    return type(value) is int and value>0

def branch(value):
    return (type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,255}",value) is not None
            and ".." not in value and "//" not in value and not value.endswith(("/",".",".lock"))
            and all(part and not part.startswith(".") and not part.endswith(".lock") for part in value.split("/")))

def api_repository(value,full=False):
    return (type(value) is dict and type(value.get("id")) is int and value["id"]==REPO_ID and
            ((value.get("full_name")==REPO) if full else (value.get("url")==REPO_URL and value.get("name")=="Rattle-Fang")))

def run_identity(run,jobs,run_id,attempt,complete):
    d.require(type(run["id"]) is int and run["id"]==int(run_id) and
              type(run["run_attempt"]) is int and run["run_attempt"]==int(attempt) and
              api_repository(run["repository"],True) and api_repository(run["head_repository"],True) and
              run["event"] in ("pull_request","workflow_dispatch") and
              type(run["head_sha"]) is str and d.COMMIT.fullmatch(run["head_sha"]) and
              branch(run["head_branch"]) and run["status"]==("completed" if complete else "in_progress") and
              run["conclusion"]==("success" if complete else None),
              "wrong actual same-repository build run/attempt")
    event=run["event"];head_ref=run["head_branch"];head_sha=run["head_sha"]
    pulls=run["pull_requests"]
    d.require(type(pulls) is list,"wrong actual workflow PR event association")
    if event=="pull_request":
        d.require(len(pulls)==1,"missing/repeated exact build PR event association")
        pr=pulls[0];number=pr["number"];base=pr["base"];head=pr["head"]
        d.require(positive(number) and pr["url"]==f"{REPO_URL}/pulls/{number}" and
                  api_repository(head["repo"]) and api_repository(base["repo"]) and
                  head["ref"]==head_ref and head["sha"]==head_sha and base["ref"]=="master" and
                  type(base["sha"]) is str and d.COMMIT.fullmatch(base["sha"]) and base["sha"]!=head_sha,
                  "wrong exact build PR base/head event association")
        workflow_ref=f"refs/pull/{number}/merge";base_ref=base["ref"];base_sha=base["sha"]
    else:
        d.require(not pulls and head_ref=="master","wrong default-master manual build origin")
        number=None;base_ref=None;base_sha=None;workflow_ref="refs/heads/master"
    d.require(run["path"] in (WORKFLOW,WORKFLOW+"@"+workflow_ref),"wrong exact diagnostic workflow path")
    d.require(type(jobs["jobs"]) is list and type(jobs["total_count"]) is int and
              jobs["total_count"]==len(jobs["jobs"]),"incomplete actual build job inventory")
    selected=[job for job in jobs["jobs"] if job["name"]==JOB]
    d.require(len(selected)==1,"missing/repeated exact original build job")
    job=selected[0]
    d.require(positive(job["id"]) and type(job["run_id"]) is int and job["run_id"]==int(run_id) and
              type(job["run_attempt"]) is int and job["run_attempt"]==int(attempt) and
              job["head_sha"]==head_sha and job["head_branch"]==head_ref and
              job["status"]==("completed" if complete else "in_progress") and
              job["conclusion"]==("success" if complete else None) and
              sum(j.get("id")==job["id"] for j in jobs["jobs"])==1,
              "wrong actual build job/run/attempt/head identity")
    sequence=[]
    for step in (STEPS if complete else STEPS[:5]):
        rows=[s for s in job["steps"] if s["name"]==step]
        d.require(len(rows)==1 and rows[0]["status"]=="completed" and rows[0]["conclusion"]=="success" and
                  positive(rows[0]["number"]),"missing exact successful original build step")
        sequence.append(rows[0]["number"])
    d.require(sequence==sorted(set(sequence)),"wrong ordered original build steps")
    return {"event":event,"run_head_sha":head_sha,"repository_id":REPO_ID,"job_id":job["id"],
            "head_ref":head_ref,"base_ref":base_ref,"base_sha":base_sha,"pr_number":number,"workflow_ref":workflow_ref}

def event_checkout(root,identity,workflow_sha):
    event=os.environ.get("GITHUB_EVENT_NAME")
    d.require(event==identity["event"] and os.environ.get("GITHUB_REF")==identity["workflow_ref"] and
              os.environ.get("GITHUB_JOB")=="build" and os.environ.get("GITHUB_REPOSITORY_ID")==str(REPO_ID),
              "wrong actual build environment refs/job/repository")
    payload=d.exact_json(d.regular(Path(os.environ["GITHUB_EVENT_PATH"]),1024*1024))
    d.require(api_repository(payload["repository"],True),"wrong actual event repository")
    if event=="pull_request":
        pr=payload["pull_request"];head=pr["head"];base=pr["base"]
        d.require(d.labeled_build_event(payload) and positive(payload["number"]) and
                  payload["number"]==pr["number"]==identity["pr_number"] and
                  api_repository(head["repo"],True) and api_repository(base["repo"],True) and
                  head["ref"]==identity["head_ref"]==os.environ.get("GITHUB_HEAD_REF") and
                  base["ref"]==identity["base_ref"]==os.environ.get("GITHUB_BASE_REF") and
                  head["sha"]==identity["run_head_sha"] and base["sha"]==identity["base_sha"],
                  "wrong actual exact labeled build event refs")
        # A shallow checkout can hide parent traversal, but the raw commit
        # object still contains exact merge-parent identities in Git order.
        commit=d.git(root,"cat-file","-p",workflow_sha).split(b"\n\n",1)[0].split(b"\n")
        parents=[row[7:].decode("ascii") for row in commit if row.startswith(b"parent ")]
        d.require(parents==[identity["base_sha"],identity["run_head_sha"]],
                  "wrong actual PR merge checkout parent order")
    else:
        d.require(event=="workflow_dispatch" and workflow_sha==identity["run_head_sha"] and
                  payload["ref"]=="refs/heads/master" and payload["inputs"]["stage"]=="build",
                  "wrong actual default-master manual build event")

SEAL_PHASES={"hosted-checkout","run-job","event-checkout","toolchain","bundle-inventory","build-logs",
             "image-receipt","member-ledger","runner-source","manifest-write"}

class SealRefusal(ValueError):
    def __init__(self,phase):
        self.phase=phase if phase in SEAL_PHASES else "unknown"
        super().__init__("original-build evidence refused")

def manifest(args):
    phase="hosted-checkout"
    try:
        build_run,attempt=d.hosted(build_only=True)
        root=args.repo.resolve(strict=True)
        workflow_sha=os.environ.get("GITHUB_SHA","")
        tree=d.git(root,"rev-parse","HEAD^{tree}").decode()
        d.require(d.COMMIT.fullmatch(workflow_sha) is not None and d.COMMIT.fullmatch(tree) is not None and
                  d.git(root,"rev-parse","HEAD").decode()==workflow_sha,"wrong actual build workflow checkout")
        phase="run-job"
        identity=run_identity(d.exact_json(d.regular(args.run_meta,1024*1024)),
                              d.exact_json(d.regular(args.jobs_meta,1024*1024)),build_run,attempt,False)
        phase="event-checkout"
        event_checkout(root,identity,workflow_sha)
        event=identity["event"];branch_head=identity["run_head_sha"];branch_base=identity["base_sha"]
        phase="toolchain"
        d.require(os.environ.get("RATTLE_COMMIT")==RATTLE,"wrong actual original toolchain pin")
        bazel=subprocess.check_output(["bazel","--version"],timeout=60).strip().decode()
        go=subprocess.check_output(["go","env","GOVERSION"],timeout=60).strip().decode()
        d.require(bazel=="bazel "+BAZEL and go==GO,"wrong actual original toolchain version")
        phase="bundle-inventory"
        bundle=args.bundle
        d.require({p.name for p in bundle.iterdir()}==LOG_NAMES|{"images"},"wrong build artifact inventory")
        phase="build-logs"
        logs=check_logs(bundle,str(Path(os.environ["RUNNER_TEMP"])/"controlled-bin"))
        phase="image-receipt"
        image_dir=bundle/"images";receipt_raw=d.regular(image_dir/"receipt.json",65536)
        _,receipt=d.verified_images(image_dir,d.sha(receipt_raw))
        d.require(receipt["admission_run"]==build_run and receipt["admission_attempt"]==attempt and
                  receipt["provenance"]["kind"]=="original-byte-equivalent","wrong actual original build receipt")
        phase="member-ledger"
        records={name:d.identity(d.regular(bundle/name,MAX_LOG if name in LOG_NAMES else d.MAX_FILE)) for name in FILES}
        d.require(all(records[k]==v for k,v in logs.items()),"changed actual build logs")
        phase="runner-source"
        result={"schema":"rss-original-build-2","repository":REPO,"workflow":WORKFLOW,
                "run":build_run,"attempt":attempt,"event":event,"workflow_sha":workflow_sha,"workflow_tree":tree,
                "branch_head":branch_head,"branch_base":branch_base,"event_identity":identity,"original_origin":d.ORIGIN,
                "base":d.BASE,"head":d.HEAD,"trees":d.TREES,"binaries":d.ORIGINAL_BINARIES,
                "original_recipe":d.ORIGINAL_INPUTS[".github/workflows/controlled-benchmark.yml"],
                "proof_scope":"historical proof-enabled O3, fallback default; byte-equivalence only",
                "toolchain":{"rattle":RATTLE,"bazel":BAZEL,"go":GO},"runner":runner(),
                "diagnostic_sources":code_identity(root),"files":records,"receipt_sha256":d.sha(receipt_raw)}
        phase="manifest-write"
        d.write(bundle/"build.json",d.canonical(result))
        print("Exact original image identities and actual build log ledger retained; separate review before sampling.")
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,RuntimeError,subprocess.SubprocessError):
        # Only a fixed checker phase leaves the process. Never emit an
        # exception's raw metadata, repository paths or log payload.
        raise SealRefusal(phase) from None


def approved(args):
    value={"run":args.build_run,"attempt":args.build_attempt,"artifact_id":args.artifact_id,
           "archive_sha256":args.archive_sha256,"receipt_sha256":args.receipt_sha256}
    d.require(all(type(value[k]) is str and d.ID.fullmatch(value[k]) for k in ("run","attempt","artifact_id")) and
              all(type(value[k]) is str and d.HEX64.fullmatch(value[k]) for k in ("archive_sha256","receipt_sha256")),
              "independently reviewed exact build artifact identity required")
    return value

def metadata(args):
    d.hosted()
    wanted=approved(args)
    artifact=d.exact_json(d.regular(args.artifact_meta,1024*1024))
    run=d.exact_json(d.regular(args.run_meta,1024*1024))
    jobs=d.exact_json(d.regular(args.jobs_meta,1024*1024))
    d.require(type(artifact["id"]) is int and artifact["id"]==int(wanted["artifact_id"]) and artifact["expired"] is False and
              artifact["name"]==f"fang-rss-diagnostic-build-{wanted['run']}-{wanted['attempt']}" and
              artifact["digest"]=="sha256:"+wanted["archive_sha256"] and
              type(artifact["size_in_bytes"]) is int and 0<artifact["size_in_bytes"]<=MAX_BUNDLE and
              type(artifact["workflow_run"]["id"]) is int and artifact["workflow_run"]["id"]==int(wanted["run"]) and
              artifact["archive_download_url"]==f"https://api.github.com/repos/{REPO}/actions/artifacts/{wanted['artifact_id']}/zip",
              "wrong exact reviewed build artifact origin/digest")
    event=run_identity(run,jobs,wanted["run"],wanted["attempt"],True)
    d.require(artifact["workflow_run"]["head_sha"]==event["run_head_sha"] and
              artifact["workflow_run"]["head_branch"]==event["head_ref"] and
              type(artifact["workflow_run"]["repository_id"]) is int and
              type(artifact["workflow_run"]["head_repository_id"]) is int and
              artifact["workflow_run"]["repository_id"]==artifact["workflow_run"]["head_repository_id"]==REPO_ID,
              "wrong exact artifact repository/branch/head association")
    origin=wanted|event|{"archive_bytes":artifact["size_in_bytes"]}
    d.write(args.output,d.canonical(origin))
    print("Authenticated exact prior build workflow, job, artifact and approved archive metadata.")

def extract(raw,target):
    # Only the exact small known files; CRC is checked by zipfile.read.
    files={};seen=set();total=0
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for member in archive.infolist():
            name=member.filename;mode=member.external_attr>>16
            d.require(member.orig_filename==name and name not in seen and not stat.S_ISLNK(mode),
                      "truncated, duplicate or linked build archive member")
            seen.add(name)
            if member.is_dir():
                d.require(name=="images/" and stat.S_IFMT(mode) in (0,stat.S_IFDIR),"unexpected archive directory")
                continue
            d.require(name in MEMBERS and stat.S_IFMT(mode) in (0,stat.S_IFREG) and
                      0<member.file_size<=(MAX_LOG if name in LOG_NAMES else d.MAX_FILE),"wrong exact build archive member")
            total+=member.file_size
            d.require(total<=MAX_BUNDLE,"oversized build archive expansion")
            data=archive.read(member)
            d.require(len(data)==member.file_size,"truncated build archive member")
            files[name]=data
    d.require(set(files)==MEMBERS,"missing exact build archive inventory")
    target.mkdir();(target/"images").mkdir()
    for name,data in files.items():
        out=target/name;d.write(out,data)
        if name.startswith("images/") and out.name!="receipt.json":out.chmod(0o755)
    return files

def validate_bundle(args):
    d.hosted()
    wanted=approved(args)
    origin=d.exact_json(d.regular(args.origin,65536))
    d.keys(origin,(*wanted,"event","run_head_sha","repository_id","job_id","head_ref","base_ref","base_sha",
                   "pr_number","workflow_ref","archive_bytes"))
    d.require(all(origin[k]==v for k,v in wanted.items()) and
              type(origin["archive_bytes"]) is int and 0<origin["archive_bytes"]<=MAX_BUNDLE and
              origin["event"] in ("pull_request","workflow_dispatch") and d.COMMIT.fullmatch(origin["run_head_sha"]) and
              origin["repository_id"]==REPO_ID and positive(origin["job_id"]) and branch(origin["head_ref"]) and
              ((origin["event"]=="pull_request" and positive(origin["pr_number"]) and origin["base_ref"]=="master" and
                type(origin["base_sha"]) is str and d.COMMIT.fullmatch(origin["base_sha"]) and
                origin["workflow_ref"]==f"refs/pull/{origin['pr_number']}/merge") or
               (origin["event"]=="workflow_dispatch" and origin["head_ref"]=="master" and origin["pr_number"] is None and
                origin["base_ref"] is None and origin["base_sha"] is None and origin["workflow_ref"]=="refs/heads/master")),
              "wrong authenticated prior build origin receipt")
    archives=list(args.download.iterdir())
    d.require(len(archives)==1,"wrong raw downloaded archive inventory")
    raw=d.regular(archives[0],MAX_BUNDLE)
    d.require(len(raw)==origin["archive_bytes"] and d.sha(raw)==wanted["archive_sha256"],
              "different downloaded exact original ZIP")
    files=extract(raw,args.output)
    m=d.exact_json(files["build.json"])
    d.keys(m,("schema","repository","workflow","run","attempt","event","workflow_sha","workflow_tree",
              "branch_head","branch_base","event_identity","original_origin","base","head","trees","binaries","original_recipe",
              "proof_scope","toolchain","runner","diagnostic_sources","files","receipt_sha256"))
    d.require(m["schema"]=="rss-original-build-2" and m["repository"]==REPO and m["workflow"]==WORKFLOW and
              m["run"]==wanted["run"] and m["attempt"]==wanted["attempt"] and m["event"]==origin["event"] and
              m["branch_head"]==origin["run_head_sha"] and m["branch_base"]==origin["base_sha"] and
              m["event_identity"]=={k:origin[k] for k in ("event","run_head_sha","repository_id","job_id",
                  "head_ref","base_ref","base_sha","pr_number","workflow_ref")} and d.COMMIT.fullmatch(m["workflow_sha"]) and
              d.COMMIT.fullmatch(m["workflow_tree"]) and
              ((m["event"]=="pull_request" and d.COMMIT.fullmatch(m["branch_base"])) or
               (m["event"]=="workflow_dispatch" and m["branch_head"]==m["workflow_sha"] and m["branch_base"] is None)),
              "wrong exact actual build manifest run/source association")
    d.require(m["original_origin"]==d.ORIGIN and m["base"]==d.BASE and m["head"]==d.HEAD and m["trees"]==d.TREES and
              m["binaries"]==d.ORIGINAL_BINARIES and m["original_recipe"]==d.ORIGINAL_INPUTS[".github/workflows/controlled-benchmark.yml"] and
              m["proof_scope"]=="historical proof-enabled O3, fallback default; byte-equivalence only" and
              m["toolchain"]=={"rattle":RATTLE,"bazel":BAZEL,"go":GO} and
              m["diagnostic_sources"]==code_identity(args.repo.resolve(strict=True)),
              "different exact original recipe or reviewed diagnostic source")
    host=m["runner"]
    d.keys(host,("cpu_model","cpu_affinity","physical_cores","kernel_release","page_bytes","image_version",
                 "open_file_soft_limit","scope"))
    d.require(type(host["cpu_model"]) is str and 0<len(host["cpu_model"])<=256 and
              type(host["cpu_affinity"]) is list and len(host["cpu_affinity"])==4 and
              all(type(c) is int and c>=0 for c in host["cpu_affinity"]) and
              sorted(set(host["cpu_affinity"]))==host["cpu_affinity"] and
              type(host["physical_cores"]) is int and 1<=host["physical_cores"]<=4 and
              type(host["kernel_release"]) is str and 0<len(host["kernel_release"])<=256 and
              type(host["page_bytes"]) is int and host["page_bytes"]>0 and
              type(host["open_file_soft_limit"]) is int and host["open_file_soft_limit"]>0 and
              (host["image_version"] is None or re.fullmatch(r"[A-Za-z0-9._-]{1,80}",host["image_version"])) and
              host["scope"]=="observed hosted build identity, not proof of later sampling host","wrong actual build runner identity")
    d.require(set(m["files"])==FILES and all(d.identity(files[name])==m["files"][name] for name in FILES) and
              m["receipt_sha256"]==wanted["receipt_sha256"]==d.sha(files["images/receipt.json"]),"different actual build member ledger")
    check_logs(args.output)
    _,receipt=d.verified_images(args.output/"images",wanted["receipt_sha256"])
    d.require(receipt["admission_run"]==wanted["run"] and receipt["admission_attempt"]==wanted["attempt"] and
              receipt["provenance"]["kind"]=="original-byte-equivalent","wrong original admission receipt run")
    d.write(args.output/"verified-origin.json",d.canonical(origin|{
        "build_manifest_sha256":d.sha(files["build.json"]),"original_images":d.ORIGINAL_BINARIES,
        "diagnostic_sources":m["diagnostic_sources"],"proof_scope":m["proof_scope"]}))
    print("Exact independently approved prior raw ZIP/CRC, build logs, original image and source receipts verified.")

def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest="command",required=True)
    show=sub.add_parser("show-log");show.add_argument("--log",type=Path,required=True)
    seal=sub.add_parser("seal-build")
    for name in ("repo","bundle","run-meta","jobs-meta"):seal.add_argument("--"+name,type=Path,required=True)
    origin=sub.add_parser("verify-origin")
    for name in ("artifact-meta","run-meta","jobs-meta","output"):origin.add_argument("--"+name,type=Path,required=True)
    bundle=sub.add_parser("verify-bundle")
    for name in ("repo","origin","download","output"):bundle.add_argument("--"+name,type=Path,required=True)
    for command in (origin,bundle):
        for name in ("build-run","build-attempt","artifact-id","archive-sha256","receipt-sha256"):
            command.add_argument("--"+name,required=True)
    args=parser.parse_args()
    if args.command=="show-log":
        sys.stdout.buffer.write(check_log(args.log));sys.stdout.buffer.flush()
    else:{"seal-build":manifest,"verify-origin":metadata,"verify-bundle":validate_bundle}[args.command](args)

def refusal_message(stage,error):
    stage=stage if stage in ("show-log","seal-build","verify-origin","verify-bundle") else "unknown"
    phase=""
    if stage=="seal-build" and type(error) is SealRefusal:
        phase=" phase="+(error.phase if error.phase in SEAL_PHASES else "unknown")
    return "RSS_CI_EVIDENCE_REFUSED stage="+stage+phase+" kind="+type(error).__name__

if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,RuntimeError,subprocess.SubprocessError,zipfile.BadZipFile) as error:
        stage=sys.argv[1] if len(sys.argv)>1 else "unknown"
        print(refusal_message(stage,error),file=sys.stderr);sys.exit(1)
