"""Run the actual Rattle foreign image under a small descriptor limit."""
from pathlib import Path
import resource
import subprocess
import tempfile


def limits():
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, hard))


with tempfile.TemporaryDirectory() as name:
    root = Path(name).resolve()
    subprocess.run(["./bazel-bin/storage", root], check=True, timeout=30, preexec_fn=limits)
    objects = {entry.name: entry.read_bytes() for entry in root.iterdir()}
    if objects not in ({"object-1": b"abcdef", "object-2": b"left"},
                       {"object-1": b"abcdef", "object-2": b"right"}):
        raise SystemExit("storage mismatch or leaked staging object")
    if any(entry.stat().st_mode & 0o7777 != 0o400 for entry in root.iterdir()):
        raise SystemExit("unexpected publication mode")
