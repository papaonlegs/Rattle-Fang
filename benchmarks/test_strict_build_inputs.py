"""Hosted-only finite source/projection admission controls."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parent))
import strict_build_inputs as source


class StrictSource(unittest.TestCase):
    def test_reviewed_workload_matches_harness_and_runtime_pins(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/controlled-benchmark-verified.yml").read_text()
        self.assertIn('strict_build_inputs.py check-client --repo "$GITHUB_WORKSPACE" --revision "$GITHUB_SHA"', workflow)
        with tempfile.TemporaryDirectory() as temp:
            checkout = Path(temp)
            prefix = Path("benchmarks/client")
            shutil.copytree(root / prefix, checkout / prefix, ignore=shutil.ignore_patterns("__pycache__"))
            rows = {str(prefix / path.name): ("100755" if path.stat().st_mode & 0o111 else "100644", "blob",
                                            source.git_blob(source.regular(path)))
                    for path in (checkout / prefix).iterdir()}
            self.assertEqual(set(source.checked_client(checkout, rows)), set(rows))
            extra = checkout / prefix / "extra.c"
            extra.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "unexpected native client inputs"):
                source.checked_client(checkout, rows)
            extra.unlink()
            path = prefix / "main.c"
            (checkout / path).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "actual final source bytes"):
                source.checked_client(checkout, rows)
            rows[str(path)] = ("100644", "blob", source.git_blob(b"changed"))
            with self.assertRaisesRegex(ValueError, "wrong pinned native client tree"):
                source.checked_client(checkout, rows)

    def test_exact_mode_blob_and_original_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "src").mkdir()
            file = root / "src" / "lib.rt"
            good = b"synthetic immutable source\n"
            file.write_bytes(good)
            rows = {"src/lib.rt": ("100644", "blob", source.git_blob(good))}
            identity = source.checked(root, rows, "src/lib.rt")
            self.assertEqual(identity, {"repo_path": "src/lib.rt", "links": [],
                "resolved": {"path": "src/lib.rt", "git_blob": source.git_blob(good), "mode": "100644"},
                "git_blob": source.git_blob(good), "mode": "100644", **source.digest(good)})
            with self.assertRaises(ValueError):
                source.checked(root, rows, "src/lib.rt", source.git_blob(b"wrong pin"))
            file.write_bytes(b"synthetic changed")
            with self.assertRaises(ValueError):
                source.checked(root, rows, "src/lib.rt")
            file.write_bytes(good)
            file.chmod(0o755)
            with self.assertRaises(ValueError):
                source.checked(root, rows, "src/lib.rt")
            file.chmod(0o644)
            with self.assertRaises(ValueError):
                source.checked(root, {"src/lib.rt": ("120000", "blob", source.git_blob(good))}, "src/lib.rt")
            other = root / "other"
            file.rename(other)
            file.symlink_to(other)
            with self.assertRaises(ValueError):
                source.checked(root, rows, "src/lib.rt")
            file.unlink()
            file.write_bytes(good)
            (root / "src").rename(root / "detached")
            (root / "src").symlink_to(root / "detached", target_is_directory=True)
            with self.assertRaises(ValueError):
                source.checked(root, rows, "src/lib.rt")
            with self.assertRaises(ValueError):
                source.safe_path(root, "../other")
            with self.assertRaises(ValueError):
                source.safe_path(root, "/src/lib.rt")

    def test_tracked_link_resolution_and_rejections(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "src").mkdir()
            (root / "real").mkdir()
            contents = b"pinned ordinary source\n"
            (root / "real" / "value.rt").write_bytes(contents)
            (root / "src" / "alias.rt").symlink_to("../real/value.rt")
            (root / "whole").symlink_to("real", target_is_directory=True)
            rows = {
                "real/value.rt": ("100644", "blob", source.git_blob(contents)),
                "src/alias.rt": ("120000", "blob", source.git_blob(b"../real/value.rt")),
                "whole": ("120000", "blob", source.git_blob(b"real")),
            }
            first, linked = source.resolved_pinned(root, rows, "src/alias.rt", True)
            self.assertEqual(first, contents)
            self.assertEqual(linked["links"], [{"path": "src/alias.rt", "mode": "120000",
                "git_blob": rows["src/alias.rt"][2], "target": "../real/value.rt"}])
            self.assertEqual(linked["resolved"]["path"], "real/value.rt")
            second, directory_alias = source.resolved_pinned(root, rows, "whole/value.rt", True)
            self.assertEqual(second, contents)
            self.assertEqual(directory_alias["links"][0]["path"], "whole")
            with self.assertRaises(ValueError):
                source.resolved_pinned(root, rows, "src/alias.rt", False)
            (root / "src" / "alias.rt").unlink()
            (root / "src" / "alias.rt").symlink_to("../real/missing.rt")
            with self.assertRaises(ValueError):  # exact original Git link blob rejects change
                source.resolved_pinned(root, rows, "src/alias.rt", True)
            for target in ("../../outside", "/tmp/outside", "../real/missing.rt", "alias.rt"):
                (root / "src" / "alias.rt").unlink()
                (root / "src" / "alias.rt").symlink_to(target)
                mutated = {**rows, "src/alias.rt": ("120000", "blob", source.git_blob(target.encode()))}
                with self.subTest(target=target), self.assertRaises(ValueError):
                    source.resolved_pinned(root, mutated, "src/alias.rt", True)
            (root / "src" / "alias.rt").unlink()
            (root / "src" / "alias.rt").symlink_to("../real/value.rt")
            (root / "real" / "value.rt").write_bytes(b"changed final bytes")
            with self.assertRaises(ValueError):
                source.resolved_pinned(root, rows, "src/alias.rt", True)
            (root / "real" / "value.rt").write_bytes(contents)
            (root / "real" / "value.rt").chmod(0o755)
            with self.assertRaises(ValueError):
                source.resolved_pinned(root, rows, "src/alias.rt", True)
            (root / "real" / "value.rt").chmod(0o644)
            (root / "real" / "value.rt").unlink()
            (root / "real" / "value.rt").symlink_to("../src/alias.rt")
            with self.assertRaises(ValueError):  # final tracked regular leaf must stay regular
                source.resolved_pinned(root, rows, "src/alias.rt", True)

    def test_strict_json_and_source_recipe_identity(self):
        self.assertEqual(source.exact_json(b'{"bytes":1}'), {"bytes": 1})
        for bad in (b'{"bytes":1,"bytes":2}', b'{"value":NaN}', b'{"value":Infinity}',
                    b'{"value":1e309}', b'{"value":-1e309}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                source.exact_json(bad)
        self.assertEqual(source.BUILD.count(b"fallback = False"), 1)
        self.assertEqual(source.BUILD.count(b"o3 = True"), 1)
        self.assertEqual(source.BUILD.count(b"proved = True"), 1)
        self.assertIn(b'name = "fang_server"', source.BUILD)
        self.assertIn(b'root = "fang_server.rt"', source.BUILD)
        self.assertIn(b'path = "../revision"', source.MODULE)
        self.assertEqual(source.git_blob(source.BAZEL), source.FANG_FIXED[".bazelversion"])

    def test_exact_manifest_source_and_no_nested_package(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "src").mkdir()
            (root / "proofs").mkdir()
            data = {"src/lib.rt": b"synthetic source\n", "proofs/Lib.antt": b"synthetic proof\n"}
            rows = {}
            for name, value in data.items():
                (root / name).write_bytes(value)
                rows[name] = ("100644", "blob", source.git_blob(value))
            got = source.crate_manifest(root, rows, "")
            self.assertEqual(set(got["sources"]), {"src/lib.rt"})
            self.assertEqual(set(got["proofs"]), {"proofs/Lib.antt"})
            for bad in ("src/subpackage/BUILD.bazel", "proofs/fixture.txt"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    source.crate_manifest(root, {**rows, bad: ("100644", "blob", source.git_blob(b"bad"))}, "")


if __name__ == "__main__":
    unittest.main()
