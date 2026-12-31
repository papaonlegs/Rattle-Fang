"""Hosted exact conditional role admission, not proof of provider code.

The pinned generic lifecycle graph primitives and logic/standard inventory are
shared read-only with the reviewed dependency. A changed helper is new review.
"""
import copy
import hashlib
import importlib.util
import json
import heapq
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
SIBLING = HERE.parent.parent / "fang-session" / "ci"
PINS = {
    "check_graph.py": "5c554180d4810b3bd971cc6b5093ebb1bbc3dd0cc90651fa6244283d7a375fe2",
    "pins.py": "b6af4fc495078ec86182aa0f172c0f8ef4f151e10c73c27e9905c5796733a679",
}
def require(ok, message):
    if not ok:
        raise AssertionError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def exact_module(name, file, wanted):
    require(file.is_file() and not file.is_symlink() and sha(file.read_bytes()) == wanted, "changed reviewed checker dependency")
    spec = importlib.util.spec_from_file_location(name, file)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

for path, wanted in PINS.items():
    require(sha((SIBLING/path).read_bytes()) == wanted and not (SIBLING/path).is_symlink(), "changed lifecycle graph helper")
base = exact_module("store_lifecycle_graph", SIBLING/"check_graph.py", PINS["check_graph.py"])
Graph, STD, RATTLE, pairs, selectors = base.Graph, base.STD, base.RATTLE, base.pairs, base.selectors
MALLOC = base.MALLOC
AXIOMS = tuple("fang_tls_openssl::ffi::"+name for name in (
    "fang_crypto_hmac_sha256", "fang_crypto_random_fill", "fang_crypto_constant_time_eq", "fang_crypto_cleanse",
    "fang_tls_open", "fang_tls_read", "fang_tls_write", "fang_tls_close", "fang_crypto_sha256", "fang_crypto_pbkdf2_sha256"))
ROOT = "fang_session_store"
NATIVE = ("session_store_test_harness", "session_store_test_io_harness")
CONSUMER = ("session_store_fixture",)
TARGETS = {"native": NATIVE, "consumer": CONSUMER}
STORE_DEPS = ("core", "fang_session", "fang_api_auth", "fang_postgres", "fang_tls_openssl", "std")
CONSUMER_DEPS = ("core", ROOT, "fang_session", "fang_api_auth", "fang_postgres", "std")
DEPENDENCIES = {
    "fang_session": (("core","std"), ("lib","policy","tests"), (), ("Lib",), False),
    "fang_tls_openssl": (("core","std"), ("crypto","ffi","lib"), (), (), False),
    "fang_crypto": (("core","fang_tls_openssl","std"), ("lib","policy"), (), ("Lib",), False),
    "fang_api_auth": (("core","fang_crypto","fang_tls_openssl","std"), ("lib","policy","tests"), ("Lib",), ("Lib",), False),
    "fang_postgres": (("core","std"), ("accounting","connection","dml","lib","pool","protocol","slots","transaction","wire"),
                      ("Lib",), ("Invariants","Lib"), True),
}
TEST_NAMES = tuple("fang_session_store::tests::"+name for name in (
    "signed_bounds_and_scope","time_and_epoch_boundaries","typed_digest_parameter_projection",
    "issue_rechecks_scoped_observations_and_v7_limits","issue_refuses_unsigned_only_expiry_and_wrong_ack",
    "exact_row_and_empty_projection","projection_refuses_wrong_shape_and_signed_values",
    "projection_refuses_cross_scope_profile_key_and_digest","eligibility_bound_scope_epoch_and_floor",
    "cleanup_is_bounded_prospective_and_requires_exact_count","commit_shape_is_not_an_authoritative_receipt"))
NEGATIVES = ("raw_cli","raw_api","cross_api","cross_cli","raw_bytes","forge_issue","borrow_escape","forge_observation")

class ImageArgumentRefusal(AssertionError):
    def __init__(self,reason,shape):
        super().__init__(reason)
        self.image_argument_shape=shape

def image_arguments(argv,root,target):
    # rules_rust 0.74.0 rust/private/rustc.bzl d447c973..., lines
    # 1197-1200, emits the selected crate root, --crate-name= and
    # --crate-type= as consecutive Rustc arguments. It does not emit
    # the separated Rattle compiler flag spelling.
    crate="--crate-name="+target+"_image"
    kind="--crate-type=bin"
    roles={NATIVE[0]:"native-plain",NATIVE[1]:"native-io",CONSUMER[0]:"consumer"}
    require(target in roles,"wrong selected Rust image role")
    def count(value):
        return min(argv.count(value),10000)
    def other(prefix,expected):
        return min(sum(word.startswith(prefix) and word not in (prefix,expected)
            for word in argv),10000)
    shape={"target_role":roles[target],"root_count":count(root),
        "name_exact_count":count(crate),"name_separated_count":count("--crate-name"),
        "name_other_count":other("--crate-name",crate),
        "type_exact_count":count(kind),"type_separated_count":count("--crate-type"),
        "type_other_count":other("--crate-type",kind),
        "root_name_type_order":root in argv and argv[argv.index(root)+1:argv.index(root)+3]==[crate,kind]}
    if shape["root_count"]!=1:
        raise ImageArgumentRefusal("wrong selected Rust image root argument",shape)
    if (shape["name_exact_count"],shape["name_separated_count"],shape["name_other_count"])!=(1,0,0):
        raise ImageArgumentRefusal("wrong selected Rust image crate name",shape)
    if (shape["type_exact_count"],shape["type_separated_count"],shape["type_other_count"])!=(1,0,0):
        raise ImageArgumentRefusal("wrong selected Rust image crate type",shape)
    if not shape["root_name_type_order"]:
        raise ImageArgumentRefusal("wrong selected Rust image argument ordering",shape)
    return shape

# Diagnostic-only bounded receipt for the opaque transitive image closure.
# Bazel 9.3.1 Actions.canBeShared defines equivalence of actions, but aquery
# does not identify a shareable/alias flag or the ordered mandatory inputs.
# Never infer permission to accept a competing producer from these counts.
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
PREREQUISITE_ACTION_FIELDS=frozenset(("targetId","aspectDescriptorIds","actionKey","mnemonic",
    "configurationId","arguments","environmentVariables","inputDepSetIds","outputIds",
    "discoversInputs","executionInfo","paramFiles","primaryOutputId","executionPlatform",
    "templateContent","substitutions","fileContents","unresolvedSymlinkTarget","isExecutable"))
PREREQUISITE_TARGET_ROLES={NATIVE[0]:"native-plain",NATIVE[1]:"native-io",CONSUMER[0]:"consumer"}

class ImagePrerequisiteRefusal(AssertionError):
    def __init__(self,reason,shape,related):
        super().__init__(reason)
        self.image_prerequisite_shape=shape
        self.image_related_prerequisite_shape=related

def prerequisite_repo_role(repo):
    selected={"rattle+":"rattle","fang_session_store+":"fang-session-store",
        "fang_session+":"fang-session","fang_api_auth+":"fang-api-auth",
        "fang_postgres+":"fang-postgres","fang_crypto+":"fang-crypto",
        "fang_tls_openssl+":"fang-tls-openssl","fang_openssl_backend+":"fang-openssl-backend"}
    if repo in selected:
        return selected[repo]
    if repo=="rules_rust" or repo=="rules_rust+":
        return "rules-rust"
    if repo.startswith(("rules_rust++","rust_toolchain","rust_","rust+")):
        return "rust-toolchain"
    if repo.startswith(("bazel_tools","local_config_cc","rules_cc","platforms","rules_shell","llvm")):
        return "bazel-tool"
    return "other-external"

def prerequisite_path_role(path):
    relative=re.sub(r"^bazel-out/[^/]+/(?:bin|genfiles)/","",path)
    if relative.startswith("external/") and "/" in relative.removeprefix("external/"):
        return prerequisite_repo_role(relative.split("/")[1])
    if relative.startswith("bazel-out/"):
        return "other"
    return "local"

def prerequisite_owner_role(owner):
    if owner.startswith("@") and "//" in owner:
        return prerequisite_repo_role(owner.lstrip("@").split("//",1)[0])
    if owner.startswith("//"):
        return "local"
    return "other"

def prerequisite_suffix(path):
    leaf=path.rsplit("/",1)[-1]
    if leaf.endswith((".params",".param",".rsp")):
        return "params"
    if ".runfiles/" in path or leaf.endswith(".runfiles"):
        return "runfiles"
    if leaf in ("MANIFEST","_repo_mapping") or leaf.endswith(("_manifest",".manifest")):
        return "manifest"
    if leaf.endswith(".rlib"):
        return "rust-archive"
    if leaf.endswith(".rmeta"):
        return "rust-metadata"
    if leaf.endswith(".a"):
        return "archive"
    if re.search(r"\.so(?:\.[0-9]+)*$",leaf):
        return "shared-library"
    for suffix,role in ((".o","object"),(".rs","rust-source"),(".d","dependency"),
                         (".json","json"),(".txt","text"),(".sh","shell")):
        if leaf.endswith(suffix):
            return role
    return "other"

def prerequisite_row(g,ident,producers,limit):
    makers=producers[:limit]
    count=lambda values: min(len(values),10000)
    def distinct(values):
        # Equality classes only; never export the values or their digests.
        return count({json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True)
            for x in values})
    def field(name,default=None):
        return [a.get(name,default) for a in makers]
    def categories(values,allowed):
        result={}
        for value in values:
            key=value if type(value) is str and value in allowed else "other"
            result[key]=result.get(key,0)+1
        return result
    def pairs_without_order(rows):
        return [sorted((json.dumps(x,sort_keys=True,separators=(",",":")) for x in a))
            for a in rows if type(a) is list]
    owners,inputs,input_paths,outputs,output_paths,primary,resolved=[],[],[],[],[],[],[]
    missing_owner=invalid_output=duplicate_output=repeated_current=missing_primary=tree_inputs=self_inputs=0
    for a in makers:
        try:
            owners.append(g.owner(a))
        except (AssertionError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError):
            missing_owner+=1
        actual_inputs=None
        try:
            ids=g.inputs(a)
            actual_inputs=ids
            inputs.append(sorted(ids))
            input_paths.append(sorted((g.paths[i],g.kinds[i]) for i in ids))
            tree_inputs+=int(any(g.kinds[i] for i in ids))
        except (AssertionError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError):
            pass
        try:
            ids=[int(i) for i in a.get("outputIds",[])]
            paths=[(g.paths[i],g.kinds[i]) for i in ids]
            outputs.append(ids);output_paths.append(paths)
            duplicate_output+=int(len(ids)!=len(set(ids)))
            self_inputs+=int(actual_inputs is not None and bool(actual_inputs.intersection(ids)))
            repeated_current+=int(ids.count(ident)!=1)
            p=int(a["primaryOutputId"])
            if p in ids:
                primary.append(p)
            else:
                missing_primary+=1
        except (AssertionError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError):
            invalid_output+=1
        try:
            resolved.append(g.args(a))
        except (AssertionError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError):
            pass
    keys=field("actionKey","")
    key32=sum(type(k) is str and re.fullmatch(r"[a-f0-9]{32}",k) is not None for k in keys)
    key64=sum(type(k) is str and re.fullmatch(r"[a-f0-9]{64}",k) is not None for k in keys)
    keymissing=sum(k=="" or k is None for k in keys)
    env,execution=field("environmentVariables",[]),field("executionInfo",[])
    return {"artifact_role":prerequisite_path_role(g.paths[ident]),
        "artifact_kind":"tree" if g.kinds[ident] else "file",
        "artifact_suffix":prerequisite_suffix(g.paths[ident]),
        "maker_count":count(producers),"inspected_makers":count(makers),
        "artifact_path_ids":count(g.ids[g.paths[ident]]),
        "distinct_action_rows":distinct(makers),
        "distinct_owner_ids":distinct(field("targetId")),"distinct_owner_labels":distinct(owners),
        "distinct_action_keys":distinct([k for k in keys if k not in ("",None)]),
        "key_missing_rows":keymissing,"key_hex32_rows":key32,"key_hex64_rows":key64,
        "key_other_rows":len(makers)-keymissing-key32-key64,
        "distinct_configurations":distinct(field("configurationId")),
        "distinct_execution_platforms":distinct(field("executionPlatform","")),
        "distinct_aspect_descriptors":distinct(field("aspectDescriptorIds",[])),
        "distinct_input_dep_sets":distinct(field("inputDepSetIds",[])),
        "valid_input_rows":len(inputs),"distinct_input_ids":distinct(inputs),
        "distinct_input_paths_kinds":distinct(input_paths),
        "valid_output_rows":len(outputs),"distinct_output_ids":distinct(outputs),"distinct_output_paths_kinds":distinct(output_paths),
        "distinct_primary_outputs":distinct(primary),
        "distinct_raw_argv":distinct(field("arguments",[])),
        "distinct_param_files":distinct(field("paramFiles",[])),
        "valid_resolved_argv_rows":len(resolved),"distinct_resolved_argv":distinct(resolved),
        "distinct_environment_rows":distinct(env),
        "distinct_environment_values":distinct(pairs_without_order(env)),
        "distinct_execution_info_rows":distinct(execution),
        "distinct_execution_info_values":distinct(pairs_without_order(execution)),
        "duplicate_output_rows":duplicate_output,"repeated_current_output_rows":repeated_current,
        "missing_primary_rows":missing_primary+invalid_output,"tree_input_rows":tree_inputs,
        "self_input_rows":self_inputs,"input_discovery_rows":sum(a.get("discoversInputs") is True for a in makers),
        "invalid_owner_rows":missing_owner,
        "unknown_action_fields_rows":sum(bool(set(a)-PREREQUISITE_ACTION_FIELDS) for a in makers),
        "owner_roles":categories([prerequisite_owner_role(x) for x in owners]+["other"]*missing_owner,
                                   PREREQUISITE_ROLES),
        "mnemonics":categories(field("mnemonic"),PREREQUISITE_MNEMONICS)}

def prerequisite_conflicts(g,roots,target,limits=(20000,64,64)):
    # Follow every reachable alternative only to explain the refusal.
    # This never selects a producer and cannot grant graph admission.
    visits,groups_limit,makers_limit=limits
    require(1<=visits<=20000 and 1<=groups_limit<=64 and 1<=makers_limit<=64
        and target in PREREQUISITE_TARGET_ROLES,"invalid prerequisite diagnostic scope")
    visited=set();pending=set(roots);queue=list(pending);heapq.heapify(queue)
    groups={};total=invalid=0;truncated=False
    while queue and len(visited)<visits:
        ident=heapq.heappop(queue);pending.remove(ident)
        if ident in visited:
            continue
        visited.add(ident)
        makers=g.makers.get(ident,[])
        if len(makers)>1:
            total+=1
            shape=prerequisite_row(g,ident,makers,makers_limit)
            key=json.dumps(shape,sort_keys=True,separators=(",",":"))
            if key in groups:
                groups[key]["occurrences"]+=1
            elif len(groups)<groups_limit:
                groups[key]=dict(shape,occurrences=1)
            else:
                truncated=True
        if len(makers)>makers_limit:
            truncated=True
        for maker in makers[:makers_limit]:
            try:
                added=g.inputs(maker)-visited-pending
                for item in added:
                    heapq.heappush(queue,item)
                pending.update(added)
            except (AssertionError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError):
                invalid=min(invalid+1,20000)
    return {"target_role":PREREQUISITE_TARGET_ROLES[target],"visited_count":len(visited),
        "conflicting_artifact_count":total,"invalid_traversal_rows":invalid,
        "truncated":bool(queue) or truncated,"groups":[groups[k] for k in sorted(groups)]}

def related_prerequisite_shape(g,directory,mode,target):
    # Diagnostic association only: the other selected image may not yet have
    # passed the exact owner/import/shim checks in Checker.image.
    candidates=[name for name in TARGETS[mode] if name!=target]
    if not candidates:
        return None
    require(len(candidates)==1,"wrong related selected image inventory")
    name=candidates[0]
    try:
        i=g.id(directory+"/"+name+"_image")
        makers=g.makers.get(i,[])
        require(len(makers)==1 and g.owner(makers[0])=="//:"+name+"_image"
            and makers[0].get("mnemonic")=="Rustc" and not g.kinds[i],
            "unavailable related selected image")
        return prerequisite_conflicts(g,g.inputs(makers[0]),name)
    except (AssertionError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError):
        return {"target_role":PREREQUISITE_TARGET_ROLES[name],"unavailable":True}

def prerequisite_diagnostic_controls():
    # Finite shape-only controls, never synthetic proof/graph acceptance.
    secret="SYNTHETIC_PRIVATE_PATH_VALUE_LOG_CANARY"
    labels=("bazel-out/k8-fastbuild/bin/external/rules_rust++rust+tools/first.params",
        "bazel-out/k8-fastbuild/bin/external/rules_rust++rust+tools/second.rlib",
        "external/rules_rust+/source.rs","external/"+secret+"/source",
        "bazel-out/k8-fastbuild/bin/another.rlib")
    a={"targetId":1,"mnemonic":"FileWrite","actionKey":"a"*64,"configurationId":1,
        "outputIds":[1],"primaryOutputId":1,"inputDepSetIds":[1]}
    b={"targetId":1,"mnemonic":"Rustc","actionKey":"b"*64,"configurationId":1,
        "outputIds":[2],"primaryOutputId":2,"inputDepSetIds":[2],"arguments":["compiler",secret],
        "environmentVariables":[{"key":"X","value":secret}]}
    c=dict(b,targetId=2,mnemonic=secret,actionKey="c"*64,configurationId=2,
        inputDepSetIds=[3],arguments=["different"],environmentVariables=[])
    raw={"artifacts":[{"id":i+1,"pathFragmentId":i+1,"isTreeArtifact":i==3} for i in range(len(labels))],
        "pathFragments":[{"id":i+1,"label":p} for i,p in enumerate(labels)],
        "targets":[{"id":1,"label":"@@rules_rust+//:tools"},{"id":2,"label":"@@"+secret+"//:tools"}],
        "depSetOfFiles":[{"id":1,"directArtifactIds":[2]},{"id":2,"directArtifactIds":[3]},
            {"id":3,"directArtifactIds":[4]}],"actions":[a,copy.deepcopy(a),b,c]}
    def observed(value=raw,limits=(20000,64,64)):
        result=prerequisite_conflicts(Graph(value),{1},NATIVE[0],limits)
        require(secret not in json.dumps(result),"private prerequisite diagnostic canary")
        return result
    def select(shape,suffix):
        rows=[x for x in shape["groups"] if x["artifact_suffix"]==suffix]
        require(len(rows)==1,"wrong diagnostic fixture role count")
        return rows[0]
    shape=observed();first=select(shape,"params");second=select(shape,"rust-archive")
    require(shape["visited_count"]==4 and shape["conflicting_artifact_count"]==2
        and shape["invalid_traversal_rows"]==0 and not shape["truncated"]
        and first["maker_count"]==2 and first["inspected_makers"]==2
        and first["distinct_action_rows"]==first["distinct_action_keys"]==first["distinct_input_ids"]==1
        and first["key_hex64_rows"]==2 and first["duplicate_output_rows"]==0
        and first["artifact_role"]=="rust-toolchain" and first["artifact_kind"]=="file"
        and first["owner_roles"]=={"rules-rust":2} and first["mnemonics"]=={"FileWrite":2},
        "wrong exact duplicate-row diagnostic")
    require(second["maker_count"]==2 and second["distinct_action_rows"]==2
        and second["distinct_action_keys"]==2 and second["distinct_owner_labels"]==2
        and second["distinct_input_ids"]==second["distinct_input_paths_kinds"]==2
        and second["distinct_output_ids"]==second["distinct_output_paths_kinds"]==1
        and second["distinct_raw_argv"]==second["distinct_environment_values"]==2
        and second["tree_input_rows"]==1 and second["owner_roles"]=={"rules-rust":1,"other-external":1}
        and second["mnemonics"]=={"Rustc":1,"other":1},"wrong conflicting-row diagnostic")
    reversed_graph=copy.deepcopy(raw)
    for field in ("artifacts","pathFragments","targets","depSetOfFiles","actions"):
        reversed_graph[field].reverse()
    require(observed(reversed_graph)==shape,"diagnostic row-order equivalence changed")
    duplicated=copy.deepcopy(raw);duplicated["actions"][0]["outputIds"]=[1,1]
    result=select(observed(duplicated),"params")
    require(result["maker_count"]==3 and result["distinct_action_rows"]==2
        and result["duplicate_output_rows"]==result["repeated_current_output_rows"]==2,
        "wrong repeated output diagnostic")
    invalid=copy.deepcopy(raw);invalid["actions"][3]["inputDepSetIds"]=[999]
    invalid["actions"][3]["arguments"]=["@unresolved"]
    result=observed(invalid);row=select(result,"rust-archive")
    require(result["invalid_traversal_rows"]==1 and row["valid_input_rows"]==1
        and row["valid_resolved_argv_rows"]==1,"wrong invalid input/argument diagnostic")
    self_input=copy.deepcopy(raw);self_input["depSetOfFiles"][1]["directArtifactIds"]=[2,3]
    require(select(observed(self_input),"rust-archive")["self_input_rows"]==1,
        "wrong self-input diagnostic")
    for limits,conflicts,groups,visited in (((1,64,64),1,1,1),((20000,1,64),2,1,4),
            ((20000,64,1),2,2,3)):
        result=observed(limits=limits)
        require(result["truncated"] and result["conflicting_artifact_count"]==conflicts
            and len(result["groups"])==groups and result["visited_count"]==visited,
            "wrong bounded prerequisite diagnostic")
    # An unvisited related image is not silently described as checked.
    missing=related_prerequisite_shape(Graph(raw),"bazel-out/k8-fastbuild/bin","native",NATIVE[0])
    require(missing=={"target_role":"native-io","unavailable":True}
        and related_prerequisite_shape(Graph(raw),"bazel-out/k8-fastbuild/bin","consumer",CONSUMER[0]) is None,
        "wrong unavailable/absent related image diagnostic")
    # A configured sibling Rustc image can be scanned only descriptively.
    related=copy.deepcopy(raw)
    related["pathFragments"].append({"id":6,"label":"bazel-out/k8-fastbuild/bin/"+NATIVE[1]+"_image"})
    related["artifacts"].append({"id":6,"pathFragmentId":6})
    related["targets"].append({"id":3,"label":"//:"+NATIVE[1]+"_image"})
    related["depSetOfFiles"].append({"id":4,"directArtifactIds":[1]})
    related["actions"].append({"targetId":3,"mnemonic":"Rustc","outputIds":[6],"inputDepSetIds":[4]})
    actual=related_prerequisite_shape(Graph(related),"bazel-out/k8-fastbuild/bin","native",NATIVE[0])
    require(actual==dict(shape,target_role="native-io") and secret not in json.dumps(actual),
        "wrong related configured image diagnostic")
    related["depSetOfFiles"][-1]["directArtifactIds"]=[3]
    actual=related_prerequisite_shape(Graph(related),"bazel-out/k8-fastbuild/bin","native",NATIVE[0])
    require(actual=={"target_role":"native-io","visited_count":1,"conflicting_artifact_count":0,
        "invalid_traversal_rows":0,"truncated":False,"groups":[]},"wrong no-conflict related image diagnostic")
    return 12

# The only repeated action representation admitted in an unselected
# transitive image closure. Observed V10 on both native images and both
# providers: two identical rows for each of 60 ordinary sysroot Symlinks.
# rules_rust 0.74.0 repository_utils.bzl lines 54-62 and 298-307
# overlap the rustc_lib and rust_std globs for .rmeta and *.so* files;
# toolchain.bzl lines 133-168, 238-242, 314-318 creates the same file
# alias from those same original files. No proof/runtime selected
# producer may use this exception.
RUST_SYSROOT_REPO="rules_rust++rust+rust_linux_x86_64__x86_64-unknown-linux-gnu__nightly_tools"
RUST_SYSROOT_OWNER="@@" + RUST_SYSROOT_REPO + "//:rust_toolchain"
RUST_SYSROOT_LIB="lib/rustlib/x86_64-unknown-linux-gnu/lib/"
RUST_SYSROOT_PAIR_LIMITS={"rust-metadata":54,"shared-library":4,"other":2}
RUST_SYSROOT_OUTPUT=re.compile(r"bazel-out/([A-Za-z0-9._+-]{1,128})/bin/external/"
    +re.escape(RUST_SYSROOT_REPO)+r"/rust_toolchain/"+re.escape(RUST_SYSROOT_LIB)
    +r"([A-Za-z0-9_+-][A-Za-z0-9._+-]{0,255})")
RUST_SYSROOT_PLATFORM=re.compile(r"(?:@@?[A-Za-z0-9._+~-]+)?//[A-Za-z0-9._+/-]*:[A-Za-z0-9._+/-]+")

def exact_numeric_id(value):
    if type(value) is int:
        number=value
    elif type(value) is str and re.fullmatch(r"[1-9][0-9]{0,9}",value):
        number=int(value)
    else:
        raise AssertionError("malformed numeric toolchain symlink identity")
    require(1<=number<=4294967295,"malformed numeric toolchain symlink identity")
    return number

def exact_id_list(value):
    require(type(value) is list,"malformed ordered toolchain symlink identities")
    return [exact_numeric_id(i) for i in value]

def exact_graph_row(value,field,ident,reason):
    rows=value.get(field,[])
    require(type(rows) is list and all(type(row) is dict for row in rows),reason)
    matches=[row for row in rows if exact_numeric_id(row.get("id"))==ident]
    require(len(matches)==1,reason)
    return matches[0]

def exact_toolchain_artifact_path(g,value,ident,expected):
    # The shared legacy Graph indexes IDs through int(). That is not
    # sufficient evidence to admit a duplicate representation: validate
    # the exact raw rows for the selected artifacts and their path chains.
    # Cache only the inherited lookup indexes for this immutable Graph.
    # Every selected row is independently checked below; unrelated graph
    # admission and the existing selected-producer checks stay unchanged.
    if not hasattr(g,"store_toolchain_path_rows"):
        g.store_toolchain_path_rows=(base.indexed(value["artifacts"]),
                                     base.indexed(value["pathFragments"]))
    artifacts,fragments=g.store_toolchain_path_rows
    row=artifacts[ident]
    require(exact_numeric_id(row.get("id"))==ident
        and {"id","pathFragmentId"}<=set(row)<={"id","pathFragmentId","isTreeArtifact"}
        and row.get("isTreeArtifact",False) is False,
        "wrong exact toolchain symlink artifact record")
    number=exact_numeric_id(row.get("pathFragmentId"))
    seen=set()
    # Bazel 9.3.1 KnownPathFragments emits a single basename in each
    # PathFragment and omits the parent at the root of the relative path.
    for label in reversed(expected.split("/")):
        require(number in fragments and number not in seen,
            "wrong exact toolchain symlink path fragment")
        seen.add(number)
        fragment=fragments[number]
        require(exact_numeric_id(fragment.get("id"))==number
            and {"id","label"}<=set(fragment)<={"id","label","parentId"}
            and type(fragment.get("label")) is str and fragment["label"]==label,
            "wrong exact toolchain symlink path fragment")
        parent=fragment.get("parentId",0)
        if (type(parent) is int and parent==0) or (type(parent) is str and parent=="0"):
            number=0
        else:
            number=exact_numeric_id(parent)
    require(number==0 and g.paths[ident]==expected,
        "wrong exact toolchain symlink path fragment")

def safe_toolchain_properties(value):
    return (type(value) is list and len(value)<=256
        and all(type(row) is dict and set(row)=={"key","value"}
            and type(row["key"]) is str and re.fullmatch(r"[A-Za-z0-9_.+:-]{1,128}",row["key"])
            and type(row["value"]) is str and len(row["value"])<=1024
            and not any(ord(ch)<32 or 127<=ord(ch)<=159 or ch in ("\u2028","\u2029") for ch in row["value"])
            for row in value)
        and len({row["key"] for row in value})==len(value))

def exact_toolchain_symlink_pair(g,value,ident,makers):
    require(len(makers)==2 and makers[0] is not makers[1],"wrong repeated toolchain symlink row count")
    a,b=makers
    require(type(a) is dict and type(b) is dict and
        json.dumps(a,sort_keys=True,separators=(",",":"),ensure_ascii=True)==
        json.dumps(b,sort_keys=True,separators=(",",":"),ensure_ascii=True),
        "different toolchain symlink action rows")
    require(not set(a)-PREREQUISITE_ACTION_FIELDS,"unknown toolchain symlink action field")
    require(a.get("mnemonic")=="Symlink","wrong toolchain symlink mnemonic")
    require(type(a.get("actionKey")) is str and re.fullmatch(r"[a-f0-9]{64}",a["actionKey"]),
        "wrong toolchain symlink action key")
    require(g.owner(a)==RUST_SYSROOT_OWNER,"wrong exact toolchain symlink owner")
    owner=exact_graph_row(value,"targets",exact_numeric_id(a.get("targetId")),"wrong exact toolchain symlink target")
    require(owner.get("label") in (RUST_SYSROOT_OWNER,RUST_SYSROOT_OWNER[1:])
        and set(owner)<={"id","label","ruleClassId"},"wrong exact toolchain symlink target")
    rule=exact_graph_row(value,"ruleClasses",exact_numeric_id(owner.get("ruleClassId")),
        "wrong exact toolchain symlink rule class")
    require(set(rule)=={"id","name"} and rule.get("name")=="rust_toolchain",
        "wrong exact toolchain symlink rule class")
    path=g.paths[ident]
    match=RUST_SYSROOT_OUTPUT.fullmatch(path)
    require(match is not None and (match[2].endswith(".rmeta") or ".so" in match[2])
        and g.ids.get(path)==[ident] and not g.kinds[ident],
        "wrong exact toolchain symlink output path or kind")
    exact_toolchain_artifact_path(g,value,ident,path)
    # Bazel 9.3.1 KnownConfigurations binds this ID to getMnemonic();
    # OutputDirectories builds its bin root with the very same mnemonic.
    config=exact_graph_row(value,"configuration",exact_numeric_id(a.get("configurationId")),
        "wrong exact toolchain symlink configuration")
    require(set(config)<={"id","mnemonic","checksum","platformName","isTool","fragments","fragmentOptions"}
        and config.get("fragments",[])==[] and config.get("fragmentOptions",[])==[]
        and config.get("mnemonic")==match[1]
        and type(config.get("checksum")) is str and re.fullmatch(r"[a-f0-9]{64}",config["checksum"])
        and type(config.get("platformName")) is str and re.fullmatch(r"[A-Za-z0-9._+-]{1,128}",config["platformName"])
        and type(config.get("isTool",False)) is bool,"wrong exact toolchain symlink configuration")
    platform=a.get("executionPlatform","")
    require(type(platform) is str and (platform=="" or
        (len(platform)<=512 and RUST_SYSROOT_PLATFORM.fullmatch(platform)
         and ".." not in platform.replace(":","/").split("/"))),
        "wrong toolchain symlink execution platform")
    # Starlark target_file uses the nonexecuting SymlinkAction; it is not
    # a CommandAction, does not discover inputs, and has no path-target
    # symlink, template, parameter file or file contents. Execution
    # requirements, when present from the actual owner, must be valid,
    # ordered exactly alike in both complete rows.
    require(all(a.get(key,[])==[] for key in ("arguments","paramFiles","environmentVariables",
        "aspectDescriptorIds","substitutions"))
        and all(a.get(key,"")=="" for key in ("unresolvedSymlinkTarget","templateContent","fileContents"))
        and a.get("discoversInputs",False) is False and a.get("isExecutable",False) is False
        and not g.args(a),"unexpected toolchain symlink executable payload")
    require(safe_toolchain_properties(a.get("executionInfo",[])),"wrong toolchain symlink execution properties")
    require(exact_id_list(a.get("outputIds"))==[ident] and exact_numeric_id(a.get("primaryOutputId"))==ident,
        "wrong exact toolchain symlink output family")
    expected_source="external/"+RUST_SYSROOT_REPO+"/"+RUST_SYSROOT_LIB+match[2]
    source_ids=g.ids.get(expected_source,[])
    require(len(source_ids)==1 and source_ids[0]!=ident and not g.kinds[source_ids[0]]
        and not g.makers.get(source_ids[0]),"wrong exact toolchain symlink source identity or kind")
    exact_toolchain_artifact_path(g,value,source_ids[0],expected_source)
    # SymlinkAction.java constructor: one stable-order input and one
    # output. KnownNestedSets emits that singleton original file leaf.
    depids=exact_id_list(a.get("inputDepSetIds"))
    require(len(depids)==1 and depids[0] in g.deps,"wrong exact toolchain symlink input set")
    dep=g.deps[depids[0]]
    require(exact_numeric_id(dep.get("id"))==depids[0]
        and {"id","directArtifactIds"}<=set(dep)<={"id","directArtifactIds","transitiveDepSetIds"}
        and exact_id_list(dep.get("directArtifactIds",[]))==source_ids
        and exact_id_list(dep.get("transitiveDepSetIds",[]))==[]
        and g.inputs(a)==set(source_ids),"wrong exact toolchain symlink input set")
    category=prerequisite_suffix(path)
    require(category in RUST_SYSROOT_PAIR_LIMITS,"wrong exact toolchain symlink file class")
    return a,category

class Checker(base.Checker):
    def __init__(self,value,mode):
        self.graph,self.mode,self.graph_value=Graph(value),mode,value
        g=self.graph
        roots=[p for p in g.paths.values() if p.endswith("/"+TARGETS[mode][0]+".verdict")
               and base.BUILD_PATH.fullmatch(p.rsplit("/",1)[0])]
        require(len(roots)==1,"missing configured conditional verdict root")
        self.directory=roots[0].rsplit("/",1)[0]
        self.compiler=self.directory+"/"+RATTLE+"/rattle"
        self.records,self.roles,self.logic,self.std_sources,self.images={},{},{},{},{}
        self.checked=set()

    def add(self,role,owner,folder,direct,names,specs=(),proofs=(),const_eval=False,tested=False,shared=False,standard=False):
        head=folder+"/" if folder else ""
        self.register(role,owner,folder,head+"src/lib.rt",direct,tuple(head+"src/"+n+".rt" for n in names),
            tuple(head+"proofs/"+n+".antt" for n in proofs),tested=tested,shared=shared,standard=standard)
        self.roles[role].update(specs=tuple(head+"specs/"+n+".antt" for n in specs),const_eval=const_eval)

    def dependencies(self,role):
        result=[]
        for name in self.roles[role]["direct"]:
            for item in (*self.dependencies(name),name):
                if item not in result:
                    result.append(item)
        return result

    def std_below(self,role):
        return [r for r in self.dependencies(role) if self.roles[r]["standard"]]

    def proof_opts(self,role,step,action,linked):
        r=self.roles[role]
        if r["standard"]:
            return super().proof_opts(role,step,action,linked)
        specs,proofs=list(r["specs"]),list(r["proofs"])
        def named(flag,paths,folder):
            return pairs(flag,[p.rsplit("/"+folder+"/",1)[-1].removeprefix(folder+"/")+"="+p for p in paths])
        paths,words=[],[]
        if step=="contracts":
            paths,words=specs,named("--antt",specs,"specs")
        elif step=="theorem":
            paths,words=proofs,named("--antt",proofs,"proofs")
            if not r["shared"] and not linked:
                if r["io"]:
                    words+=pairs("--if-io-tests",self.role_interfaces(role,False)[0])
                paths=paths+specs
                words+=named("--spec",specs,"specs")
        for path in paths:
            self.graph.source(path)
        return words,paths

    def proof_role(self,role,step,linked=False):
        g,r=self.graph,self.roles[role]
        suffix=".linked-theorem" if linked else "."+step
        sides=(".below",".records",".layouts",".cache") if step=="contracts" else (".cache",)
        a,i=self.own(role,suffix,"RattleTheorem" if linked else "Rattle"+step.title(),sides)
        output=g.paths[i]
        hashfile,checked,roots,logic_sources=self.logic[False]
        libs=self.std_below(role)
        selected=(libs if step=="contracts" else [])+([role] if r["standard"] else [])
        words=[self.compiler,step,"--crate-name",role.split(".")[0]]
        if selected:
            words+=["--library-crates",",".join(selected)]
        if r["tested"]:
            words+=["--tests"]
        words+=["--output",output,"--threads","12","--logic-hashes",hashfile,*pairs("--logic",roots),"--checked-logic",checked]
        if r["standard"] and role in base.pins.STD_DEPTH and step in ("contracts","theorem"):
            words+=["--max-type-depth",str(base.pins.STD_DEPTH[role])]
        inputs={self.compiler,hashfile,checked}|logic_sources
        if step=="typing":
            below=[self.out(x,".contracts") for x in self.dependencies(role)]
            theorem=self.out(role,".theorem")
            words+=pairs("--contracts",below)+[theorem]
            if r["standard"]:
                words.append("--sliced")
            inputs.update([theorem,*below,*(p+".layouts" for p in below)])
        else:
            sources=self.role_sources(role,a)
            rtis,rtcs=self.role_interfaces(role,r["const_eval"] or (r["standard"] and role in base.pins.STD_CONST_EVAL))
            own=step=="theorem" and (r["shared"] or linked)
            direct=list(dict.fromkeys(libs+list(r["direct"])+([role] if own else [])))
            paths=[self.out(x,".contracts") for x in direct]
            opts,antt=self.proof_opts(role,step,a,linked)
            words+=pairs("--interface",rtis)+pairs("--codegen-interface",rtcs)+pairs("--contracts",paths)+opts+["--untracked",r["root"]]
            inputs.update([*sources,*rtis,*rtcs,*paths,*antt,*(p+".below" for p in paths)])
            if own:
                inputs.add(self.out(role,".contracts.records"))
        g.exact(a,words,inputs,MALLOC)
        self.role_record(a,i)

    def register_roles(self):
        for role in STD:
            folder=RATTLE+"/library/"+role
            self.add(role,"@@rattle+//library/"+role+":"+role,folder,base.pins.STD_DIRECT[role],(),shared=True,standard=True)
        for role,(direct,sources,specs,proofs,const_eval) in DEPENDENCIES.items():
            folder="external/"+role+"+"
            for tested in (False,True):
                name=role+(".tests" if tested else "")
                self.add(name,"@@"+role+"+//:"+name,folder,direct,sources,specs,proofs,const_eval,tested=tested,shared=not tested)
        folder="" if self.mode=="native" else "external/"+ROOT+"+"
        owner="//:" if self.mode=="native" else "@@"+ROOT+"+//:"
        for tested in (False,True):
            role=ROOT+(".tests" if tested else "")
            self.add(role,owner+role,folder,STORE_DEPS,("lib","policy","postgres","tests"),proofs=("Lib",),tested=tested,shared=not tested)
        for target in TARGETS[self.mode]:
            io,target_native=target==NATIVE[1],target in NATIVE
            direct=("core",ROOT+".tests","std") if target_native else CONSUMER_DEPS
            root=RATTLE+"/bazel/harness/"+("with_io.rt" if io else "plain.rt") if target_native else "src/main.rt"
            sources=(root,RATTLE+"/bazel/harness/protocol.rt") if target_native else (root,)
            proofs=(RATTLE+"/bazel/harness/proofs/Lib.antt",) if io else ()
            for tested in (False,True):
                role=target+(".tests" if tested else ".crate")
                self.register(role,"//:"+role,"",root,direct,sources,proofs,tested=tested,shared=not tested,io=io)
                self.roles[role].update(specs=(),const_eval=False)

    def complete_roles(self):
        for role,r in self.roles.items():
            if r["tested"]:
                self.proof_role(role,"theorem")
                if role==ROOT+".tests" and self.mode=="native":
                    for part in ("interface","bodies","test-list"):
                        self.compile_role(role,part)
                    self.proof_role(role,"contracts")
                    self.proof_role(role,"theorem",linked=True)
            else:
                self.compile_role(role,"bodies")
                if not role.endswith(".crate"):
                    self.compile_role(role,"interface")
                self.proof_role(role,"contracts")
                self.proof_role(role,"theorem")
                if r["standard"]:
                    self.optional_role(role,".typing",lambda role=role:self.proof_role(role,"typing"))
                else:
                    self.proof_role(role,"typing")
        for role,r in self.roles.items():
            if r["standard"]:
                continue
            for suffix,fn in ((".rti",lambda role=role:self.compile_role(role,"interface")),
                (".rtb",lambda role=role:self.compile_role(role,"bodies")),
                (".test-list",lambda role=role:self.compile_role(role,"test-list")),
                (".contracts",lambda role=role:self.proof_role(role,"contracts")),
                (".theorem",lambda role=role:self.proof_role(role,"theorem")),
                (".linked-theorem",lambda role=role:self.proof_role(role,"theorem",linked=True)),
                (".typing",lambda role=role:self.proof_role(role,"typing"))):
                if self.out(role,suffix) not in self.checked:
                    self.optional_role(role,suffix,fn)

    def link_objects(self,target):
        g,role=self.graph,target+".crate"
        selected=self.dependencies(role)+[role]
        for name in selected:
            path=self.out(name,".rts")
            if path in self.checked:
                continue
            owner=self.roles[name]["owner"]
            if self.roles[name]["standard"]:
                rto=self.out(name,".rto")
                a,i=g.product(rto,owner,"RattleObject",[rto])
                actual=[self.out(name,".rtb"),*(self.out(x,".rtb") for x in self.dependencies(name))]
                g.exact(a,[self.compiler,"object","--crate-name",name,"--library-crates",name,"--threads","8","--output",rto,*actual,"-O3"],
                    [self.compiler,*actual],MALLOC)
                self.role_record(a,i)
                a,i=g.product(path,owner,"Symlink",[path])
                require(g.inputs(a)=={g.id(rto)} and not g.args(a) and not a.get("environmentVariables"),"wrong exact standard object alias")
                self.role_record(a,i)
            else:
                a,i=g.product(path,owner,"RattleObject",[path])
                words=[self.compiler,"object","--crate-name",name.split(".")[0]]
                if self.roles[name]["tested"]:
                    words.append("--tests")
                actual=[self.out(name,".rtb"),*(self.out(x,".rtg") for x in self.dependencies(name))]
                g.exact(a,words+["--threads","1","--output",path,*actual],[self.compiler,*actual],MALLOC)
                self.role_record(a,i)
            self.checked.add(path)
        imports=self.directory+"/"+target+".imports.o"
        a,i=g.product(imports,"//:"+target+".imports","RattleImports",[imports])
        objects=[self.out(x,".rts") for x in selected]
        g.exact(a,[self.compiler,"imports","--crate-name",target,"--threads","1","--output",imports,*objects],[self.compiler,*objects],MALLOC)
        self.role_record(a,i)
        return imports

    def image(self,target,imports):
        g=self.graph
        path=self.directory+"/"+target+"_image"
        iid=g.id(path)
        makers=g.makers.get(iid,[])
        require(len(makers)==1 and g.owner(makers[0])=="//:"+target+"_image" and makers[0]["mnemonic"]=="Rustc" and not g.kinds[iid],"wrong exact conditional image producer")
        a=makers[0]
        present=g.inputs(a)
        root=self.directory+"/"+target+"_image_root.rs"
        writer,rid=g.product(root,"//:"+target+"_image_root","FileWrite",[root])
        require(not g.inputs(writer) and {rid,g.id(imports)}<=present,"detached image root or imports")
        argv=g.args(a)
        argument_shape=image_arguments(argv,root,target)
        actual_shims={}
        for crate,owner,role,stem in ((target+"_shims_crate","//:"+target+"_shims_crate",target+".crate",target),
            ("fang_tls_openssl_shims_crate","@@fang_tls_openssl+//:fang_tls_openssl_shims_crate","fang_tls_openssl","fang_tls_openssl")):
            matches=[i for i in present if re.fullmatch(r"lib"+crate+r"[-_.A-Za-z0-9]*\.rlib",g.paths[i].rsplit("/",1)[-1])]
            require(len(matches)==1 and not g.kinds[matches[0]],"missing exact selected foreign shim archive")
            makers=g.makers.get(matches[0],[])
            require(len(makers)==1 and g.owner(makers[0])==owner and makers[0]["mnemonic"]=="Rustc","wrong selected foreign shim owner")
            prefix=self.roles[role]["folder"]
            generated=self.directory+"/"+(prefix+"/" if prefix else "")+stem+".shims.rs"
            owner_prefix="@@fang_tls_openssl+//:" if role=="fang_tls_openssl" else "//:"
            ga,gi=g.product(generated,owner_prefix+stem+".shims","RattleShims",[generated])
            rtis,rtcs=self.role_interfaces(role,self.roles[role]["const_eval"])
            sources=self.role_sources(role,ga)
            g.exact(ga,[self.compiler,"shims","--crate-name",stem,"--threads","1","--output",generated,*pairs("--interface",rtis),
                *pairs("--codegen-interface",rtcs),self.roles[role]["root"]],[self.compiler,*sources,*rtis,*rtcs],MALLOC)
            require(gi in g.inputs(makers[0]),"Rust shim detached from actual source generation")
            actual_shims[crate]=g.paths[matches[0]]
            self.role_record(ga,gi); self.role_record(makers[0],matches[0])
        require({g.paths[i] for i in present if "_shims_crate" in g.paths[i] and g.paths[i].endswith(".rlib")}==set(actual_shims.values()),"unexpected foreign shim archive")
        ancestors,stack=set(),list(present)
        symlink_pairs={key:0 for key in RUST_SYSROOT_PAIR_LIMITS}
        while stack:
            ident=stack.pop()
            if ident in ancestors:
                continue
            ancestors.add(ident)
            makers=g.makers.get(ident,[])
            if len(makers)>1:
                try:
                    equivalent,category=exact_toolchain_symlink_pair(g,self.graph_value,ident,makers)
                    require(symlink_pairs[category]<RUST_SYSROOT_PAIR_LIMITS[category],
                        "excess observed toolchain symlink pair inventory")
                except (AssertionError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError):
                    # Nothing outside the exact identical pinned sysroot
                    # class is admitted. Preserve the V10 safe diagnostic.
                    try:
                        shape=prerequisite_conflicts(g,present,target)
                    except (AssertionError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,RecursionError):
                        shape={"target_role":PREREQUISITE_TARGET_ROLES[target],"unavailable":True}
                    related=related_prerequisite_shape(g,self.directory,self.mode,target)
                    raise ImagePrerequisiteRefusal("competing selected image prerequisite",shape,related) from None
                symlink_pairs[category]+=1
                stack.extend(g.inputs(equivalent))
            elif makers:
                stack.extend(g.inputs(makers[0]))
        archives=[]
        prefix=self.directory+"/external/fang_openssl_backend+/dist/lib/"
        for item in (prefix+"libfang_openssl35_ssl.a",prefix+"libfang_openssl35_crypto.a"):
            ids=g.ids.get(item,[])
            if not any(i in ancestors for i in ids):
                continue
            require(len(ids)==1 and ids[0] in ancestors and not g.kinds[ids[0]],"wrong selected private archive artifact")
            maker=g.makers.get(ids[0],[])
            require(len(maker)==1 and g.owner(maker[0])=="@@fang_openssl_backend+//:build_private_provider" and maker[0]["mnemonic"]=="Genrule","wrong selected private archive producer")
            self.role_record(maker[0],ids[0]); archives.append(item)
        require({g.paths[i] for i in ancestors if "libfang_openssl35_" in g.paths[i] and g.paths[i].endswith(".a")}==set(archives),"unexpected selected private-provider archive")
        self.role_record(writer,rid); self.role_record(a,iid)
        self.images[target]={"image":path,"root":root,"imports":imports,"shims":actual_shims,"provider_archives":archives,
            "rust_argument_shape":argument_shape,"rust_toolchain_symlink_pairs":symlink_pairs}
        return path

    def verdict_for(self,target):
        g,role=self.graph,target+".crate"
        imports=self.link_objects(target)
        image=self.image(target,imports)
        output=self.directory+"/"+target+".verdict"
        ledger,cache=output+".axioms",output+".cache"
        a,i=g.product(output,"//:"+target,"RattleVerdict",[output,ledger,cache],trees=[cache])
        hashfile,checked,roots,sources=self.logic[True]
        selected=self.dependencies(role)+[role]
        bodies=[self.out(x,".rtb") for x in selected]
        proofs=[self.out(x,".theorem" if self.roles[x]["standard"] else ".linked-theorem" if x==ROOT+".tests" else ".typing") for x in selected]
        g.exact(a,[self.compiler,"verdict","--crate-name",target,"--output",output,"--threads","12",*pairs("--axiom",AXIOMS),
            "--logic-hashes",hashfile,*pairs("--logic",roots),"--checked-logic",checked,"--image",image,"--no-fallback","--foreign-stack","524288",
            *pairs("--bodies",bodies),*proofs],{self.compiler,hashfile,checked,*sources,image,*bodies,*proofs},MALLOC)
        self.role_record(a,i)
        publish=output.removesuffix(".verdict")
        maker,pid=g.product(publish,"//:"+target,"RattlePublish",[publish])
        require(int(maker["targetId"])==int(a["targetId"]),"wrong configured publisher owner")
        g.exact(maker,["/bin/bash","-c",'cp "$1" "$2"',"",output,publish],[output],{})
        self.role_record(maker,pid)

    def run(self):
        self.bind_tools(); self.register_roles(); self.complete_roles()
        for target in TARGETS[self.mode]:
            self.verdict_for(target)
        if self.mode=="native":
            self.graph.source(RATTLE+"/bazel/run_tests.sh")
            path=self.directory+"/session_store_test.sh"
            a,i=self.graph.product(path,"//:session_store_test","FileWrite",[path])
            require(not self.graph.inputs(a),"unexpected test launcher input")
            self.role_record(a,i)
        owners={r["owner"] for r in self.roles.values() if not r["standard"]}
        for action in self.graph.actions:
            if self.graph.owner(action) in owners and action["mnemonic"] in ("RattleInterface","RattleBodies","RattleTestList","RattleContracts","RattleTheorem","RattleTyping"):
                require(all(self.graph.paths[int(i)] in self.checked for i in action["outputIds"]),"unbound selected proof or compiler action")
        expected=sorted(self.directory+"/"+x+".verdict" for x in TARGETS[self.mode])
        observed=sorted(self.graph.paths[int(i)] for a in self.graph.actions if a["mnemonic"]=="RattleVerdict" for i in a["outputIds"] if self.graph.paths[int(i)].endswith(".verdict"))
        require(observed==expected,"wrong complete conditional verdict inventory")
        return {"mode":self.mode,"directory":self.directory,"records":self.records,"verdicts":expected,
                "images":self.images,"axioms":list(AXIOMS),"native_names":list(TEST_NAMES) if self.mode=="native" else []}

def checked(value,mode):
    return Checker(value,mode).run()

def negative_body(value,name):
    require(name in NEGATIVES,"unknown exact negative fixture")
    c=Checker(value,"consumer")
    report=c.run()
    role,root="negative_"+name,"negative/"+name+".rt"
    c.register(role,"//:"+role,"",root,CONSUMER_DEPS,(root,))
    c.roles[role].update(specs=(),const_eval=False)
    c.compile_role(role,"bodies")
    output=c.out(role,".rtb")
    artifact=c.graph.id(output)
    a=c.graph.makers[artifact][0]
    rtis,rtcs=c.role_interfaces(role,True)
    return {"graph":report,"body":c.graph.record(a,artifact),"words":c.graph.args(a),
            "inputs":[c.compiler,root,*rtis,*rtcs],"outputs":[output,c.out(role,".rtg")]}


def toolchain_pair_controls(value,mode,baseline):
    # Select a real prerequisite from the actual checked image, not a
    # stand-in proof graph. If a reader has already removed duplicate
    # rows in a consumer dump, plant only a second identical row of an
    # actual eligible singleton, and first verify that this changes no
    # selected role. The native V10 evidence contained the real pairs.
    target=TARGETS[mode][0]
    g=Graph(value)
    image_id=g.id(baseline["images"][target]["image"])
    visited=set();pending=list(g.inputs(g.makers[image_id][0]));pairs=[];singles=[]
    while pending:
        ident=pending.pop()
        if ident in visited:
            continue
        visited.add(ident)
        makers=g.makers.get(ident,[])
        if len(makers)>1:
            a,category=exact_toolchain_symlink_pair(g,value,ident,makers)
            pairs.append(ident);pending.extend(g.inputs(a))
        elif makers:
            a=makers[0]
            if RUST_SYSROOT_OUTPUT.fullmatch(g.paths[ident]):
                try:
                    exact_toolchain_symlink_pair(g,value,ident,[a,copy.deepcopy(a)])
                except (AssertionError,ValueError,TypeError,KeyError,IndexError):
                    pass
                else:
                    singles.append(ident)
            pending.extend(g.inputs(a))
    def normalized(report):
        result=copy.deepcopy(report)
        for row in result["images"].values():
            row.pop("rust_toolchain_symlink_pairs")
        return result
    chooser=lambda i:(prerequisite_suffix(g.paths[i])!="rust-metadata",g.paths[i])
    if pairs:
        ident=min(pairs,key=chooser);working=value
    else:
        require(bool(singles),"missing real pinned sysroot symlink control anchor")
        ident=min(singles,key=chooser);working=copy.deepcopy(value)
        graph=Graph(working);working["actions"].append(copy.deepcopy(graph.makers[ident][0]))
        require(normalized(checked(working,mode))==normalized(baseline),
            "identical actual toolchain symlink control changed selected graph")
    # Removing a duplicate observation leaves the exact single producer;
    # every selected role and proof record still has the same identity.
    deduplicated=copy.deepcopy(working);g_once=Graph(deduplicated)
    drop=g_once.makers[ident][1]
    require(sum(item is drop for item in deduplicated["actions"])==1,"wrong exact pair removal anchor")
    deduplicated["actions"]=[item for item in deduplicated["actions"] if item is not drop]
    require(normalized(checked(deduplicated,mode))==normalized(baseline),
        "single-record equivalent toolchain symlink changed selected graph")
    g=Graph(working)
    a,category=exact_toolchain_symlink_pair(g,working,ident,g.makers[ident])
    source_id=next(iter(g.inputs(a)))
    other_sources=sorted(i for i,p in g.paths.items() if i!=source_id
        and p.startswith("external/"+RUST_SYSROOT_REPO+"/"+RUST_SYSROOT_LIB)
        and len(g.ids[p])==1 and not g.kinds[i] and not g.makers.get(i))
    require(bool(other_sources),"missing real alternative toolchain source control")
    alternative=other_sources[0]
    other_target=next(i for i in sorted(g.targets) if i!=exact_numeric_id(a["targetId"]))
    different_key="f"*64 if a["actionKey"]!="f"*64 else "e"*64
    result=[]
    DIFFERENT="different toolchain symlink action rows"
    PAYLOAD="unexpected toolchain symlink executable payload"
    INPUT="wrong exact toolchain symlink input set"
    SOURCE="wrong exact toolchain symlink source identity or kind"
    OUTPUT="wrong exact toolchain symlink output family"
    OUTPUT_PATH="wrong exact toolchain symlink output path or kind"
    COUNT="wrong repeated toolchain symlink row count"
    def only_one(field,replacement):
        def mutate(raw,graph,x,y):
            require(x.get(field)!=replacement,"no-op pair field control")
            x[field]=copy.deepcopy(replacement)
        return mutate
    def both(field,replacement):
        def mutate(raw,graph,x,y):
            require(x.get(field)!=replacement,"no-op co-mutated pair field control")
            x[field]=copy.deepcopy(replacement);y[field]=copy.deepcopy(replacement)
        return mutate
    def set_deps(ids,one=False,transitive=()):
        def mutate(raw,graph,x,y):
            number=max(graph.deps,default=0)+1
            row={"id":str(number),"directArtifactIds":[str(i) for i in ids]}
            if transitive:
                row["transitiveDepSetIds"]=[str(i) for i in transitive]
            raw["depSetOfFiles"].append(row)
            x["inputDepSetIds"]=[str(number)]
            if not one:
                y["inputDepSetIds"]=[str(number)]
        return mutate
    def row_change(table,selected,field,replacement):
        def mutate(raw,graph,x,y):
            row=exact_graph_row(raw,table,selected(x),"missing actual symlink control row")
            require(type(row.get(field)) is not type(replacement) or row.get(field)!=replacement,
                "no-op exact row control")
            row[field]=replacement
        return mutate
    def artifact_kind(selected):
        def mutate(raw,graph,x,y):
            row=exact_graph_row(raw,"artifacts",selected,"missing actual symlink artifact control")
            require(not row.get("isTreeArtifact",False),"no-op tree control")
            row["isTreeArtifact"]=True
        return mutate
    def duplicate_identity(selected):
        def mutate(raw,graph,x,y):
            row=copy.deepcopy(exact_graph_row(raw,"artifacts",selected,"missing actual symlink duplicate anchor"))
            row["id"]=str(max(graph.paths)+1);raw["artifacts"].append(row)
        return mutate
    def wrong_output_path(raw,graph,x,y):
        row=exact_graph_row(raw,"artifacts",ident,"missing exact alias output")
        decoy=exact_graph_row(raw,"artifacts",alternative,"missing exact decoy source")
        row["pathFragmentId"]=decoy["pathFragmentId"]
    def generated_source(raw,graph,x,y):
        raw["actions"].append({"targetId":x["targetId"],"mnemonic":"FileWrite","outputIds":[str(source_id)]})
    def triple(raw,graph,x,y):
        raw["actions"].append(copy.deepcopy(x))
    def refuse(label,edit,reason,integrated=False):
        raw=copy.deepcopy(working);graph=Graph(raw);x,y=graph.makers[ident]
        edit(raw,graph,x,y)
        require(raw!=working or json.dumps(raw,sort_keys=True,separators=(",",":"))!=
            json.dumps(working,sort_keys=True,separators=(",",":")),
            "actual toolchain pair control made no change")
        changed=Graph(raw)
        try:
            exact_toolchain_symlink_pair(changed,raw,ident,changed.makers.get(ident,[]))
        except AssertionError as error:
            require(str(error)==reason,"wrong exact toolchain pair rejection: "+label)
        else:
            raise AssertionError("corrupt actual toolchain pair accepted: "+label)
        if integrated:
            try:
                checked(raw,mode)
            except AssertionError as error:
                require(str(error)=="competing selected image prerequisite",
                    "wrong integrated toolchain pair refusal: "+label)
            else:
                raise AssertionError("corrupt toolchain pair integration accepted: "+label)
        result.append("toolchain-symlink-"+label)
    # Different complete rows are never merged even if only one
    # apparently unimportant field differs.
    differences=(("key","actionKey",different_key),("owner","targetId",str(other_target)),
        ("configuration","configurationId",str(exact_numeric_id(a["configurationId"])+1)),
        ("platform","executionPlatform","@@decoy//:platform"),
        ("argv","arguments",["decoy"]),("params","paramFiles",[{"execPath":"decoy","arguments":[]}]),
        ("environment","environmentVariables",[{"key":"DECOY","value":"1"}]),
        ("execution-info","executionInfo",[{"key":"DECOY","value":"1"}]),
        ("aspect","aspectDescriptorIds",[1]),("discovery","discoversInputs",True),
        ("primary","primaryOutputId",str(alternative)),("outputs","outputIds",[str(ident),str(alternative)]),
        ("unknown-field","unknownActionField",True))
    require(len(differences)==13,"wrong pair mismatch control inventory")
    for label,field,replacement in differences:
        refuse("different-"+label,only_one(field,replacement),DIFFERENT,integrated=label=="key")
    refuse("different-inputs",set_deps([alternative],one=True),DIFFERENT)
    # Even identical wrong rows must fail their independent source/action
    # checks, rather than being accepted just because both are the same.
    identical=(("mnemonic","mnemonic","FileWrite","wrong toolchain symlink mnemonic"),
        ("key","actionKey","invalid","wrong toolchain symlink action key"),
        ("owner","targetId",str(other_target),"wrong exact toolchain symlink owner"),
        ("config","configurationId",0,"malformed numeric toolchain symlink identity"),
        ("platform","executionPlatform","unsafe platform","wrong toolchain symlink execution platform"),
        ("argv","arguments",["decoy"],PAYLOAD),
        ("params","paramFiles",[{"execPath":"decoy","arguments":[]}],PAYLOAD),
        ("environment","environmentVariables",[{"key":"DECOY","value":"1"}],PAYLOAD),
        ("properties","executionInfo",[{"key":"X","value":"1"},{"key":"X","value":"2"}],
            "wrong toolchain symlink execution properties"),
        ("aspect","aspectDescriptorIds",[1],PAYLOAD),("discovery","discoversInputs",True,PAYLOAD),
        ("primary","primaryOutputId",str(alternative),OUTPUT),
        ("outputs","outputIds",[str(ident),str(alternative)],OUTPUT),
        ("unresolved-target","unresolvedSymlinkTarget","decoy",PAYLOAD),
        ("file-contents","fileContents","decoy",PAYLOAD),
        ("unknown-field","unknownActionField",True,"unknown toolchain symlink action field"))
    require(len(identical)==16,"wrong identical wrong row control inventory")
    for label,field,replacement,reason in identical:
        refuse("identical-wrong-"+label,both(field,replacement),reason,integrated=label=="mnemonic")
    refuse("wrong-rule-class",row_change("ruleClasses",lambda x:exact_numeric_id(
        exact_graph_row(working,"targets",exact_numeric_id(x["targetId"]),"missing toolchain target")["ruleClassId"]),
        "name","decoy_rule"),"wrong exact toolchain symlink rule class")
    refuse("wrong-configuration-record",row_change("configuration",lambda x:exact_numeric_id(x["configurationId"]),
        "mnemonic","decoy-config"),"wrong exact toolchain symlink configuration")
    refuse("wrong-output-path",wrong_output_path,OUTPUT_PATH)
    refuse("output-tree",artifact_kind(ident),OUTPUT_PATH)
    refuse("duplicate-output-identity",duplicate_identity(ident),OUTPUT_PATH)
    refuse("source-tree",artifact_kind(source_id),SOURCE)
    refuse("duplicate-source-identity",duplicate_identity(source_id),SOURCE)
    refuse("generated-source",generated_source,SOURCE)
    refuse("wrong-source",set_deps([alternative]),INPUT,integrated=True)
    refuse("extra-input",set_deps([source_id,alternative]),INPUT)
    refuse("missing-input",set_deps([]),INPUT)
    refuse("repeated-input",set_deps([source_id,source_id]),INPUT)
    refuse("self-input",set_deps([ident]),INPUT)
    refuse("transitive-input-substitution",set_deps([],transitive=[exact_numeric_id(a["inputDepSetIds"][0])]),INPUT)
    refuse("third-row",triple,COUNT,integrated=True)
    refuse("repeated-output",both("outputIds",[str(ident),str(ident)]),COUNT)
    # Corrupt actual raw protobuf rows while preserving the identities
    # and paths that the legacy int()-based Graph sees. Refuse them at
    # the exact newly admitted alias rather than modifying Graph globally.
    output_row=exact_graph_row(working,"artifacts",ident,"missing exact alias output")
    source_row=exact_graph_row(working,"artifacts",source_id,"missing exact alias source")
    output_fragment=exact_numeric_id(output_row["pathFragmentId"])
    source_fragment=exact_numeric_id(source_row["pathFragmentId"])
    depid=exact_numeric_id(a["inputDepSetIds"][0])
    malformed_fields=(
        ("output-artifact-id","artifacts",ident,"id"),
        ("source-artifact-id","artifacts",source_id,"id"),
        ("output-artifact-fragment-id","artifacts",ident,"pathFragmentId"),
        ("source-artifact-fragment-id","artifacts",source_id,"pathFragmentId"),
        ("input-depset-id","depSetOfFiles",depid,"id"),
        ("output-path-fragment-id","pathFragments",output_fragment,"id"),
        ("source-path-fragment-id","pathFragments",source_fragment,"id"),
        ("output-path-parent-id","pathFragments",output_fragment,"parentId"),
        ("source-path-parent-id","pathFragments",source_fragment,"parentId"))
    NUMERIC="malformed numeric toolchain symlink identity"
    ARTIFACT="wrong exact toolchain symlink artifact record"
    FRAGMENT="wrong exact toolchain symlink path fragment"
    for label,table,selected,field in malformed_fields:
        raw_row=exact_graph_row(working,table,selected,"missing malformed ID control anchor")
        original=exact_numeric_id(raw_row[field])
        for shape,replacement in (("leading-zero","0"+str(original)),("fractional",original+0.5)):
            refuse(label+"-"+shape,row_change(table,lambda x:selected,field,replacement),
                NUMERIC,integrated=shape=="leading-zero" and label in (
                    "output-artifact-id","input-depset-id","output-path-fragment-id"))
    # bool False is coerced to the same absent-parent sentinel by the
    # legacy Graph. The known ancestor remains exactly the same path.
    root=output_fragment
    path_nodes=set()
    while True:
        require(root not in path_nodes,"cyclic exact path control anchor")
        path_nodes.add(root)
        row=exact_graph_row(working,"pathFragments",root,"missing exact root path control anchor")
        parent=row.get("parentId",0)
        if parent in (0,"0"):
            break
        root=exact_numeric_id(parent)
    refuse("root-parent-boolean",row_change("pathFragments",lambda x:root,"parentId",False),NUMERIC)
    def collapse_path(selected):
        def mutate(raw,graph,x,y):
            leaf=exact_graph_row(raw,"pathFragments",selected,"missing exact leaf path control anchor")
            parent=exact_graph_row(raw,"pathFragments",exact_numeric_id(leaf["parentId"]),
                "missing exact parent path control anchor")
            leaf["label"]=parent["label"]+"/"+leaf["label"]
            leaf["parentId"]=parent.get("parentId",0)
        return mutate
    refuse("collapsed-output-path",collapse_path(output_fragment),FRAGMENT)
    refuse("collapsed-source-path",collapse_path(source_fragment),FRAGMENT)
    refuse("unknown-output-artifact-field",row_change("artifacts",lambda x:ident,
        "unknownArtifactField",True),ARTIFACT)
    refuse("unknown-source-artifact-field",row_change("artifacts",lambda x:source_id,
        "unknownArtifactField",True),ARTIFACT)
    refuse("unknown-path-fragment-field",row_change("pathFragments",lambda x:output_fragment,
        "unknownPathFragmentField",True),FRAGMENT)
    refuse("unknown-input-depset-field",row_change("depSetOfFiles",lambda x:depid,
        "unknownInputDepSetField",True),INPUT)
    require(len(result)==len(set(result))==71,"wrong exact toolchain symlink control count")
    return result

def controls(value,mode,baseline):
    d=baseline["directory"]; lib=d+"/"+(ROOT if mode=="native" else "external/"+ROOT+"+/"+ROOT)
    source="" if mode=="native" else "external/"+ROOT+"+/"
    target=TARGETS[mode][0]; verdict=d+"/"+target+".verdict"; pub=verdict.removesuffix(".verdict")
    pg=d+"/external/fang_postgres+/fang_postgres"; api=d+"/external/fang_api_auth+/fang_api_auth"
    tls=d+"/external/fang_tls_openssl+/fang_tls_openssl"; compiler=d+"/"+RATTLE+"/rattle"; result=[]
    CMD="wrong exact ordered action command"; IN="wrong complete action input closure"
    FAMILY="wrong complete output family"; KIND="wrong selected product artifact kind"
    def check(name,path,edit,reason):
        raw=copy.deepcopy(value); g=Graph(raw); a=g.makers[g.id(path)][0]
        edit(raw,g,a); require(raw!=value,"graph control made no change")
        try:
            checked(raw,mode)
        except AssertionError as error:
            require(str(error)==reason,"wrong graph control category: "+name)
            result.append(name)
        else:
            raise AssertionError("corrupt actual graph accepted: "+name)
    def inputs(remove=(),add=()):
        def edit(raw,g,a):
            got=g.inputs(a); removed={g.id(x) for x in remove}; added={g.id(x) for x in add}
            require(removed<=got and not added.intersection(got),"wrong input corruption anchor")
            number=max(g.deps,default=0)+1
            raw["depSetOfFiles"].append({"id":str(number),"directArtifactIds":[str(x) for x in sorted((got-removed)|added)]})
            a["inputDepSetIds"]=[str(number)]
        return edit
    def argv(transform,remove=()):
        def edit(raw,g,a):
            old=g.args(a); changed=transform(list(old))
            require(old!=changed,"wrong command corruption anchor")
            a["arguments"],a["paramFiles"]=changed,[]
            if remove:
                inputs(remove=remove)(raw,g,a)
        return edit
    def drop(flag,word,remove=()):
        def change(words):
            found=[i for i in range(len(words)-1) if words[i:i+2]==[flag,word]]
            require(len(found)==1,"wrong selected flag corruption anchor")
            i=found[0]; return words[:i]+words[i+2:]
        return argv(change,remove)
    def kind(path,v):
        def edit(raw,g,a):
            i=g.id(path); require(g.kinds[i]!=v,"wrong artifact kind corruption anchor")
            rows=[row for row in raw["artifacts"] if int(row["id"])==i]
            require(len(rows)==1,"wrong kind row"); rows[0]["isTreeArtifact"]=v
        return edit
    def output(path):
        def edit(raw,g,a):
            i=g.id(path); require([int(x) for x in a["outputIds"]].count(i)==1,"wrong output corruption anchor")
            a["outputIds"]=[x for x in a["outputIds"] if int(x)!=i]
        return edit
    for suffix in (".rti",".rtb",".contracts",".theorem"):
        for leaf in ("src/lib.rt","src/policy.rt","src/postgres.rt","src/tests.rt"):
            check("source-"+suffix+"-"+leaf,lib+suffix,inputs(remove=(source+leaf,)),IN)
    for side in (".below",".records",".layouts",".cache"):
        check("contract-output"+side,lib+".contracts",output(lib+".contracts"+side),FAMILY)
    check("contract-cache-kind",lib+".contracts",kind(lib+".contracts.cache",False),KIND)
    check("source-kind",lib+".rti",kind(source+"src/policy.rt",True),"wrong selected source artifact kind")
    check("typing-theorem",lib+".typing",inputs(remove=(lib+".theorem",)),IN)
    check("typing-transitive-layout",lib+".typing",inputs(remove=(tls+".contracts.layouts",)),IN)
    check("store-proof",lib+".theorem",drop("--antt","Lib.antt="+source+"proofs/Lib.antt",(source+"proofs/Lib.antt",)),CMD)
    rtc=d+"/"+RATTLE+"/library/std/std.rtc"
    for suffix in (".rti",".rtb",".contracts",".theorem"):
        check("pg-transaction-source-"+suffix,pg+suffix,
              inputs(remove=("external/fang_postgres+/src/transaction.rt",)),IN)
    check("pg-consteval",pg+".contracts",drop("--codegen-interface",rtc,(rtc,)),CMD)
    for name,role,flag,word,path in (
        ("pg-spec",pg+".contracts","--antt","Lib.antt","external/fang_postgres+/specs/Lib.antt"),
        ("pg-invariant",pg+".theorem","--antt","Invariants.antt","external/fang_postgres+/proofs/Invariants.antt"),
        ("api-spec",api+".contracts","--antt","Lib.antt","external/fang_api_auth+/specs/Lib.antt"),
        ("api-test-spec",api+".tests.theorem","--spec","Lib.antt","external/fang_api_auth+/specs/Lib.antt")):
        check(name,role,drop(flag,word+"="+path,(path,)),CMD)
    check("pg-typing",pg+".typing",inputs(remove=(pg+".theorem",)),IN)
    check("compiler-extra-input",compiler,inputs(add=(source+"src/lib.rt",)),IN)
    check("compiler-early-exit",compiler,argv(lambda w:w[:2]+["exit 0; "+w[2]]),CMD)
    for label in ("checked_logic","checked_linux_logic"):
        check("logic-extra-tail-"+label,d+"/"+RATTLE+"/bazel/"+label,argv(lambda w:w[:2]+[w[2]+"\ntrue"]+w[3:]),CMD)
    check("verdict-no-fallback",verdict,argv(lambda w:[x for x in w if x!="--no-fallback"]),CMD)
    check("verdict-missing-axiom",verdict,drop("--axiom",AXIOMS[0]),CMD)
    check("verdict-extra-axiom",verdict,argv(lambda w:w+["--axiom","synthetic"]),CMD)
    check("verdict-foreign-stack",verdict,argv(lambda w:["524289" if x=="524288" else x for x in w]),CMD)
    check("verdict-image",verdict,inputs(remove=(baseline["images"][target]["image"],)),IN)
    check("verdict-pg-typing",verdict,inputs(remove=(pg+".typing",)),IN)
    check("verdict-pg-bodies",verdict,inputs(remove=(pg+".rtb",)),IN)
    check("verdict-ledger",verdict,output(verdict+".axioms"),FAMILY)
    check("verdict-ledger-kind",verdict,kind(verdict+".axioms",True),KIND)
    check("verdict-cache-kind",verdict,kind(verdict+".cache",False),KIND)
    check("publisher-detached",pub,inputs(remove=(verdict,)),IN)
    check("publisher-extra-input",pub,inputs(add=(pg+".rtb",)),IN)
    check("publisher-early-exit",pub,argv(lambda w:w[:2]+["exit 0; "+w[2]]+w[3:]),CMD)
    image=baseline["images"][target]
    check("image-root",image["image"],inputs(remove=(image["root"],)),"detached image root or imports")
    check("image-imports",image["image"],inputs(remove=(image["imports"],)),"detached image root or imports")
    check("image-tls-archive",image["image"],inputs(remove=(image["shims"]["fang_tls_openssl_shims_crate"],)),"missing exact selected foreign shim archive")
    check("imports-root-object",image["imports"],inputs(remove=(d+"/"+target+".crate.rts",)),IN)
    def replace_one(words,old,new):
        require(words.count(old)==1,"wrong selected image argument corruption anchor")
        slot=words.index(old)
        return words[:slot]+new+words[slot+1:]
    # Corrupt each actual selected Rustc image, not a synthetic command.
    # Retain exact root/import/shim input controls above.
    for image_target in TARGETS[mode]:
        selected=baseline["images"][image_target]
        image_path,image_root=selected["image"],selected["root"]
        crate_name="--crate-name="+image_target+"_image"
        crate_type="--crate-type=bin"
        ROOT_ARG="wrong selected Rust image root argument"
        NAME_ARG="wrong selected Rust image crate name"
        TYPE_ARG="wrong selected Rust image crate type"
        ORDER_ARG="wrong selected Rust image argument ordering"
        prefix="rust-image-"+image_target+"-"
        check(prefix+"root-missing",image_path,argv(lambda w:replace_one(w,image_root,[])),ROOT_ARG)
        check(prefix+"root-wrong",image_path,argv(lambda w:replace_one(w,image_root,["decoy.rs"])),ROOT_ARG)
        check(prefix+"root-duplicate",image_path,argv(lambda w:replace_one(w,image_root,[image_root,image_root])),ROOT_ARG)
        check(prefix+"name-missing",image_path,argv(lambda w:replace_one(w,crate_name,[])),NAME_ARG)
        check(prefix+"name-wrong",image_path,argv(lambda w:replace_one(w,crate_name,["--crate-name=decoy"])),NAME_ARG)
        check(prefix+"name-duplicate",image_path,argv(lambda w:replace_one(w,crate_name,[crate_name,crate_name])),NAME_ARG)
        check(prefix+"name-separated",image_path,argv(lambda w:replace_one(w,crate_name,["--crate-name",image_target+"_image"])),NAME_ARG)
        check(prefix+"name-mixed",image_path,argv(lambda w:replace_one(w,crate_name,[crate_name,"--crate-name",image_target+"_image"])),NAME_ARG)
        check(prefix+"type-missing",image_path,argv(lambda w:replace_one(w,crate_type,[])),TYPE_ARG)
        check(prefix+"type-wrong",image_path,argv(lambda w:replace_one(w,crate_type,["--crate-type=rlib"])),TYPE_ARG)
        check(prefix+"type-duplicate",image_path,argv(lambda w:replace_one(w,crate_type,[crate_type,crate_type])),TYPE_ARG)
        check(prefix+"type-separated",image_path,argv(lambda w:replace_one(w,crate_type,["--crate-type","bin"])),TYPE_ARG)
        check(prefix+"wrong-order",image_path,argv(lambda w:replace_one(replace_one(w,crate_name,[]),image_root,[crate_name,image_root])),ORDER_ARG)
    if mode=="native":
        tested=lib+".tests"
        check("native-list-source",tested+".test-list",inputs(remove=("src/tests.rt",)),IN)
        check("native-list-kind",tested+".test-list",kind(tested+".test-list",True),KIND)
        check("native-linked-records",tested+".linked-theorem",inputs(remove=(tested+".contracts.records",)),IN)
        check("native-verdict-linked",verdict,inputs(remove=(tested+".linked-theorem",)),IN)
        second=d+"/"+NATIVE[1]+".verdict"
        check("native-io-publisher",second.removesuffix(".verdict"),inputs(remove=(second,)),IN)
        check("native-io-ledger",second,output(second+".axioms"),FAMILY)
    else:
        check("consumer-store-typing",verdict,inputs(remove=(lib+".typing",)),IN)
        check("consumer-test-theorem-source",lib+".tests.theorem",inputs(remove=(source+"src/tests.rt",)),IN)
    # Prove the exception cannot reach any selected proof, image or shim.
    def duplicate_selected(raw,g,a):
        raw["actions"].append(copy.deepcopy(a))
    check("selected-image-duplicate",image["image"],duplicate_selected,"wrong exact conditional image producer")
    check("selected-theorem-duplicate",lib+".theorem",duplicate_selected,"missing or competing producer")
    check("selected-shim-duplicate",image["shims"]["fang_tls_openssl_shims_crate"],duplicate_selected,
        "wrong selected foreign shim owner")
    result.extend(toolchain_pair_controls(value,mode,baseline))
    equivalent=copy.deepcopy(value)
    for field in ("actions","depSetOfFiles","artifacts","pathFragments","targets"):
        equivalent[field].reverse()
    require(checked(equivalent,mode)==baseline,"equivalent graph record order changed admission")
    require(len(result)==len(set(result))==(162 if mode=="native" else 145),"wrong actual graph control inventory")
    return result

def negative_controls(value,name,accepted):
    output=accepted["outputs"][0]
    result=[]
    def refused(label,edit,reason):
        raw=copy.deepcopy(value); g=Graph(raw); a=g.makers[g.id(output)][0]
        edit(raw,g,a); require(raw!=value,"negative graph control no-op")
        try:
            negative_body(raw,name)
        except AssertionError as error:
            require(str(error)==reason,"wrong negative graph refusal"); result.append(label)
        else:
            raise AssertionError("corrupt negative graph accepted")
    def remove(path):
        def edit(raw,g,a):
            have=g.inputs(a); require(g.id(path) in have,"missing negative input anchor")
            n=max(g.deps,default=0)+1
            raw["depSetOfFiles"].append({"id":str(n),"directArtifactIds":[str(x) for x in sorted(have-{g.id(path)})]})
            a["inputDepSetIds"]=[str(n)]
        return edit
    for label,path in (("source","negative/"+name+".rt"),("compiler",accepted["inputs"][0]),("codegen",accepted["inputs"][-1])):
        refused(label,remove(path),"wrong complete action input closure")
    refused("root",lambda raw,g,a:a.update(arguments=g.args(a)[:-1]+["src/main.rt"],paramFiles=[]),"wrong exact ordered action command")
    equivalent=copy.deepcopy(value)
    for field in ("actions","depSetOfFiles","artifacts","pathFragments","targets"):
        equivalent[field].reverse()
    require(negative_body(equivalent,name)==accepted,"equivalent negative compiler graph turned invalid")
    return result
