"""Finite, exact PR-base CI impact policy (phase one).

The codec router consumes only these four non-required package gates.
Other optional workflows retain their existing triggers. The legacy root
classifier uses root_safe only to omit already-unrelated optional package
checks; this module never replaces runtime tests or theorem evidence.
"""
import argparse
import os
import re
import subprocess
from pathlib import PurePosixPath

GATES = ("protobuf", "grpc_wire", "grpc_server", "protoc")
FAMILY = ("packages/fang-protobuf/", "packages/fang-grpc/", "tools/fang-protoc/")
LEGACY_WORKFLOWS = {
    ".github/workflows/exchange.yml",
    ".github/workflows/rattle-baseline.yml",
    ".github/workflows/benchmarks.yml",
}
FAMILY_WORKFLOWS = {
    ".github/workflows/fang-protobuf.yml",
    ".github/workflows/fang-grpc.yml",
    ".github/workflows/fang-grpc-server.yml",
    ".github/workflows/fang-protoc.yml",
    ".github/workflows/affected-codec-gates.yml",
}
OPTIONAL_ROOTS = {
    "packages/fang-api-auth",
    "packages/fang-crypto",
    "packages/fang-grpc",
    "packages/fang-http-client",
    "packages/fang-https-openssl",
    "packages/fang-jose",
    "packages/fang-mysql",
    "packages/fang-nats",
    "packages/fang-openssl-backend",
    "packages/fang-openssl35",
    "packages/fang-password",
    "packages/fang-postgres-secure",
    "packages/fang-postgres",
    "packages/fang-protobuf",
    "packages/fang-rabbitmq",
    "packages/fang-redis",
    "packages/fang-resilience",
    "packages/fang-sql",
    "packages/fang-sqlite",
    "packages/fang-sqlx-postgres",
    "packages/fang-sqlx-profile",
    "packages/fang-tls-openssl",
    "packages/fang-uuid-random",
    "packages/fang-uuid",
    "tools/fang-protoc",
    "tools/fang-migrate",
}
# Actual declared dependency edges: the shared gRPC crate is used by its
# example and separate server; both their MODULEs and the native plugin
# plus its generated consumer pin fang_protobuf locally. The server alone
# also depends on the root Fang library. The four workflows' exact test
# commands, module/build metadata and external script inputs are anchored
# below (both committed revisions, never the candidate working directory).
# A change to these dependency declarations or CI scripts deliberately
# selects all four until the trusted policy is reviewed and re-pinned.
DEPENDENTS = {
    "protobuf": {"grpc_example", "grpc_server", "protoc"},
    "grpc_shared": {"grpc_example", "grpc_server"},
    "grpc_example": set(),
    "grpc_server": set(),
    "protoc": set(),
}
OWN_GATES = {
    "protobuf": {"protobuf"},
    "grpc_shared": {"grpc_wire"},
    "grpc_example": {"grpc_wire"},
    "grpc_server": {"grpc_server"},
    "protoc": {"protoc"},
}

# Exact audited Git blob IDs and modes. No Starlark, candidate code or
# external package manager is evaluated during classification. This finite
# manifest includes root/consumer build and direct script inputs, plus
# every build and Python/shell input under the routed independent modules.
# A new/deleted/changed dependency-sensitive file in either side fails
# closed. Source-only Rattle/proof/schema changes use the pinned build
# source globs and the conservative owner/dependent closure.
ANCHORS = {
    ".github/workflows/benchmarks.yml": ("100644", "7e8a2eee72a258a7b8af0715c62bfd89677b4308"),
    ".github/workflows/rattle-baseline.yml": ("100644", "e60d65946f9cbfc6df1e54e92622c1918dfbc228"),
    "CONTRIBUTING.md": ("100644", "212678c1bfa858604265d952f7d87c00291fb30d"),
    "AGENTS.md": ("100644", "599e7e7cdfc31f877ca09726f5fe25aeb5f659f3"),
    ".bazelversion": ("100644", "3b74042132a683b3543766b643b14c4e8ad6d698"),
    ".github/workflows/affected-codec-gates.yml": ("100644", "2e9b6479c5e6b7527c73d4abc2cca0719c17ebb5"),
    ".github/workflows/exchange.yml": ("100644", "b408396218b68edaf672b98784fb4734d1f940c5"),
    ".github/workflows/fang-grpc-server.yml": ("100644", "0c81b6817a644bd6c4f941cf628a1c07b63e195a"),
    ".github/workflows/fang-grpc.yml": ("100644", "825921038b18065f1cfb8b39bd8fd7b9c1248b8b"),
    ".github/workflows/fang-protobuf.yml": ("100644", "f79a89e3a89a982a09d0c633db77df0cb5f66826"),
    ".github/workflows/fang-protoc.yml": ("100644", "e43343fd6860241f0a6d36df522d527e31b2a063"),
    "BUILD.bazel": ("100644", "633c7ef3ad9679cbe6581a6ec5f1860be7526ff6"),
    "MODULE.bazel": ("100644", "d0bf398fec93f8ad27c0f5162b434bf5d50a9843"),
    "packages/fang-grpc/.bazelversion": ("100644", "3b74042132a683b3543766b643b14c4e8ad6d698"),
    "packages/fang-grpc/.gitignore": ("100644", "0d4fed27c9f024e2fb7b523df7916328bc61dbfc"),
    "packages/fang-grpc/BUILD.bazel": ("100644", "96c186560962b352ae0bf3eb8cdd32121bf8cb7a"),
    "packages/fang-grpc/MODULE.bazel": ("100644", "7ab0d579a5a78a9d7829f6bd1e7f29e5e9938eaa"),
    "packages/fang-grpc/example/.bazelversion": ("100644", "3b74042132a683b3543766b643b14c4e8ad6d698"),
    "packages/fang-grpc/example/.gitignore": ("100644", "0d4fed27c9f024e2fb7b523df7916328bc61dbfc"),
    "packages/fang-grpc/example/BUILD.bazel": ("100644", "6cd73a21c5bd774615a69777dc029488606bc2d2"),
    "packages/fang-grpc/example/MODULE.bazel": ("100644", "0d0ee059f916859838db66606b9d0e9c112d9fa7"),
    "packages/fang-grpc/server/.bazelversion": ("100644", "3b74042132a683b3543766b643b14c4e8ad6d698"),
    "packages/fang-grpc/server/.gitignore": ("100644", "0d4fed27c9f024e2fb7b523df7916328bc61dbfc"),
    "packages/fang-grpc/server/BUILD.bazel": ("100644", "2fe6ee6db4b10b2eb35beb63c7789b5bb9f2dfeb"),
    "packages/fang-grpc/server/MODULE.bazel": ("100644", "2a06f69ee70720a15959b549cc8032c334f07b43"),
    "packages/fang-grpc/server/tests/official_client.py": ("100644", "8910fdde246a95a921cab44100946ec74eac0b49"),
    "packages/fang-grpc/server/tests/wire.py": ("100644", "5c4d30d9a4d4afc6222fbc48d17ddcb56c29cc3f"),
    "packages/fang-protobuf/.bazelversion": ("100644", "3b74042132a683b3543766b643b14c4e8ad6d698"),
    "packages/fang-protobuf/BUILD.bazel": ("100644", "744bb9144742ed87817bfe4d4b9591bee88128c9"),
    "packages/fang-protobuf/MODULE.bazel": ("100644", "7a4d4d8c6b9f521bd9432325052edd2bd68cab4a"),
    "packages/fang-protobuf/tests/check_bounds_proofs.py": ("100644", "798ac30f9308268955a8b93656d561dc67647834"),
    "packages/fang-protobuf/tests/interop.py": ("100644", "3ff4189b7a2177696005a251ef603fa6f11d8446"),
    "tests/BUILD.bazel": ("100644", "abebcc54a3b4b2a11025b477ced36ed4dd6a9e8b"),
    "tests/consumer/.bazelversion": ("100644", "3b74042132a683b3543766b643b14c4e8ad6d698"),
    "tests/consumer/BUILD.bazel": ("100644", "985a02598317ee8f9d4f9147833f1bf181f77ed0"),
    "tests/consumer/MODULE.bazel": ("100644", "01a7d86e29bc6f8afd24ae90d81f46bbe3e580ea"),
    "tests/consumer/check-app-example.py": ("100644", "5fc68ce56b607f1521d1819c9da0293cb7951475"),
    "tests/consumer/check-body-budget.py": ("100644", "b6098e9170e2237e00ca21f0c216db88094df52d"),
    "tests/consumer/check-borrowed-capture.sh": ("100644", "142da11d067e90983a683c03adac41639c5980d2"),
    "tests/consumer/check-proxy.py": ("100644", "e64408fb2696246c4be3e546c72f06b46e4ede33"),
    "tests/consumer/check-sigterm.py": ("100644", "a6c47e6c4d334202e57f7b6da0c5862d503a3f60"),
    "tests/consumer/check-websocket.py": ("100644", "2f8965d0284e501cd7cbb60da258e14a72e36a26"),
    "tools/fang-protoc/.bazelversion": ("100644", "3b74042132a683b3543766b643b14c4e8ad6d698"),
    "tools/fang-protoc/.gitignore": ("100644", "0d4fed27c9f024e2fb7b523df7916328bc61dbfc"),
    "tools/fang-protoc/BUILD.bazel": ("100644", "20176a912993c33462181d2e2ed7d31422ef5438"),
    "tools/fang-protoc/MODULE.bazel": ("100644", "c9ba2a89ecf93bb2f45f242a42bd4357cbdebe22"),
    "tools/fang-protoc/example/.bazelversion": ("100644", "3b74042132a683b3543766b643b14c4e8ad6d698"),
    "tools/fang-protoc/example/.gitignore": ("100644", "45dfd1100878c623bf679180a7bffd4583103956"),
    "tools/fang-protoc/example/BUILD.bazel": ("100644", "b7ef1f3a69ef8cb49e5e6fdd2dbcaee0a3d6f659"),
    "tools/fang-protoc/example/MODULE.bazel": ("100644", "5325e97d6f8af884b5248733f8fcaa2d5d4d71f3"),
    "tools/fang-protoc/example/oracle.py": ("100644", "cace479cb343dd9e2630614dc074070d9ef33942"),
}
SHA = re.compile(r"[0-9a-f]{40}\Z")
PATH = re.compile(r"[A-Za-z0-9_./+@-]{1,512}\Z")
REGULAR = {"100644", "100755"}
ZERO = "0" * 40
MAX_DIFF = 512
MAX_TREE = 4096
MAX_BYTES = 2 << 20
ORDINARY_SUFFIX = {
    ".rt", ".antt", ".py", ".sh", ".c", ".h", ".cc", ".cpp", ".hpp",
    ".rs", ".toml", ".json", ".proto", ".txt", ".md", ".mdx", ".yaml", ".yml",
    ".tsv", ".sql", ".pem", ".der", ".lock", ".go", ".sum",
}
POLICY_BASENAMES = {
    "BUILD", "BUILD.bazel", "MODULE.bazel", "MODULE.bazel.lock", "REPO.bazel",
    "WORKSPACE", "WORKSPACE.bazel", ".gitattributes", ".gitignore",
    "AGENTS.md", "CONTRIBUTING.md", "CODE_STYLE.md",
}


def require(condition):
    if not condition:
        raise ValueError("unusable exact impact evidence")


def git(*args):
    # All arguments constructed here are fixed literal flags, validated
    # full Git commit IDs, or inert pathspecs after '--'.
    data = subprocess.check_output(
        ["git", "--no-replace-objects", *args], timeout=20,
        stderr=subprocess.DEVNULL,
    )
    require(len(data) <= MAX_BYTES)
    return data


def valid_path(path):
    return (isinstance(path, str) and PATH.fullmatch(path) is not None
            and not path.startswith(("/", "-"))
            and all(part not in ("", ".", "..", ".git") for part in path.split("/")))


def build_policy(path):
    b = path.rsplit("/", 1)[-1]
    return (b in POLICY_BASENAMES or b.startswith(".bazel")
            or b.endswith(".bzl") or b.endswith(".bazel")
            or b.endswith(".lock"))


def anchor_path(path):
    if (path in FAMILY_WORKFLOWS or path in LEGACY_WORKFLOWS
            or path in {"BUILD.bazel", "MODULE.bazel", "tests/BUILD.bazel"}):
        return True
    if "/" not in path and build_policy(path):
        return True
    if path.startswith("tests/consumer/") or path.startswith(FAMILY):
        return build_policy(path) or path.endswith((".py", ".sh"))
    return False


def inventory(revision):
    require(SHA.fullmatch(revision) is not None)
    require(git("rev-parse", "--verify", revision + "^{commit}").decode("ascii").strip() == revision)
    raw = git("ls-tree", "-r", "-z", "--full-tree", revision)
    records = raw.split(b"\0")
    require(records[-1] == b"" and len(records) - 1 <= MAX_TREE)
    result = {}
    for row in records[:-1]:
        meta, name = row.split(b"\t", 1)
        mode, kind, oid = meta.decode("ascii").split(" ")
        path = name.decode("ascii")
        require(valid_path(path) and path not in result and SHA.fullmatch(oid) is not None)
        require((mode in REGULAR and kind == "blob") or (mode == "120000" and kind == "blob")
                or (mode == "160000" and kind == "commit"))
        result[path] = (mode, oid)
    return result


def exact_diff(base, head, left, right):
    # No rename similarity heuristic or three-dot merge-base approximation.
    # A rename emits its old path deletion AND new path addition. Verify
    # statuses and both modes/blob IDs against the complete committed trees.
    data = git("diff", "--raw", "--abbrev=40", "-z", "--no-renames",
               "--no-ext-diff", "--no-textconv", "--ignore-submodules=none",
               base, head, "--")
    fields = data.split(b"\0")
    require(fields[-1] == b"" and (len(fields) - 1) % 2 == 0
            and (len(fields) - 1) // 2 <= MAX_DIFF)
    changed = set()
    for i in range(0, len(fields)-1, 2):
        header, name = fields[i:i+2]
        row = re.fullmatch(rb":([0-9]{6}) ([0-9]{6}) ([0-9a-f]{40}) ([0-9a-f]{40}) ([AMD])", header)
        require(row is not None)
        old_mode, new_mode, old_sha, new_sha, status = (w.decode("ascii") for w in row.groups())
        path = name.decode("ascii")
        require(valid_path(path) and path not in changed)
        require(old_mode in REGULAR | {"000000"} and new_mode in REGULAR | {"000000"})
        old = None if old_mode == "000000" else (old_mode, old_sha)
        new = None if new_mode == "000000" else (new_mode, new_sha)
        require((old_sha == ZERO) == (old is None) and (new_sha == ZERO) == (new is None))
        require(old == left.get(path) and new == right.get(path) and old != new)
        require(status == ("A" if old is None else "D" if new is None else "M"))
        # A regular-file executable-bit change may alter a script or build
        # input; never narrow its scope based on suffix.
        require(old is None or new is None or old_mode == new_mode)
        changed.add(path)
    require(changed == {p for p in set(left) | set(right) if left.get(p) != right.get(p)})
    return sorted(changed)


def full(reason):
    return {"gates": dict.fromkeys(GATES, True), "root_safe": False,
            "full": True, "reason": reason}


def optional_root(path):
    for root in OPTIONAL_ROOTS:
        if path.startswith(root + "/"):
            return root
    return None


def owner(path):
    # "docs" has no input edge to these package gates. Root README's
    # consumer sample is independently checked by the legacy classifier.
    if (not valid_path(path) or build_policy(path)
            or path.startswith((".github/", "scripts/", "tools/rattle-lint/", "tools/api/"))
            or path.startswith(("packages/fang-openssl-backend/", "packages/fang-openssl35/",
                                "packages/fang-tls-openssl/", "packages/fang-crypto/"))
            or "/ci/" in path or "/provenance/" in path
            or path.rsplit("/", 1)[-1] == "expected-axioms.txt"):
        return None
    basename = path.rsplit("/", 1)[-1].lower()
    if (basename.startswith(("check_", "check-"))
            and any(word in basename for word in ("proof", "graph", "verdict", "policy", "axiom"))):
        return None
    if ((path in {"README.md", "CHANGELOG.md", "PLAN.md", "LICENSE"})
            or (path.startswith(("docs/", "site/")) and path.endswith((".md", ".mdx")))):
        return "docs"
    root = optional_root(path)
    if root is None:
        return None
    if PurePosixPath(path).suffix not in ORDINARY_SUFFIX:
        return None
    if path.endswith((".md", ".mdx")):
        return "docs"
    if root == "packages/fang-protobuf":
        return "protobuf"
    if root == "packages/fang-grpc":
        if path.startswith(root + "/example/"):
            return "grpc_example"
        if path.startswith(root + "/server/"):
            return "grpc_server"
        return "grpc_shared"
    if root == "tools/fang-protoc":
        return "protoc"
    return "other_optional"


def classify(paths):
    # Closure over module inputs -> actual consuming gate roots, including
    # generated protoc source (source generator + schema + protobuf module).
    nodes = set()
    for path in paths:
        node = owner(path)
        if node is None:
            return full("unknown-or-shared")
        if node not in ("docs", "other_optional"):
            nodes.add(node)
    pending = list(nodes)
    while pending:
        for dep in DEPENDENTS[pending.pop()]:
            if dep not in nodes:
                nodes.add(dep)
                pending.append(dep)
    enabled = set().union(*(OWN_GATES[node] for node in nodes))
    return {"gates": {gate: gate in enabled for gate in GATES},
            "root_safe": True, "full": False, "reason": "exact-independent-inputs"}


def plan(base, head, expected=ANCHORS):
    try:
        # A diverged base is not the same tested input pair. Do not infer
        # unaffected gates from a merge base that omits newer master files.
        require(SHA.fullmatch(base) is not None and SHA.fullmatch(head) is not None)
        git("merge-base", "--is-ancestor", base, head)
        left, right = inventory(base), inventory(head)
        paths = exact_diff(base, head, left, right)
        decision = classify(paths)
        if decision["full"]:
            return decision
        for tree in (left, right):
            actual = {p: tree[p] for p in tree if anchor_path(p)}
            require(actual == expected)
        # Even a regular addition/deletion/rename is bound to the exact
        # two trees. Nonregular objects, unrepresentable names, mode
        # changes, untrusted policy and missing anchors all run full.
        return decision
    except (ValueError, KeyError, TypeError, UnicodeError, OSError, subprocess.SubprocessError):
        return full("unusable-or-stale-dependency-evidence")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("head")
    args = parser.parse_args()
    decision = plan(args.base, args.head)
    for name in GATES:
        print(name + "=" + str(decision["gates"][name]).lower())


if __name__ == "__main__":
    main()
