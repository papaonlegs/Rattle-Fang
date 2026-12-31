"""Cross-check synthetic documents against the Ubuntu 24.04 CPython TOML parser."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tomllib


def rows(table, prefix=""):
    for name, value in table.items():
        key = prefix + name
        if type(value) is dict:
            yield from rows(value, key + ".")
        elif type(value) is bool:
            yield f"{key}\tb\t{str(value).lower()}"
        elif type(value) is int:
            yield f"{key}\ti\t{value}"
        elif type(value) is str:
            yield f"{key}\tt\t{value}"
        elif type(value) is list:
            yield f"{key}\ta\t{len(value)}"
            for item in value:
                if type(item) is not str:
                    raise TypeError("expected a string list")
                yield f"{key}\ts\t{item}"
        else:
            raise TypeError("unexpected oracle type")


def documents():
    yield ""
    yield 'host="127.0.0.1"\nport=8888\nopen_registration=false\n[metrics]\nenable=true\nport=9090'
    yield 'trusted_proxies=["192.0.2.0/24", "2001:db8::/32",]\n[db_settings]\nmax_connections=2'
    yield 'auto_sync=false\n[meta]\ndb_path="demo"\n[sync]\nmode="full"\n[daemon]\nenabled=false'
    yield 'a.b.c.d="тест"\nkeys=["", "#,]", "x=y", "x=y"]\n[other]\nn=9223372036854775807'
    yield '[a.b]\nc=1\n[a]\nd=true\n[a.e]\nf="area"'
    yield 'a.b=1\nother=[]\na.c=2'
    yield 'a=["x", "y"]\r\n[ b.c ] # table\r\nflag=false'
    for count in range(33):
        labels = ",".join(f'"label {index}"' for index in range(count))
        yield f'group.labels=[{labels}]\ngroup.count={count}\nname="demo # {count}"'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="use a non-CI interpreter for diagnostics")
    args = parser.parse_args()
    pinned = sys.implementation.name == "cpython" and sys.version_info[:3] == (3, 12, 3)
    if not pinned and (not args.local or os.getenv("GITHUB_ACTIONS")):
        raise SystemExit("use /usr/bin/python3 on Ubuntu 24.04 (CPython 3.12.3)")
    binary = Path("bazel-bin/structured_consumer").resolve()
    for number, document in enumerate(documents(), start=1):
        expected = list(rows(tomllib.loads(document)))
        result = subprocess.run([binary, document], check=True, capture_output=True,
                                encoding="utf-8", timeout=5)
        # Compare grouped paths independently of TOML's table traversal order.
        # Array elements retain their order under the stable sort.
        def key(row):
            return row.partition("\t")[0]
        if sorted(expected, key=key) != sorted(result.stdout.splitlines(), key=key):
            raise RuntimeError(f"consumer disagrees with tomllib on fixture {number}")
    print(f"CPython {sys.version.split()[0]} tomllib matched {number} documents (pinned={pinned})")


if __name__ == "__main__":
    main()
