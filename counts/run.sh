set -euo pipefail
mkdir out; exec > >(tee out/log) 2>&1
date -u; lscpu | head -20; uname -r
echo "1f59d7806b8e98bf5e54ca06adb6f561a6345a5ed8825a96c210cf2f79118f00  h2_server_counting" | sha256sum -c
sha256sum benchmarks/h2_p*.py count.py > out/inputs.sha
python3 -I -B count.py
date -u
