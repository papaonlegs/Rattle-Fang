set -euo pipefail
mkdir out; exec > >(tee out/log) 2>&1
echo "839b8bdb0ac62e89e660cdc64519bdfb24b307be6f38b66c946883fa705a022c  h2_server" | sha256sum -c
python3 -I -B -m unittest discover -s benchmarks -p 'test_h2*.py' 2>&1 | tail -3
for i in 1 2 3 4; do cp h2_server s$i; done
python3 -I -B benchmarks/h2_paced.py --persistent s1 s2 s3 s4 out/open | tail -2
python3 -I -B benchmarks/h2_paced.py --replay out/open
cp -r out/open bad; rm bad/end.json
if python3 -I -B benchmarks/h2_paced.py --replay bad 2>/dev/null; then echo "ACCEPTED AN UNFINISHED RUN"; exit 1; else echo "refused, unfinished"; fi
python3 -B bad.py | grep -v "^[0-9]"
rm -r out/open-copies out/hidden-copies
sed -n 1,5p out/open/summary.md | cut -c1-420
python3 -c 'import json; m = json.load(open("out/open/metadata.json")); print({k: m[k] for k in ("boot", "group", "cpu_limits", "affinity", "machine", "run")})'
time python3 mut.py benchmarks/h2_paced.py test_h2_paced.py require
