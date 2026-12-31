"""Run against the isolated backend with more than 100 available sessions.

usage: transaction_bench.py BINARY [API WORKLOAD...]

Compare direct and managed transactions. With an API, compare it with managed
scoped transactions on the given workloads instead.
"""

import itertools
import resource
import subprocess
import sys


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


modes, workloads, apis = ("strict", "scoped"), ("single", "batch", "mixed"), ("direct", "managed")
if len(sys.argv) > 2:
    modes, workloads, apis = ("scoped",), sys.argv[3:], ("managed", sys.argv[2])
print("pool,mode,workload,api,exchanges,resets,hits,client_cpu_us_op,p99_us")
for slots, mode, workload in itertools.product(("1", "100"), modes, workloads):
    baseline = None
    for api in apis:
        before = cpu()
        result = subprocess.check_output([sys.argv[1], slots, mode, api, workload], text=True, timeout=300)
        cost = cpu() - before
        rows = [list(map(int, row.split())) for row in result.splitlines()]
        assert len(rows) == 1000
        exchanges, resets, hits, elapsed = zip(*rows)
        observed = sum(exchanges), sum(resets), sum(hits)
        if baseline is None:
            baseline = observed
        # A variant can save exchanges, but not add a reset or lose a read hit.
        assert baseline[1:] == observed[1:]
        assert baseline[0] == observed[0] or (len(sys.argv) > 2 and observed[0] < baseline[0])
        print(slots, mode, workload, api, *observed, cost * 1000, sorted(elapsed)[989] / 1000, sep=",")
