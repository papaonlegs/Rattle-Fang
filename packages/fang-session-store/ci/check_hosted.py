"""Hosted-only exact committed snapshot, conditional proof/native/consumer gates."""
import argparse
from datetime import datetime
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from types import SimpleNamespace
HERE=Path(__file__).resolve().parent
PACKAGE=HERE.parent
REPO=PACKAGE.parent.parent
PACKAGES=("fang-session-store","fang-session","fang-api-auth","fang-postgres","fang-crypto","fang-tls-openssl","fang-openssl-backend")
RATTLE="3237c1496bb7566637d2bacf51c67d8c984d4e56"
MAX_LOG=64*1024*1024
MAX_GRAPH=256*1024*1024
MAX_QUERY_STDERR=8*1024*1024
GRAPH_ARRAYS=("actions","targets","artifacts","pathFragments","depSetOfFiles")
FIXED={"PATH":"/usr/bin:/bin","LC_ALL":"C","LANG":"C","TZ":"UTC","GITHUB_ACTIONS":"true"}
POLICY="src/policy.rt"
VERSION_TEXT="bazel 9.3.1\n"
VERSION_PREFACE=re.compile(
    r"([0-9]{4}/[0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}) Downloading "
    r"https://releases\.bazel\.build/9\.3\.1/release/bazel-9\.3\.1-linux-x86_64\.\.\.\n")
STAGES=("arguments","evidence-directory","identity","tracked","snapshot","load-graph","load-logs",
    "load-material","load-negative","load-oracle","policy-manifest","native-version","consumer-version",
    "version-controls","aquery-controls","prerequisite-diagnostic-controls","source-receipt","native-aquery-capture","consumer-aquery-capture",
    "negative-aquery-capture","native-aquery-json","consumer-aquery-json","negative-aquery-json",
    "native-graph","consumer-graph","negative-graph","native-build","consumer-build",
    "native-test","native-materialize","consumer-materialize","negative-fixtures","mutations","restored-source")
SOURCE_ROLE_NAMES=("hosted","store-graph","store-logs","store-material","store-negative","store-oracle",
    "lifecycle-graph","lifecycle-pins","lifecycle-material","api-ledger","unknown")
CURRENT_STAGE="arguments"
FAILURE_EVIDENCE=None
SOURCE_ROLES={str(Path(__file__).resolve()):"hosted",str(__file__):"hosted"}

def require(ok,message):
    if not ok:
        raise AssertionError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def blob(data):
    return hashlib.sha1(("blob "+str(len(data))+"\0").encode()+data).hexdigest()

def load(name,file):
    spec=importlib.util.spec_from_file_location(name,file)
    obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj)
    return obj

def receipt(path,obj):
    require(not path.exists(),"duplicate evidence receipt")
    raw=json.dumps(obj,sort_keys=True,indent=2)+"\n"
    require(0<len(raw.encode())<=MAX_GRAPH,"receipt size")
    path.write_text(raw,encoding="utf-8")

def mark_stage(name):
    global CURRENT_STAGE
    require(name in STAGES,"unknown internal assurance stage")
    CURRENT_STAGE=name

# Independently bounded retention schema. The diagnostic checker may compute
# arbitrary equality classes internally, but never export arbitrary values.
PREREQUISITE_ROLES=("local","rattle","fang-session-store","fang-session","fang-api-auth",
    "fang-postgres","fang-crypto","fang-tls-openssl","fang-openssl-backend",
    "rules-rust","rust-toolchain","bazel-tool","other-external","other")
PREREQUISITE_MNEMONICS=("Action","FileWrite","TemplateExpand","Symlink","UnresolvedSymlink",
    "SourceSymlink","SolibSymlink","RunfilesTree","RunfilesManifest","CppCompile","CppLink",
    "Genrule","Rustc","RustcLink","RustcMetadata","Rustdoc","RattleObject","RattleImports",
    "RattleShims","RattleInterface","RattleBodies","RattleContracts","RattleTheorem",
    "RattleTyping","RattleVerdict","RattlePublish","RattleLogic","RattleLogicHashes",
    "RattleTestList","other")
PREREQUISITE_SUFFIXES=("params","runfiles","manifest","rust-archive","rust-metadata","archive",
    "shared-library","object","rust-source","dependency","json","text","shell","other")
PREREQUISITE_ROW_COUNTS=("maker_count","inspected_makers","artifact_path_ids",
    "distinct_action_rows","distinct_owner_ids","distinct_owner_labels","distinct_action_keys",
    "key_missing_rows","key_hex32_rows","key_hex64_rows","key_other_rows",
    "distinct_configurations","distinct_execution_platforms","distinct_aspect_descriptors",
    "distinct_input_dep_sets","valid_input_rows","distinct_input_ids","distinct_input_paths_kinds",
    "valid_output_rows","distinct_output_ids","distinct_output_paths_kinds","distinct_primary_outputs",
    "distinct_raw_argv","distinct_param_files","valid_resolved_argv_rows","distinct_resolved_argv",
    "distinct_environment_rows","distinct_environment_values","distinct_execution_info_rows",
    "distinct_execution_info_values","duplicate_output_rows","repeated_current_output_rows",
    "missing_primary_rows","tree_input_rows","self_input_rows","input_discovery_rows",
    "invalid_owner_rows","unknown_action_fields_rows")
def prerequisite_shape(shape,require_conflict):
    top={"target_role","visited_count","conflicting_artifact_count","invalid_traversal_rows","truncated","groups"}
    if type(shape) is not dict:
        return None
    if (set(shape)=={"target_role","unavailable"} and type(shape["target_role"]) is str
            and shape["target_role"] in ("native-plain","native-io","consumer") and shape["unavailable"] is True):
        return dict(shape)
    if set(shape)!=top:
        return None
    def bounded(value,low,high):
        return type(value) is int and low<=value<=high
    def selected(value,choices):
        return type(value) is str and value in choices
    def histogram(value,choices,expected):
        return type(value) is dict and 1<=len(value)<=len(choices) and all(
            selected(k,choices) and bounded(v,1,expected) for k,v in value.items()
            ) and sum(value.values())==expected
    if not (selected(shape["target_role"],("native-plain","native-io","consumer"))
            and bounded(shape["visited_count"],1,20000)
            and bounded(shape["conflicting_artifact_count"],1 if require_conflict else 0,shape["visited_count"])
            and bounded(shape["invalid_traversal_rows"],0,20000)
            and type(shape["truncated"]) is bool and type(shape["groups"]) is list
            and 0<=len(shape["groups"])<=64
            and bool(shape["groups"])==(shape["conflicting_artifact_count"]>0)):
        return None
    exact=set(PREREQUISITE_ROW_COUNTS)|{"artifact_role","artifact_kind","artifact_suffix",
        "owner_roles","mnemonics","occurrences"}
    groups=[];signatures=set()
    for row in shape["groups"]:
        if type(row) is not dict or set(row)!=exact:
            return None
        if not (selected(row["artifact_role"],PREREQUISITE_ROLES)
                and selected(row["artifact_kind"],("tree","file"))
                and selected(row["artifact_suffix"],PREREQUISITE_SUFFIXES)
                and bounded(row["maker_count"],2,10000)
                and bounded(row["inspected_makers"],1,min(row["maker_count"],64))
                and bounded(row["artifact_path_ids"],1,10000)
                and bounded(row["occurrences"],1,shape["conflicting_artifact_count"])):
            return None
        n=row["inspected_makers"]
        if not (all(bounded(row[k],0,n) for k in PREREQUISITE_ROW_COUNTS
                if k not in ("maker_count","artifact_path_ids","inspected_makers"))
                and histogram(row["owner_roles"],PREREQUISITE_ROLES,n)
                and histogram(row["mnemonics"],PREREQUISITE_MNEMONICS,n)):
            return None
        if (row["key_missing_rows"]+row["key_hex32_rows"]+row["key_hex64_rows"]+row["key_other_rows"]!=n
                or row["distinct_action_rows"]<1
                or row["distinct_input_ids"]>row["valid_input_rows"]
                or row["distinct_input_paths_kinds"]>row["valid_input_rows"]
                or row["distinct_output_ids"]>row["valid_output_rows"]
                or row["distinct_output_paths_kinds"]>row["valid_output_rows"]
                or row["distinct_resolved_argv"]>row["valid_resolved_argv_rows"]
                or row["distinct_owner_labels"]>n-row["invalid_owner_rows"]
                or row["distinct_action_keys"]>n-row["key_missing_rows"]
                or (not shape["truncated"] and n!=row["maker_count"])):
            return None
        safe={k:row[k] for k in (*PREREQUISITE_ROW_COUNTS,"artifact_role","artifact_kind",
            "artifact_suffix","occurrences")}
        safe["owner_roles"]=dict(row["owner_roles"]);safe["mnemonics"]=dict(row["mnemonics"])
        signature=json.dumps({k:v for k,v in safe.items() if k!="occurrences"},sort_keys=True,separators=(",",":"))
        if signature in signatures:
            return None
        signatures.add(signature);groups.append(safe)
    covered=sum(row["occurrences"] for row in groups)
    if covered>shape["conflicting_artifact_count"] or (not shape["truncated"] and covered!=shape["conflicting_artifact_count"]):
        return None
    return {k:shape[k] for k in ("target_role","visited_count","conflicting_artifact_count",
        "invalid_traversal_rows","truncated")}|{"groups":groups}

def failure_record(error):
    # Never include the exception text, argv, environment, filename, raw
    # compiler output, or a traceback. Only a fixed category and a static
    # line in an explicitly named first-party source file are admissible.
    if isinstance(error,AssertionError):
        kind="assertion"
    elif isinstance(error,UnicodeError):
        kind="encoding"
    elif isinstance(error,subprocess.TimeoutExpired):
        kind="timeout"
    elif isinstance(error,subprocess.SubprocessError):
        kind="subprocess"
    elif isinstance(error,OSError):
        kind="os"
    elif isinstance(error,json.JSONDecodeError):
        kind="json-shape"
    elif isinstance(error,(ValueError,TypeError,KeyError,IndexError)):
        kind="value-shape"
    elif isinstance(error,ImportError):
        kind="import"
    else:
        kind="unexpected"
    role,line="unknown",0
    trace=error.__traceback__
    while trace is not None:
        code=trace.tb_frame.f_code
        selected=SOURCE_ROLES.get(code.co_filename,"unknown")
        if selected in SOURCE_ROLE_NAMES and selected!="unknown" and code.co_name!="require":
            if 1<=trace.tb_lineno<=10000:
                role,line=selected,trace.tb_lineno
        trace=trace.tb_next
    result={"stage":CURRENT_STAGE if CURRENT_STAGE in STAGES else "unknown",
        "kind":kind,"source_role":role,"source_line":line}
    # A narrowly typed optional shape from the image-argument checker.
    # Validate fixed keys, exact roles, counts and a boolean before copying
    # anything. Never retain unknown values, paths or argument strings.
    keys=("root_count","name_exact_count","name_separated_count","name_other_count",
        "type_exact_count","type_separated_count","type_other_count")
    shape=getattr(error,"image_argument_shape",None) if isinstance(error,AssertionError) else None
    if (type(shape) is dict and set(shape)==(set(keys)|{"target_role","root_name_type_order"})
            and type(shape["target_role"]) is str and shape["target_role"] in ("native-plain","native-io","consumer")
            and all(type(shape[k]) is int and 0<=shape[k]<=10000 for k in keys)
            and type(shape["root_name_type_order"]) is bool):
        result["image_argument_shape"]={k:shape[k] for k in (*keys,"target_role","root_name_type_order")}
    prerequisites=prerequisite_shape(getattr(error,"image_prerequisite_shape",None)
        if isinstance(error,AssertionError) else None,True)
    if prerequisites is not None:
        result["image_prerequisite_shape"]=prerequisites
        related=prerequisite_shape(getattr(error,"image_related_prerequisite_shape",None),False)
        counterpart={"native-plain":"native-io","native-io":"native-plain"}.get(prerequisites["target_role"])
        if related is not None and related["target_role"]==counterpart:
            result["image_related_prerequisite_shape"]=related
    return result

def reporter_controls():
    # An exception message is never a diagnostic category. These fixed
    # exception shapes carry a synthetic private-looking canary which must
    # never occur in the receipt. No arbitrary exception string is emitted.
    token="SYNTHETIC_PRIVATE_PATH_VALUE_LOG_CANARY"
    examples=((AssertionError(token),"assertion"),(UnicodeError(token),"encoding"),
        (subprocess.TimeoutExpired(token,1),"timeout"),(subprocess.CalledProcessError(1,token),"subprocess"),
        (OSError(token),"os"),(json.JSONDecodeError(token,token,0),"json-shape"),
        (ValueError(token),"value-shape"),(TypeError(token),"value-shape"),
        (KeyError(token),"value-shape"),(IndexError(token),"value-shape"),
        (ImportError(token),"import"),(RuntimeError(token),"unexpected"))
    for error,kind in examples:
        actual=failure_record(error)
        require(actual=={"stage":CURRENT_STAGE,"kind":kind,"source_role":"unknown","source_line":0}
            and token not in json.dumps(actual),"unsafe diagnostic control")
    try:
        # Exercise the actual source frame, not just a constructed error
        # without a traceback. Its raw message still must never escape.
        raise AssertionError(token)
    except AssertionError as error:
        actual=failure_record(error)
        require(actual=={"stage":CURRENT_STAGE,"kind":"assertion",
            "source_role":"hosted","source_line":error.__traceback__.tb_lineno}
            and token not in json.dumps(actual),"unsafe source-frame diagnostic control")
    # A fixed shape can be retained; malformed fields and an otherwise
    # well-formed record carrying an extra private-looking key cannot.
    shape={"target_role":"native-plain","root_count":1,"name_exact_count":0,
        "name_separated_count":1,"name_other_count":0,"type_exact_count":1,
        "type_separated_count":0,"type_other_count":0,"root_name_type_order":False}
    error=AssertionError(token)
    error.image_argument_shape=shape
    actual=failure_record(error)
    require(actual.get("image_argument_shape")==shape and token not in json.dumps(actual),
        "wrong fixed image argument diagnostic shape")
    invalid=({**shape,"raw":token},{**shape,"target_role":token},{**shape,"root_count":token},
        {**shape,"name_exact_count":True},{**shape,"root_name_type_order":token})
    for bad in invalid:
        error.image_argument_shape=bad
        actual=failure_record(error)
        require("image_argument_shape" not in actual and token not in json.dumps(actual),
            "unsafe image argument diagnostic shape")
    return len(examples)+1+1+len(invalid)

def prerequisite_reporter_controls(graph):
    # The allowlists must agree, but privacy validation stays independent
    # of the error object and of the graph module that produced the counts.
    require((PREREQUISITE_ROLES,PREREQUISITE_MNEMONICS,PREREQUISITE_SUFFIXES,PREREQUISITE_ROW_COUNTS)==
        (graph.PREREQUISITE_ROLES,graph.PREREQUISITE_MNEMONICS,graph.PREREQUISITE_SUFFIXES,
         graph.PREREQUISITE_ROW_COUNTS),"prerequisite diagnostic schema drift")
    token="SYNTHETIC_PRIVATE_PATH_VALUE_LOG_CANARY"
    row={k:0 for k in PREREQUISITE_ROW_COUNTS}
    row.update(maker_count=2,inspected_makers=2,artifact_path_ids=1,distinct_action_rows=1,
        distinct_owner_ids=1,distinct_owner_labels=1,distinct_action_keys=1,key_hex64_rows=2,
        valid_input_rows=2,distinct_input_ids=1,distinct_input_paths_kinds=1,valid_output_rows=2,
        distinct_output_ids=1,distinct_output_paths_kinds=1,distinct_primary_outputs=1,
        artifact_role="rust-toolchain",artifact_kind="file",artifact_suffix="params",occurrences=1,
        owner_roles={"rules-rust":2},mnemonics={"FileWrite":2})
    shape={"target_role":"native-plain","visited_count":4,"conflicting_artifact_count":1,
        "invalid_traversal_rows":0,"truncated":False,"groups":[row]}
    def record(value,related=None):
        error=AssertionError(token)
        error.image_prerequisite_shape=value
        error.image_related_prerequisite_shape=related
        actual=failure_record(error)
        require(token not in json.dumps(actual),"unsafe prerequisite diagnostic private canary")
        return actual
    require(record(shape).get("image_prerequisite_shape")==shape,
        "wrong fixed prerequisite diagnostic shape")
    truncated=dict(shape,truncated=True,conflicting_artifact_count=2)
    require(record(truncated).get("image_prerequisite_shape")==truncated,
        "wrong bounded prerequisite diagnostic shape")
    def group(**changes):
        return dict(shape,groups=[dict(row,**changes)])
    invalid=(dict(shape,raw=token),dict(shape,target_role=token),dict(shape,visited_count=True),
        dict(shape,truncated=token),dict(shape,groups=[row]*65),dict(shape,groups=[row,row]),
        dict(shape,conflicting_artifact_count=2),group(raw=token),group(artifact_role=token),
        group(artifact_suffix=token),group(artifact_kind=token),group(maker_count=True),
        group(inspected_makers=0),group(owner_roles={token:2}),group(mnemonics={token:2}),
        group(mnemonics={"FileWrite":token}),group(key_hex64_rows=1),group(distinct_input_ids=3),
        group(occurrences=2),group(maker_count=3),group(artifact_path_ids=0))
    require(len(invalid)==21,"wrong diagnostic rejection inventory")
    for bad in invalid:
        require("image_prerequisite_shape" not in record(bad),"unsafe prerequisite diagnostic shape")
    unavailable={"target_role":"native-plain","unavailable":True}
    related_unavailable={"target_role":"native-io","unavailable":True}
    related_clean={"target_role":"native-io","visited_count":1,"conflicting_artifact_count":0,
        "invalid_traversal_rows":0,"truncated":False,"groups":[]}
    require(record(unavailable).get("image_prerequisite_shape")==unavailable,
        "wrong fixed unavailable prerequisite diagnostic")
    require(record(shape,related_unavailable).get("image_related_prerequisite_shape")==related_unavailable,
        "wrong fixed unavailable related prerequisite diagnostic")
    require(record(shape,related_clean).get("image_related_prerequisite_shape")==related_clean,
        "wrong clean related prerequisite diagnostic")
    further=((shape,dict(related_clean,target_role="native-plain")),
        (dict(shape,target_role="consumer"),related_clean),(dict(shape,raw=token),related_clean),
        (shape,dict(related_unavailable,target_role=token)),(shape,dict(related_unavailable,unavailable=False)),
        (shape,dict(related_clean,raw=token)),(shape,dict(related_clean,groups=[row])),
        (shape,dict(related_clean,visited_count=0)))
    require(len(further)==8,"wrong related diagnostic rejection inventory")
    for value,related in further:
        require("image_related_prerequisite_shape" not in record(value,related),
            "unsafe related prerequisite diagnostic")
    return 34

def report_failure(error):
    record=failure_record(error)
    # This fixed-format line is available even if a failure happens before
    # an artifact directory can be created or its storage is unavailable.
    print("SESSION_STORE_ASSURANCE_FAILURE stage={stage} kind={kind} source_role={source_role} source_line={source_line}".format(**record),flush=True)
    if FAILURE_EVIDENCE is not None:
        try:
            receipt(FAILURE_EVIDENCE/"failure-stage.json",record)
        except Exception:
            print("SESSION_STORE_ASSURANCE_FAILURE_RECEIPT unavailable",flush=True)

def identity():
    require(os.environ.get("GITHUB_ACTIONS")=="true","hosted only")
    labels={}
    for key in ("FANG_HEAD","FANG_BASE","GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT"):
        value=os.environ.get(key,"")
        require(re.fullmatch(r"[a-f0-9]{40}" if key.startswith("FANG") else r"[1-9][0-9]*",value),"wrong exact run association")
        labels[key.lower()]=value
    head=subprocess.run(["git","rev-parse","HEAD"],cwd=REPO,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30).stdout.decode("ascii").strip()
    require(head==labels["fang_head"],"wrong actual checkout")
    return labels

def selected_pin(path):
    part=path.split("/");pkg,name=part[1],"/".join(part[2:])
    common={"BUILD.bazel","MODULE.bazel","MODULE.bazel.lock",".bazelversion",".bazelrc"}
    if pkg=="fang-openssl-backend":
        return name in {"BUILD.bazel","MODULE.bazel","MODULE.bazel.lock","build-provider.sh","ci/check_graph.py"} or ("/" not in name and name.endswith(".bzl")) or name.startswith(("include/","provenance/"))
    if pkg=="fang-session":
        common|={"ci/check_graph.py","ci/materialize.py","ci/pins.py"}
    if pkg=="fang-api-auth":
        common|={"expected-axioms.txt","ci/check_verdict.py"}
    if pkg=="fang-tls-openssl":
        common|={"shim.c","tls_policy.h","ci/install-openssl.sh"}
    return name in common or name.startswith(("src/","proofs/","specs/"))

def tracked():
    raw=subprocess.run(["git","ls-files","-s","-z","--",*("packages/"+p for p in PACKAGES)],cwd=REPO,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=30).stdout
    require(raw.endswith(b"\0") and len(raw)<1024*1024,"wrong source inventory")
    rows=[]
    for row in raw[:-1].split(b"\0"):
        meta,name=row.decode("utf-8").split("\t",1);mode,digest,stage=meta.split(" ")
        require(mode in ("100644","100755") and re.fullmatch(r"[a-f0-9]{40}",digest) and stage=="0"
            and re.fullmatch(r"packages/[A-Za-z0-9_.+/-]+",name) and ".." not in name.split("/")
            and name.split("/")[1] in PACKAGES,"wrong committed source identity")
        path=REPO/name
        require(path.is_file() and not path.is_symlink() and path.resolve(strict=True).is_relative_to(REPO.resolve(strict=True)),
                "wrong committed source leaf")
        require(blob(path.read_bytes())==digest and bool(path.stat().st_mode&stat.S_IXUSR)==(mode=="100755"),
                "working source differs from committed identity")
        rows.append({"path":name,"mode":mode,"sha":digest})
    require(len(rows)==len({x["path"] for x in rows}),"duplicate committed path")
    manifest=json.loads((HERE/"dependency-roster.json").read_text())
    require(manifest["schema"]==1 and len(manifest["rows"])==63,"wrong reviewed dependency roster")
    actual=[r for r in rows if r["path"].split("/")[1]!=PACKAGES[0] and selected_pin(r["path"])]
    require(sorted(actual,key=lambda x:x["path"])==sorted(manifest["rows"],key=lambda x:x["path"]),
        "reviewed dependency source closure changed; repin required")
    require({x["path"].split("/")[1] for x in rows}==set(PACKAGES),"missing package source snapshot")
    return rows

def snapshot(location,rows):
    for row in rows:
        path=Path(row["path"]);dst=location/path;dst.parent.mkdir(parents=True,exist_ok=True)
        data=(REPO/path).read_bytes();require(blob(data)==row["sha"],"source changed during snapshot")
        dst.write_bytes(data);dst.chmod(0o755 if row["mode"]=="100755" else 0o644)
    return location/"packages"/PACKAGES[0]

def snapshot_sha(location,rows,mutable=False):
    found=[]
    for row in rows:
        path=location/row["path"];require(path.is_file() and not path.is_symlink(),"snapshot source lost")
        data=path.read_bytes()
        if not (mutable and row["path"]=="packages/"+PACKAGES[0]+"/"+POLICY):
            require(blob(data)==row["sha"],"snapshot changed outside selected scalar")
        found.append((row["path"],row["mode"],sha(data)))
    return sha(json.dumps(found,separators=(",",":"),sort_keys=True).encode())

def capture(cmd,work,limit=MAX_LOG,timeout=3600,env=None):
    # Raw output stays only in this disposed hosted runner file.
    with tempfile.TemporaryFile() as output:
        run=subprocess.run(cmd,cwd=work,stdout=output,stderr=subprocess.STDOUT,timeout=timeout,env=env,
            stdin=subprocess.DEVNULL,check=False)
        require(0<=output.tell()<=limit,"bounded hosted output exceeded")
        output.seek(0);data=output.read(limit+1)
    return SimpleNamespace(returncode=run.returncode,stdout=data.decode("utf-8",errors="strict"))

def bazel(work,provider,action,*args,limit=MAX_LOG):
    return capture(["bazel",action,"--override_module=rattle="+os.environ["RATTLE_WORKSPACE"],
        "--@fang_openssl_backend//:mode="+provider,"--sandbox_default_allow_network=false","--strip=never",
        "--color=no","--curses=no",*args],work,limit=limit)

def version_shape(status,stdout,stderr):
    require(status==0 and stdout==VERSION_TEXT,"wrong pinned Bazel release")
    if stderr=="":
        return "plain"
    match=VERSION_PREFACE.fullmatch(stderr)
    require(match is not None,"unexpected pinned Bazel version stderr")
    try:
        # Exact ASCII shape above plus real date/time, not arbitrary preface.
        datetime.strptime(match[1],"%Y/%m/%d %H:%M:%S")
    except ValueError:
        raise AssertionError("wrong pinned Bazel download timestamp") from None
    return "pinned-download-preface"

def version_controls():
    observed="2026/12/25 18:54:48 Downloading https://releases.bazel.build/9.3.1/release/bazel-9.3.1-linux-x86_64...\n"
    require(version_shape(0,VERSION_TEXT,"")=="plain"
        and version_shape(0,VERSION_TEXT,observed)=="pinned-download-preface","wrong exact positive Bazel version shape")
    variants=((1,VERSION_TEXT,""),(0,"bazel 9.3.2\n",""),(0,VERSION_TEXT.rstrip("\n"),""),
        (0,observed+VERSION_TEXT,""),(0,VERSION_TEXT,observed+observed),
        (0,VERSION_TEXT,observed.replace("/9.3.1/","/9.3.2/",1)),
        (0,VERSION_TEXT,observed.replace("linux-x86_64","linux-arm64")),
        (0,VERSION_TEXT,observed.replace("2026/12/25","2026/02/30")),
        (0,VERSION_TEXT,observed.replace("18:54:48","25:54:48")),
        (0,VERSION_TEXT,observed.rstrip("\n")),(0,VERSION_TEXT,observed+"unrelated\n"),
        (0,VERSION_TEXT,"unrelated\n"),(0,VERSION_TEXT,observed.replace("https://","http://")),
        (0,VERSION_TEXT,observed.replace("...","..")),(0,VERSION_TEXT,VERSION_TEXT+observed))
    require(len(variants)==len(set(variants))==15,"wrong exact Bazel version control inventory")
    for args in variants:
        try:
            version_shape(*args)
        except AssertionError:
            pass
        else:
            raise AssertionError("corrupt Bazel version shape accepted")
    return len(variants)

def prepare(work):
    require(os.environ.get("RATTLE_COMMIT")==RATTLE and (work/".bazelversion").read_bytes()==b"9.3.1\n","wrong exact tool setup")
    # Bazelisk prints the one pinned binary download notice to stderr on
    # a cold runner. Do not mix that channel with the actual version.
    with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
        release=subprocess.run(["bazel","--version"],cwd=work,stdout=out,stderr=err,
            stdin=subprocess.DEVNULL,timeout=60,check=False)
        require(0<=out.tell()<=512 and 0<=err.tell()<=512,"bounded Bazel version output exceeded")
        out.seek(0);err.seek(0)
        stdout=out.read(513).decode("utf-8",errors="strict")
        stderr=err.read(513).decode("utf-8",errors="strict")
    return version_shape(release.returncode,stdout,stderr)

def unique_json_pairs(items):
    result={}
    for key,value in items:
        require(key not in result,"duplicate aquery JSON key")
        result[key]=value
    return result

def reject_json_constant(_):
    raise AssertionError("nonfinite aquery JSON number")

def finite_json_float(raw):
    value=float(raw)
    require(math.isfinite(value),"nonfinite aquery JSON number")
    return value

def aquery_payload(status,stdout,stderr,logs,stdout_cap=MAX_GRAPH,stderr_cap=MAX_QUERY_STDERR):
    # A successful aquery's diagnostics are a separate channel, not a
    # prefix to be stripped or an input to the proof graph. Do not admit
    # failed commands, fatal/error output, or incomplete/malformed JSON.
    require(status==0,"configured conditional aquery failed")
    require(0<len(stdout)<=stdout_cap and len(stderr)<=stderr_cap,"bounded aquery output exceeded")
    diagnostics=stderr.decode("utf-8",errors="strict")
    require(not logs.NATIVE_BAD_BYTES.search(diagnostics),"unexpected aquery diagnostic control bytes")
    require(not any(logs.BROKEN.search(line) for line in diagnostics.split("\n")),
        "aquery diagnostic failure marker")
    value=json.loads(stdout.decode("utf-8",errors="strict"),object_pairs_hook=unique_json_pairs,
        parse_constant=reject_json_constant,parse_float=finite_json_float)
    require(type(value) is dict and all(isinstance(value.get(key),list) and value[key]
        and all(type(row) is dict for row in value[key]) for key in GRAPH_ARRAYS),
        "wrong aquery JSON graph envelope")
    return value

def aquery_controls(logs):
    # These are stream/JSON framing controls, not synthetic proof graphs.
    # The actual full graph must still pass all selected producer controls.
    fixture={name:[{}] for name in GRAPH_ARRAYS}
    raw=(json.dumps(fixture,separators=(",",":"))+"\n").encode()
    progress=(b"INFO: Invocation ID: 5bb286a6-887e-4985-82da-a1634e38c6df\n"
        b"Computing main repo mapping: \nLoading: 0 packages loaded\n"
        b"INFO: Found 1 target...\nINFO: 0 processes.\n"
        b"INFO: Build completed successfully, 0 total actions\n")
    require(aquery_payload(0,raw,b"",logs)==fixture and aquery_payload(0,raw,progress,logs)==fixture,
        "wrong exact positive aquery stream shape")
    invalid=(
        (1,raw,b"",MAX_GRAPH,MAX_QUERY_STDERR,"configured conditional aquery failed"),
        (0,b"",b"",MAX_GRAPH,MAX_QUERY_STDERR,"bounded aquery output exceeded"),
        (0,raw,b"",len(raw)-1,MAX_QUERY_STDERR,"bounded aquery output exceeded"),
        (0,raw,progress,MAX_GRAPH,len(progress)-1,"bounded aquery output exceeded"),
        (0,progress+raw,b"",MAX_GRAPH,MAX_QUERY_STDERR,"json"),
        (0,raw+progress,b"",MAX_GRAPH,MAX_QUERY_STDERR,"json"),
        (0,raw.rstrip()[:-1],b"",MAX_GRAPH,MAX_QUERY_STDERR,"json"),
        (0,raw+raw,b"",MAX_GRAPH,MAX_QUERY_STDERR,"json"),
        (0,raw.replace(b'"actions":[{}]',b'"actions":[{}],"actions":[{}]',1),b"",MAX_GRAPH,MAX_QUERY_STDERR,"duplicate aquery JSON key"),
        (0,raw.replace(b"{}",b'{"x":NaN}',1),b"",MAX_GRAPH,MAX_QUERY_STDERR,"nonfinite aquery JSON number"),
        (0,raw.replace(b"{}",b'{"x":1e309}',1),b"",MAX_GRAPH,MAX_QUERY_STDERR,"nonfinite aquery JSON number"),
        (0,b"[]\n",b"",MAX_GRAPH,MAX_QUERY_STDERR,"wrong aquery JSON graph envelope"),
        (0,(json.dumps({k:v for k,v in fixture.items() if k!="actions"})+"\n").encode(),b"",MAX_GRAPH,MAX_QUERY_STDERR,"wrong aquery JSON graph envelope"),
        (0,raw.replace(b'"actions":[{}]',b'"actions":[]',1),b"",MAX_GRAPH,MAX_QUERY_STDERR,"wrong aquery JSON graph envelope"),
        (0,raw.replace(b'"actions":[{}]',b'"actions":[1]',1),b"",MAX_GRAPH,MAX_QUERY_STDERR,"wrong aquery JSON graph envelope"),
        (0,b"\xff"+raw,b"",MAX_GRAPH,MAX_QUERY_STDERR,"encoding"),
        (0,raw,b"\xff",MAX_GRAPH,MAX_QUERY_STDERR,"encoding"),
        (0,raw,b"INFO: fatal unexpected\n",MAX_GRAPH,MAX_QUERY_STDERR,"aquery diagnostic failure marker"),
        (0,raw,b"[1 / 9] ERROR: unrelated\n",MAX_GRAPH,MAX_QUERY_STDERR,"aquery diagnostic failure marker"),
        (0,raw,b"ERROR: Build did NOT complete successfully\n",MAX_GRAPH,MAX_QUERY_STDERR,"aquery diagnostic failure marker"),
        (0,raw,b"INFO: \x1b[0m\n",MAX_GRAPH,MAX_QUERY_STDERR,"unexpected aquery diagnostic control bytes"),
        (0,raw,b"INFO: \r\n",MAX_GRAPH,MAX_QUERY_STDERR,"unexpected aquery diagnostic control bytes"))
    require(len(invalid)==len(set(invalid))==22,"wrong exact aquery stream control inventory")
    for status,out,err,out_cap,err_cap,wanted in invalid:
        try:
            aquery_payload(status,out,err,logs,out_cap,err_cap)
        except json.JSONDecodeError:
            require(wanted=="json","wrong aquery framing control refusal")
        except UnicodeError:
            require(wanted=="encoding","wrong aquery encoding control refusal")
        except AssertionError as error:
            require(str(error)==wanted,"wrong aquery exact control refusal")
        else:
            raise AssertionError("corrupt aquery stream accepted")
    return len(invalid)

def query_graph(work,provider,mode,query,receipt_name,evidence,logs,labels):
    mark_stage(mode+"-aquery-capture")
    command=["bazel","aquery","--override_module=rattle="+os.environ["RATTLE_WORKSPACE"],
        "--@fang_openssl_backend//:mode="+provider,"--sandbox_default_allow_network=false","--strip=never",
        "--color=no","--curses=no","--include_artifacts","--include_commandline","--include_param_files",
        "--output=jsonproto",query]
    # Keep both raw byte streams only in anonymous hosted-runner files.
    with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
        run=subprocess.run(command,cwd=work,stdout=out,stderr=err,
            stdin=subprocess.DEVNULL,timeout=3600,check=False)
        require(0<=out.tell()<=MAX_GRAPH and 0<=err.tell()<=MAX_QUERY_STDERR,"bounded aquery output exceeded")
        out.seek(0);err.seek(0)
        stdout=out.read(MAX_GRAPH+1);stderr=err.read(MAX_QUERY_STDERR+1)
    first=stdout.lstrip(b" \t\r\n")[:1]
    diagnostic_text=None
    try:
        diagnostic_text=stderr.decode("utf-8",errors="strict")
    except UnicodeError:
        pass
    facts=dict(labels,provider=provider,mode=mode,returncode=run.returncode,
        stdout_bytes=len(stdout),stdout_sha256=sha(stdout),
        stdout_prefix_shape="object" if first==b"{" else "array" if first==b"[" else "empty" if not first else "other",
        stderr_bytes=len(stderr),stderr_sha256=sha(stderr),stderr_lf_count=stderr.count(b"\n"),
        stderr_utf8=diagnostic_text is not None,stderr_failure_markers=None if diagnostic_text is None else
            sum(bool(logs.BROKEN.search(line)) for line in diagnostic_text.split("\n")))
    receipt(evidence/(receipt_name+"-aquery-stdio.json"),facts)
    mark_stage(mode+"-aquery-json")
    value=aquery_payload(run.returncode,stdout,stderr,logs)
    return value,facts

def collect(work,provider,mode,stage,evidence,graph,logs,labels,source_sha,controls):
    query="deps(set(//:fang_session_store //:session_store_test))" if mode=="native" else "deps(//:session_store_fixture)"
    value,stdio=query_graph(work,provider,mode,query,stage+"-"+mode,evidence,logs,labels)
    mark_stage(mode+"-graph")
    report=graph.checked(value,mode)
    report["controls"]=graph.controls(value,mode,report) if controls else []
    report.update(labels,provider=provider,stage=stage,source_sha256=source_sha,raw_graph_sha256=stdio["stdout_sha256"])
    receipt(evidence/(stage+"-"+mode+"-graph.json"),report)
    print(f"{stage} {mode}: {len(report['records'])} exact selected action roles; {len(report['controls'])} corrupt graph controls refused",flush=True)
    return report

def materialize(work,provider,mode,stage,evidence,report,graph,logs,material,oracle,controls):
    mark_stage(mode+"-build")
    d=report["directory"];names=graph.TARGETS[mode];selected=[d+"/"+graph.RATTLE+"/rattle"]
    for name in names:
        selected.extend(d+"/"+name+suffix for suffix in (".verdict",".verdict.axioms","","_image","_image_root.rs",".imports.o"))
        selected.extend(report["images"][name]["shims"].values());selected.extend(report["images"][name]["provider_archives"])
    lib=d+"/"+(graph.ROOT if mode=="native" else "external/"+graph.ROOT+"+/"+graph.ROOT)
    selected.extend(lib+x for x in (".contracts",".theorem",".typing",".tests.theorem"))
    if mode=="native":
        selected.extend((lib+".tests.linked-theorem",lib+".tests.test-list",d+"/session_store_test.sh"))
    download="--remote_download_regex=^(?:"+"|".join(re.escape(x) for x in selected)+")$"
    targets=["//:"+name for name in names]+["//:"+name+"_image" for name in names]
    if mode=="native":
        targets+=["//:fang_session_store","//:session_store_test"]
    build=bazel(work,provider,"build",download,*targets)
    require(build.returncode==0,"conditional proof/publication build failed")
    facts={}
    if mode=="native":
        mark_stage("native-test")
        run=bazel(work,provider,"test",download,"--nocache_test_results","--test_output=all","//:session_store_test")
        try:
            roster=logs.require_native(run,graph.TEST_NAMES)
            count=logs.native_controls(run,graph.TEST_NAMES) if controls else 0
            shape_controls=logs.native_shape_controls(graph.TEST_NAMES) if controls else {}
        except AssertionError:
            raise AssertionError("strict actual native result/terminal rejected") from None
        facts.update(native_names=sorted(roster),native_log_sha256=sha(run.stdout.encode()),native_log_controls=count,native_shape_controls=shape_controls)
    mark_stage(mode+"-materialize")
    facts["materialized"]=material.validate(work,report,provider,graph,controls)
    leaf=graph.exact_module("store_lifecycle_proof_leaf",graph.SIBLING/"materialize.py",
        "2d6b4714139d9f6c0968c1a1f12bd63b134cc72bdc3cf30886879c799761bc49")
    actual_root,alias=work/d,work/"bazel-bin";proofs={}
    for path in selected:
        if path.startswith(lib+".") and path.endswith((".contracts",".theorem",".typing",".linked-theorem")):
            require(path in report["records"],"materialized proof not from actual graph")
            relative=Path(path.removeprefix(d+"/"))
            data,_=leaf.leaf(actual_root/relative.parent,alias/relative.parent,relative.name,128*1024*1024)
            require(bool(data),"empty required selected proof");proofs[path]=sha(data)
    require(len(proofs)==(5 if mode=="native" else 4),"wrong materialized proof inventory")
    facts["proof_bytes"]=proofs
    for target in names:
        with tempfile.TemporaryDirectory(prefix="store-labels-") as raw:
            file=Path(raw)/"labels"
            cmd=["bazel","cquery","--override_module=rattle="+os.environ["RATTLE_WORKSPACE"],
                "--@fang_openssl_backend//:mode="+provider,"--sandbox_default_allow_network=false","--strip=never",
                "--output=starlark","--starlark:expr=str(target.label)","deps(//:"+target+")"]
            with file.open("wb") as out:
                selected_graph=subprocess.run(cmd,cwd=work,stdout=out,stderr=subprocess.PIPE,timeout=600)
            require(selected_graph.returncode==0 and 0<file.stat().st_size<=16*1024*1024,"wrong selected provider labels")
            checker=graph.HERE.parent.parent/"fang-openssl-backend"/"ci"/"check_graph.py"
            validation=capture(["python3","-I",str(checker),provider,str(file)],work,timeout=60)
            require(validation.returncode==0,"wrong exclusive provider graph choice")
            facts.setdefault("provider_graphs",{})[target]=sha(file.read_bytes())
    if mode=="consumer":
        oracle.main(work/d/names[0])
        facts.update(oracle_rows=905,oracle_sha256=sha(("\n".join(oracle.expected())+"\n").encode()),
            oracle_raw_controls=8,oracle_actual_cap_control=True)
    facts.update(build_log_sha256=sha(build.stdout.encode()),raw_graph_sha256=report["raw_graph_sha256"],
        source_sha256=report["source_sha256"],fang_head=report["fang_head"],fang_base=report["fang_base"],
        github_run_id=report["github_run_id"],github_run_attempt=report["github_run_attempt"],provider=provider,stage=stage)
    receipt(evidence/(stage+"-"+mode+"-materialized.json"),facts)
    return facts

def positive(work,provider,stage,evidence,graph,logs,material,oracle,labels,source_sha,controls=False):
    results={}
    for mode,directory in (("native",work),("consumer",work/"consumer")):
        report=collect(directory,provider,mode,stage,evidence,graph,logs,labels,source_sha,controls)
        results[mode]=materialize(directory,provider,mode,stage,evidence,report,graph,logs,material,oracle,controls)
    require(results["native"]["materialized"][graph.NATIVE[0]]["ledger_headers"]==results["consumer"]["materialized"][graph.CONSUMER[0]]["ledger_headers"],"native/consumer import scope differs")
    return results

def negatives(work,provider,graph,logs,diagnostic,evidence,labels):
    mark_stage("negative-fixtures")
    directory=work/"consumer"
    info=subprocess.run(["bazel","info","execution_root"],cwd=directory,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60,check=False)
    require(info.returncode==0 and len(info.stdout.splitlines())==1,"wrong consumer execution root")
    execution=Path(info.stdout.decode("utf-8").strip()).resolve(strict=True)
    require(execution.is_dir(),"missing actual execution root")
    results=[]
    for name in graph.NEGATIVES:
        query="deps(set(//:session_store_fixture //:negative_"+name+"))"
        graph_data,stdio=query_graph(directory,provider,"negative",query,"negative-"+name,evidence,logs,labels)
        mark_stage("negative-graph")
        selected=graph.negative_body(graph_data,name)
        graph_controls=graph.negative_controls(graph_data,name,selected)
        mark_stage("negative-fixtures")
        source=directory/"negative"/(name+".rt")
        original=source.read_text(encoding="utf-8")
        declared=execution/("negative/"+name+".rt")
        require(declared.samefile(source),"wrong actual negative source")
        hashes={}
        for path in selected["inputs"]:
            leaf=execution/path
            require(leaf.is_file(),"missing actual negative compile input");hashes[path]=sha(leaf.read_bytes())
        require(hashes[selected["inputs"][0]]=="f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0","wrong actual negative compiler")
        outputs=[execution/x for x in selected["outputs"]]
        require(not any(x.exists() or x.is_symlink() for x in outputs),"stale negative compiler output")
        repaired=diagnostic.repaired(name,original)
        require(repaired!=original,"wrong positive negative-fixture counterpart")
        try:
            run=capture(selected["words"],execution,limit=65536,timeout=300,env=FIXED|graph.MALLOC)
            require(not any(x.exists() or x.is_symlink() for x in outputs),"negative compiler left output")
            phase="validate"
            try:
                accepted=diagnostic.validate(run,name,original)
                phase="corruption-controls"
                corrupt=diagnostic.controls(run,name,original)
            except AssertionError as error:
                lines=run.stdout.splitlines()
                receipt(evidence/("negative-"+name+"-unclassified.json"),{"fixture":name,"status":run.returncode,"sha256":sha(run.stdout.encode()),
                    "lines":len(lines),"error_starts":sum(x.startswith("error: ") for x in lines),
                    "place_frames":sum(bool(diagnostic.PLACE.fullmatch(x)) for x in lines),
                    "canonical_count_frames":sum(bool(diagnostic.COUNT.fullmatch(x)) for x in lines),
                    "phase":phase,"predicate":failure_record(error),
                    "bounded_shape":diagnostic.failure_shape(run,name,original)})
                raise AssertionError("strict negative type/lifetime diagnostic not established") from None
            source.write_text(repaired,encoding="utf-8")
            positive_run=capture(selected["words"],execution,limit=65536,timeout=300,env=FIXED|graph.MALLOC)
            require(positive_run.returncode==0 and not positive_run.stdout and all(x.is_file() and not x.is_symlink() and x.stat().st_size>0 for x in outputs),"repaired exact negative fixture did not compile")
            results.append({"name":name,"body":selected["body"],"source_sha256":sha(original.encode()),"graph_sha256":stdio["stdout_sha256"],
                "input_hashes":hashes,"diagnostic_sha256":sha(run.stdout.encode()),"diagnostics":accepted,"corrupt_controls":corrupt,
                "negative_graph_controls":graph_controls,"repaired_source_sha256":sha(repaired.encode()),
                "repaired_output_sha256":[sha(x.read_bytes()) for x in outputs]})
        finally:
            source.write_text(original,encoding="utf-8")
            for path in outputs:
                if path.exists() or path.is_symlink():
                    path.unlink()
        for path,digest in hashes.items():
            require(sha((execution/path).read_bytes())==digest,"negative compile fixture dependency changed")
        print("exact negative source and repaired compile counterpart: "+name,flush=True)
    require(len(results)==8 and all(x["corrupt_controls"]==diagnostic.expected_controls(x["name"],x["diagnostics"])
        and len(x["negative_graph_controls"])==4 for x in results),"wrong negative fixture inventory")
    receipt(evidence/"negative-type-boundaries.json",dict(labels,provider=provider,results=results))

def change(pristine,row):
    matches=list(re.finditer(r"(?m)^pub\(super\) fn "+row["function"]+r"\b",pristine))
    require(len(matches)==1,"wrong mutation declaration")
    start=pristine.index("\n{\n",matches[0].start())+3;end=pristine.index("\n}\n",start)
    body=pristine[start:end]
    require(row["old"]!=row["replacement"] and body.count(row["old"])==1,"wrong exact mutation anchor")
    changed=pristine[:start]+body.replace(row["old"],row["replacement"],1)+pristine[end:]
    require(sha(changed.encode())==row["sha256"],"wrong sealed mutation byte identity")
    return changed

def mutations(work,location,rows,provider,manifest,baseline,pristine,evidence,labels,graph,logs,material,oracle):
    mark_stage("mutations")
    require(sha(pristine.encode())==manifest["source_sha256"]==manifest["restored_sha256"]
        and len(manifest["mutants"])==20 and len(manifest["positive_equivalents"])==2
        and manifest["owners"]==["//:fang_session_store","//:fang_session_store.tests"],"wrong proof mutation manifest")
    selected=manifest["mutants"]
    require([x["index"] for x in selected]==list(range(20)),"wrong semantic mutation index")
    result=[]
    for row in selected:
        mark_stage("mutations")
        changed=change(pristine,row);(work/POLICY).write_text(changed,encoding="utf-8")
        try:
            source=snapshot_sha(location,rows,mutable=True)
            run=bazel(work,provider,"build","--keep_going","//:fang_session_store")
            try:
                owners=logs.require_mutation(run,row["function"],changed);corrupt=logs.mutation_controls(run,row["function"],changed)
            except AssertionError:
                receipt(evidence/("mutation-"+str(row["index"])+"-unclassified.json"),{"index":row["index"],"function":row["function"],
                    "returncode":run.returncode,"log_sha256":sha(run.stdout.encode()),"action_failures":sum(x.startswith("ERROR: ") and "RattleTheorem command" in x for x in run.stdout.splitlines())})
                raise AssertionError("strict dual theorem owner rejection not established") from None
            require(corrupt==14,"wrong proof log control inventory")
            result.append({"index":row["index"],"function":row["function"],"source_sha256":sha(changed.encode()),"snapshot_sha256":source,
                "owners":owners,"log_sha256":sha(run.stdout.encode()),"corrupt_controls":corrupt})
        finally:
            (work/POLICY).write_text(pristine,encoding="utf-8")
        print("both exact targeted theorem owners refused mutation "+str(row["index"]),flush=True)
    for row in manifest["positive_equivalents"]:
        modified=change(pristine,row);(work/POLICY).write_text(modified,encoding="utf-8")
        try:
            positive(work,provider,"equivalent-"+str(row["index"]),evidence,graph,logs,material,oracle,labels,snapshot_sha(location,rows,mutable=True))
        finally:
            (work/POLICY).write_text(pristine,encoding="utf-8")
    restored=positive(work,provider,"restored",evidence,graph,logs,material,oracle,labels,snapshot_sha(location,rows))
    for mode in ("native","consumer"):
        require(baseline[mode]["source_sha256"]==restored[mode]["source_sha256"]
            and baseline[mode]["materialized"]==restored[mode]["materialized"] and baseline[mode]["proof_bytes"]==restored[mode]["proof_bytes"],
            "restored actual proof/verdict/publication byte identity differs")
    receipt(evidence/"dual-proof-mutations.json",dict(labels,provider=provider,results=result,equivalent_count=2,restored_exact=True))

def main():
    global FAILURE_EVIDENCE
    parser=argparse.ArgumentParser()
    parser.add_argument("part",choices=("verify","positive","mutations"))
    parser.add_argument("provider",nargs="?",choices=("isolated","system"))
    parser.add_argument("evidence",nargs="?",type=Path)
    args=parser.parse_args()
    if args.part!="verify":
        mark_stage("evidence-directory")
        require(args.provider is not None and args.evidence is not None,"missing hosted scope")
        require(os.environ.get("GITHUB_ACTIONS")=="true","hosted only")
        root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        evidence=args.evidence.resolve()
        require(evidence==root/("fang-session-store-"+args.provider+"-"+args.part)
            and not args.evidence.is_symlink(),"wrong exact hosted evidence directory")
        evidence.mkdir(parents=True,exist_ok=False)
        FAILURE_EVIDENCE=evidence
    mark_stage("identity")
    labels=identity()
    mark_stage("tracked")
    rows=tracked()
    if args.part=="verify":
        print("exact committed source and reviewed dependency roster verified",flush=True);return
    with tempfile.TemporaryDirectory(prefix="fang-session-store-source-") as raw:
        mark_stage("snapshot")
        location=Path(raw);work=snapshot(location,rows);ci=work/"ci"
        siblings=work.parent
        for source,role in ((ci/"check_graph.py","store-graph"),(ci/"check_logs.py","store-logs"),
            (ci/"materialize.py","store-material"),(ci/"check_negative.py","store-negative"),
            (work/"tests"/"independent.py","store-oracle"),
            (siblings/"fang-session"/"ci"/"check_graph.py","lifecycle-graph"),
            (siblings/"fang-session"/"ci"/"pins.py","lifecycle-pins"),
            (siblings/"fang-session"/"ci"/"materialize.py","lifecycle-material"),
            (siblings/"fang-api-auth"/"ci"/"check_verdict.py","api-ledger")):
            SOURCE_ROLES[str(source.resolve())]=role
        mark_stage("load-graph")
        graph=load("store_graph",ci/"check_graph.py")
        mark_stage("load-logs")
        logs=load("store_logs",ci/"check_logs.py")
        mark_stage("load-material")
        material=load("store_material",ci/"materialize.py")
        mark_stage("load-negative")
        diagnostic=load("store_negative",ci/"check_negative.py")
        mark_stage("load-oracle")
        oracle=load("store_oracle",work/"tests"/"independent.py")
        mark_stage("policy-manifest")
        pristine=(work/POLICY).read_text(encoding="utf-8");manifest=json.loads((ci/"proof-mutations.json").read_text())
        mark_stage("version-controls")
        version_count=version_controls();reporter_count=reporter_controls()
        mark_stage("aquery-controls")
        aquery_count=aquery_controls(logs)
        mark_stage("prerequisite-diagnostic-controls")
        prerequisite_count=graph.prerequisite_diagnostic_controls()
        prerequisite_report_count=prerequisite_reporter_controls(graph)
        require(prerequisite_count==12 and prerequisite_report_count==34,"wrong exact prerequisite diagnostic control inventory")
        hidden_counts={name:diagnostic.hidden_fixture_controls(name,
            (work/"consumer"/"negative"/(name+".rt")).read_text(encoding="utf-8"))
            for name in ("forge_issue","forge_observation")}
        require(hidden_counts=={"forge_issue":19,"forge_observation":19},"wrong hidden-field diagnostic control inventory")
        borrow_count=diagnostic.borrow_fixture_controls((work/"consumer"/"negative"/"borrow_escape.rt").read_text(encoding="utf-8"))
        require(borrow_count==24,"wrong exact borrowed lifetime diagnostic control inventory")
        mark_stage("native-version")
        native_version=prepare(work)
        mark_stage("consumer-version")
        consumer_version=prepare(work/"consumer")
        try:
            mark_stage("source-receipt")
            exact=snapshot_sha(location,rows)
            receipt(evidence/"source-association.json",dict(labels,provider=args.provider,part=args.part,snapshot_sha256=exact,rattle=RATTLE,bazel="9.3.1",tracked_rows=len(rows),selected_dependencies=63,
                bazel_version_shapes={"native":native_version,"consumer":consumer_version},
                bazel_version_controls=version_count,failure_report_controls=reporter_count,aquery_stream_controls=aquery_count,
                prerequisite_diagnostic_controls=prerequisite_count,prerequisite_reporter_controls=prerequisite_report_count,
                hidden_field_synthetic_controls=hidden_counts,borrow_synthetic_controls=borrow_count))
            baseline=positive(work,args.provider,"baseline",evidence,graph,logs,material,oracle,labels,exact,controls=args.part=="positive")
            if args.part=="positive":
                negatives(work,args.provider,graph,logs,diagnostic,evidence,labels)
                mark_stage("restored-source")
                require(snapshot_sha(location,rows)==exact,"negative counterpart source snapshot not restored")
            else:
                mutations(work,location,rows,args.provider,manifest,baseline,pristine,evidence,labels,graph,logs,material,oracle)
        finally:
            (work/POLICY).write_text(pristine,encoding="utf-8")
            for directory in (work/"consumer",work):
                subprocess.run(["bazel","shutdown"],cwd=directory,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False,timeout=60)

if __name__=="__main__":
    try:
        main()
    except Exception as error:
        report_failure(error)
        raise SystemExit("session-store hosted assurance refused; inspect sanitized stage evidence") from None
