"""Assemble the comparison in an empty scratch workspace on the Linux runner."""

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile


HERE = Path(__file__).resolve().parent
PACKAGES = HERE.parents[1]
FANG = PACKAGES.parent
FORGE = "4619a1422b8c93291a7da035fead59bb277fcddf"
PROCESS = "1d1ea2f641ecc63ecd9c342c7a3858265c6695aa"
RATTLE = "3237c1496bb7566637d2bacf51c67d8c984d4e56"


def revision(repo):
    return subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"],
                                   timeout=10, text=True).strip()


def build(work, forge, process, provider="system"):
    rattle = Path(os.environ["RATTLE_WORKSPACE"]).resolve()
    # setup-rattle may unpack verified sources without a .git directory.
    pin = os.environ.get("RATTLE_COMMIT") or revision(rattle)
    if pin != RATTLE or not (rattle / "MODULE.bazel").is_file():
        raise ValueError("unexpected Rattle checkout")
    if revision(process) != PROCESS:
        raise ValueError("unexpected rattle-process checkout")

    # Read only committed files. Neither checkout is a Bazel output directory.
    data = subprocess.check_output(["git", "-C", forge, "archive", FORGE, "forge_git",
                                    "forge_git_http"], timeout=30)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(work, filter="data")
    access = work / "forge_access"
    (access / "src").mkdir(parents=True)
    shutil.copyfile(HERE / "access.rt", access / "src/lib.rt")
    (access / "BUILD.bazel").write_text("""
load("@rattle//bazel:rules.bzl", "rattle_library")
rattle_library(
    name = "forge_access",
    deps = ["@rattle//library/std"],
    visibility = ["//visibility:public"],
)
""")
    shutil.copyfile(work / "forge_git_http/src/basic.rt", work / "basic.rt")
    shutil.copyfile(HERE / "server.rt", work / "server.rt")
    shutil.copyfile(HERE / "targets.bazel", work / "BUILD.bazel")
    shutil.copyfile(HERE.parent / ".bazelrc", work / ".bazelrc")
    shutil.copyfile(FANG / ".bazelversion", work / ".bazelversion")
    template = (HERE.parent / "MODULE.bazel").read_text()
    toolchain = template[template.index('bazel_dep(name = "rattle")'):]
    if RATTLE not in toolchain:
        raise ValueError("transport and benchmark Rattle pins differ")
    with (work / "MODULE.bazel").open("w") as module:
        module.write('module(name = "transport_comparison", version = "0.1.0")\n')
        for name, path in {
            "fang": FANG,
            "rattle_process": process,
            "fang_git_http": HERE.parent,
            "fang_process_stream": PACKAGES / "fang-process-stream",
            "fang_tls_openssl": PACKAGES / "fang-tls-openssl",
            "fang_openssl_backend": PACKAGES / "fang-openssl-backend",
        }.items():
            version = {"fang": "0.2.1", "rattle_process": "0.2.0"}.get(name, "0.1.0")
            module.write(f'bazel_dep(name = "{name}", version = "{version}")\n')
            module.write(f'local_path_override(module_name = "{name}", path = {json.dumps(str(path))})\n')
        module.write(toolchain)
    subprocess.run([
        "bazel", "--batch", "build", f"--override_module=rattle={rattle}",
        "--disk_cache=" + str(Path.home() / ".cache/rattle-proofs"),
        "--sandbox_default_allow_network=false", f"--@fang_openssl_backend//:mode={provider}",
        "//:transport",
    ], cwd=work, stdout=sys.stderr, timeout=1800, check=True)
    binary = work / "bazel-bin/transport"
    ledger = (binary.parent / "transport.verdict.axioms").read_text()
    for symbol in ("rattle_process", "fang_tls_openssl"):
        if f"axiom {symbol}::ffi::" not in ledger:
            raise RuntimeError(f"missing foreign verdict for {symbol}")
    print(ledger, file=sys.stderr)
    return binary
