"""Measure reader CPU, throughput and process high-water RSS per cell."""

import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure import ROOT, emit, identity, sync


MIB = 1024 * 1024
BINARY = ROOT / "bazel-bin/multipart_input"


def main():
    signal.signal(signal.SIGALRM, sync.timeout)
    identity(BINARY)
    for size, n in ((4096, 256), (32768, 64), (MIB, 8), (16 * MIB, 2)):
        cells = [("stream", chunk) for chunk in (512, 8192, 65536)]
        if size <= 32768:
            cells.insert(0, ("buffered", 0))
        for trial in range(4):
            order = cells if trial % 2 == 0 else cells[::-1]
            for position, (mode, chunk) in enumerate(order):
                values = sync.sample(BINARY, str(chunk), size, mode, n)
                cpu = values["cpu_ns_per_op"]
                if cpu is None:
                    raise ValueError("insufficient CPU time for this cell")
                emit("multipart", size_bytes=size, chunk_bytes=chunk or None, mode=mode,
                     trial=trial, position=position, n=n, cpu_ms_per_mib=cpu * MIB / (size * 1e6),
                     mib_per_s=values["ops_per_s"] * size / MIB, **values)
    emit("complete")


if __name__ == "__main__":
    main()
