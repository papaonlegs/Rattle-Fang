"""Hosted exact strict controlled build-pair evidence finalizer.

The measurement driver stays unchanged. This gate keeps the companion
identity independent of that driver's historical schema and refuses
asymmetric source/recipe/compiler settings or missing physical images.
"""
import argparse
import hashlib
from pathlib import Path
import re
import stat
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from strict_build_inputs import canonical_json, exact_json, digest, regular, require, write_new
from strict_graph import CONTROL_NAMES

FILES = {"source.json", "graph.json", "projection.json", "image.json", "cquery.txt",
         "original.BUILD.bazel", "original.MODULE.bazel", "original.fang_server.rt",
         "overlay.BUILD.bazel", "overlay.MODULE.bazel", "overlay.fang_server.rt", "overlay.bazelversion",
         "verdict.elf", "published.elf"}
MAX_FILE = 128 * 1024 * 1024
MAX_TOTAL = 512 * 1024 * 1024


def arm(directory, rev, expected_tree, bins):
    require(directory.is_dir() and not directory.is_symlink() and
            {path.name for path in directory.iterdir()} == FILES, "wrong exact strict arm evidence inventory")
    contents = {}
    total = 0
    for name in sorted(FILES):
        path = directory / name
        require(stat.S_ISREG(path.lstat().st_mode) and not path.is_symlink()
                and 0 < path.stat().st_size <= MAX_FILE, "invalid strict evidence file")
        data = regular(path)
        # No raw action environment or generic logs; the signed graph
        # projection retains exact selected commands only. Fail closed on
        # accidental known credential marker before uploading.
        require(not re.search(rb"(?i)(github_pat_|ghp_[A-Za-z0-9]|xox[baprs]-|-----BEGIN .*PRIVATE KEY)",
                              data), "unexpected sensitive proof evidence")
        contents[name] = data
        total += len(data)
    source = exact_json(contents["source.json"])
    graph = exact_json(contents["graph.json"])
    image = exact_json(contents["image.json"])
    require((source["revision"], graph["revision"], image["revision"]) == (rev,) * 3 and
            (source["tree"], graph["tree"], image["tree"]) == (expected_tree,) * 3,
            "wrong exact strict arm revision/tree")
    require(graph["explicit_no_fallback"] is True and tuple(graph["negative_controls"]) == CONTROL_NAMES and
            graph["projection_sha256"] == digest(contents["projection.json"])["sha256"]
            and image["graph_sha256"] == graph["raw_graph_sha256"]
            and image["source_manifest_sha256"] == digest(contents["source.json"])["sha256"],
            "graph/image/source evidence identity differs")
    require(contents["cquery.txt"].decode("utf-8").splitlines() == [graph["published"]],
            "wrong actual selected cquery executable")
    for filename, key in (("original.BUILD.bazel", "benchmarks/BUILD.bazel"),
                          ("original.MODULE.bazel", "benchmarks/MODULE.bazel"),
                          ("original.fang_server.rt", "benchmarks/fang_server.rt")):
        require(digest(contents[filename]) == {k: source["fixed_fang"][key][k] for k in ("bytes", "sha256")},
                "retained original benchmark bytes differ")
    for name, key in (("overlay.BUILD.bazel", "BUILD.bazel"), ("overlay.MODULE.bazel", "MODULE.bazel"),
                      ("overlay.fang_server.rt", "fang_server.rt"), ("overlay.bazelversion", ".bazelversion")):
        require(digest(contents[name]) == {k: source["overlay"][key][k] for k in ("bytes", "sha256")},
                "retained scratch recipe bytes differ")
    executable = regular(bins / rev)
    actual = digest(executable)
    require(contents["verdict.elf"] == contents["published.elf"] == executable
            and not (directory / "verdict.elf").samefile(directory / "published.elf")
            and actual == image["verdict"] == image["published"] == image["installed"] and
            executable.startswith(b"\x7fELF") and 0 < len(executable) <= MAX_FILE,
            "retained actual image differs from strict verdict/publication")
    # Keep one exact original image per revision, not the four temporary
    # copies used by the separately verified measurement driver.
    write_new(directory / "fang_server.elf", executable)
    total += len(executable)
    return source, image, {name: digest(data) for name, data in contents.items()} | {
        "fang_server.elf": actual}, total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "attempt", "harness", "harness-tree", "base", "base-tree", "head", "head-tree", "profile"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--proof-dir", type=Path, required=True)
    parser.add_argument("--bin-dir", type=Path, required=True)
    args = parser.parse_args()
    require(all(re.fullmatch(r"[1-9][0-9]*", value) for value in (args.run, args.attempt))
            and all(re.fullmatch(r"[0-9a-f]{40}", value) for value in
                    (args.harness, args.harness_tree, args.base, args.base_tree, args.head, args.head_tree))
            and args.base != args.head and args.profile in ("new-tcp", "keep-alive"),
            "wrong exact strict pair/run identity")
    require({p.name for p in args.proof_dir.iterdir()} == {"base", "head"},
            "unexpected proof companion inventory")
    left, a, fa, ba = arm(args.proof_dir / "base", args.base, args.base_tree, args.bin_dir)
    right, b, fb, bb = arm(args.proof_dir / "head", args.head, args.head_tree, args.bin_dir)
    require(left["fixed_fang"] == right["fixed_fang"] and left["overlay"] == right["overlay"]
            and left["rattle"] == right["rattle"] and a["compiler"] == b["compiler"]
            and a["generated_call_table_bytes"] == b["generated_call_table_bytes"],
            "asymmetric strict benchmark inputs/compiler")
    client = regular(args.bin_dir / "client")
    require(0 < len(client) <= MAX_FILE and client.startswith(b"\x7fELF")
            and ba + bb + len(client) <= MAX_TOTAL, "invalid bounded companion image inventory")
    write_new(args.proof_dir / "client.elf", client)
    result = {"schema": "strict-controlled-pair-2", "run_id": args.run, "run_attempt": args.attempt,
              "harness": args.harness, "harness_tree": args.harness_tree, "profile": args.profile,
              "base": args.base, "base_tree": args.base_tree, "head": args.head, "head_tree": args.head_tree,
              "compiler": a["compiler"], "overlay": left["overlay"],
              "files": {"base": fa, "head": fb, "client.elf": digest(client)},
              "binaries": {"base": a["installed"], "head": b["installed"], "client": digest(client)},
              "identical_builds": a["installed"] == b["installed"],
              "explicit_proof_strict": True}
    write_new(args.proof_dir / "pair.json", canonical_json(result))
    print("Both exact strict controlled images and source/graph evidence bound", flush=True)


if __name__ == "__main__":
    main()
