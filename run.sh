set -euo pipefail
mkdir out; exec > >(tee out/log) 2>&1
date -u; cat revision; uname -r; lscpu; lscpu -e
echo "839b8bdb0ac62e89e660cdc64519bdfb24b307be6f38b66c946883fa705a022c  h2_server" | sha256sum -c
sha256sum benchmarks/*.py > out/inputs.sha
python3 -I -B -m unittest discover -s benchmarks -p 'test_h2*.py'
python3 -B - <<'P'
# Short smoke run: a whole lifetime of 4 and 16 open connections must finish before the long plan starts.
import sys; sys.path.insert(0, "benchmarks")
from pathlib import Path
import h2_paced as p
for case in list({c.name: c for *_, c in p.persistent()}.values()):
    row = p.sample(str(Path("h2_server").resolve()), case, "split", Path(f"out/smoke-{case.name}.stderr"))
    print("smoke", case.name, row["errors"], {k: v for k, v in row.get("metrics", {}).items() if k != "latency_ns"}, flush=True)
    assert not row["errors"], "smoke failed"
P
nproc; uptime
python3 -I -B benchmarks/h2_paced.py --persistent --provenance provenance h2_server out/open
rm -r out/open-copies
uptime; cat out/open/summary.md; sha256sum out/open/*.json* > out/results.sha; date -u
