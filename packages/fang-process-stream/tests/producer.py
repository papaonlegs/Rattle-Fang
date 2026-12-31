"""Run as an isolated child in a disposable directory."""

import os
from pathlib import Path
import sys
import time

mode = sys.argv[1]
assert os.read(0, 1) == b""
if mode == "short":
    os.write(1, b"\x00")
    while not Path("continue").exists():
        time.sleep(0.01)
    os.write(1, b"ab\xffc")
elif mode in ("partial", "early", "long"):
    os.write(1, b"abc")
    if mode == "partial":
        sys.exit(9)
elif mode in ("silent", "wait", "cancel"):
    if mode == "wait":
        os.close(1)
    time.sleep(30)
elif mode == "large":
    for _ in range(2048):
        sys.stdout.buffer.write(b"x" * 65536)
    sys.stdout.buffer.flush()
    Path("drained").touch()
else:
    assert mode == "empty"
