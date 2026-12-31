"""Pass the optimized executor_bench executable on the Linux runner."""

import itertools
import math
import os
import subprocess
import sys
import tempfile


print("clients,load,queue,completed_per_second,p99_wait_us,cpu_ms,peak_rss_kib,rejected,contended")
for clients, load, queue in itertools.product(("1", "4", "16"), ("steady", "saturated"), ("local", "executor", "waiting")):
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen([sys.argv[1], queue, clients, load], stdout=output) as child:
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
            if child.returncode:
                raise RuntimeError(child.returncode)
        output.seek(0)
        elapsed, refused, contended = map(int, output.readline().split())
        waits = sorted(map(int, output))
    if not waits:
        raise RuntimeError("no handler started")
    p99 = waits[math.ceil(0.99 * len(waits)) - 1]
    print(clients, load, queue, len(waits) * 1e9 / elapsed, p99 / 1000,
          (usage.ru_utime + usage.ru_stime) * 1000, usage.ru_maxrss, refused, contended, sep=",")
