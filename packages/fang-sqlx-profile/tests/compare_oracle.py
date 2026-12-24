"""Independent stdlib CRC and exact pinned Atuin source/statement-span witness.

Only hosted CI invokes this fixture. It reads pinned public upstream source;
no SQL, reference binary, migration or DB is executed. All SHA computation
is Python hashlib; the native fixture only checks exact bytes/provider calls.
"""
from pathlib import Path
import hashlib
import json
import re
import subprocess
import sys
import zlib

PACKAGE = Path(__file__).resolve().parents[1]
PIN = "d57805f70157da858c3d7fb6644315cc7720f1dc"
ROOT = "crates/atuin-server/src/db/postgres/migrations"
MULTIPLIER = 0x3D32AD9E

def crc_witness(binary):
    names = [
        "", "123456789", "postgres", "Atuin", "atuin", "x", " x ", "á",
        "é" * 31 + "x", "é" * 32, "x" * 63, "x" * 64, "☃" * 21,
        "☃" * 21 + "x", "Straße", "数据库", "e\u0301", "\u00e9",
    ]
    # Deterministic varied ASCII bytes and lengths; no shared native CRC code.
    for seed in range(256):
        names.append("".join(chr(32 + ((seed * 19 + i * 31) % 95))
                             for i in range(1 + seed % 63)))
    observed = subprocess.check_output(
        [str(binary), "crc", *names], timeout=30
    ).decode("ascii").splitlines()
    expected = []
    for name in names:
        raw = name.encode("utf-8")
        expected.append(str(zlib.crc32(raw) * MULTIPLIER)
                        if 1 <= len(raw) <= 63 else "reject")
    assert observed == expected, "native SQLx namespace differs from stdlib CRC32"
    assert zlib.crc32(b"123456789") == 0xCBF43926
    assert (2**32 - 1) * MULTIPLIER == 4409777878238843490 < 2**63
    print(f"Independent UTF-8/length/CRC lock witness passed: {len(names)} names")

def source_witness(binary, checkout):
    got = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], timeout=10, text=True
    ).strip()
    assert got == PIN, "unexpected reference checkout"
    reference = checkout / ROOT
    manifest = json.loads((PACKAGE / "tests/upstream-spans.json").read_text(
        encoding="utf-8"))
    assert manifest["upstream"]["commit"] == PIN
    assert manifest["upstream"]["path"] == ROOT
    assert manifest["sqlx"]["version"] == "0.9.1"
    files = manifest["files"]
    assert manifest["file_count"] == len(files) == 22
    assert sorted(p.name for p in reference.glob("*.sql") if p.is_file()) == [
        item["filename"] for item in files]
    # Pass exact decoded source as one argv element (verified UTF-8, no NUL).
    native = [str(binary), "manifest", str(len(files))]
    total, span_total, previous = 0, 0, 0
    for item in files:
        filename = item["filename"]
        match = re.fullmatch(r"([0-9]+)_(.+)\.sql", filename)
        assert match is not None
        version = int(match.group(1))
        description = match.group(2).replace("_", " ")
        assert version == item["version"] > previous
        assert description == item["description"]
        previous = version
        raw = (reference / filename).read_bytes()
        assert len(raw) == item["bytes"] and 1 <= len(raw) <= 65536
        assert b"\0" not in raw
        source = raw.decode("utf-8")
        assert source.encode("utf-8") == raw
        assert not raw.startswith(b"-- no-transaction") and not item["no_transaction"]
        checksum = hashlib.sha384(raw).hexdigest()
        assert checksum == item["sha384"]
        git_blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        assert git_blob == item["git_blob_sha1"]
        spans = item["spans"]
        assert 1 <= len(spans) <= 64
        native.extend([str(version), description, source, checksum, str(len(spans))])
        cursor = 0
        for ordinal, span in enumerate(spans, 1):
            start, end = span["start_byte"], span["end_byte_exclusive"]
            assert span["ordinal"] == ordinal and start == cursor < end <= len(raw)
            fragment = raw[start:end]
            assert len(fragment) == span["bytes"]
            assert fragment.decode("utf-8").encode("utf-8") == fragment
            span_hash = hashlib.sha384(fragment).hexdigest()
            assert span_hash == span["sha384"]
            native.extend([str(start), str(end), span_hash])
            cursor = end
        assert cursor == len(raw)
        total += len(raw)
        span_total += len(spans)
    assert total == manifest["total_source_bytes"] == 9000
    assert span_total == manifest["span_count"] == 35
    observed = subprocess.check_output(native, timeout=30).decode("ascii")
    assert observed == "manifest 22 35 9000 57\n"
    print("Independent 22 exact source/Git blob/SHA-384 and 35 contiguous span "
          "hashes passed; native 57 exact provider calls and clean prefix controls passed")

if __name__ == "__main__":
    assert len(sys.argv) == 3
    binary, checkout = map(lambda value: Path(value).resolve(), sys.argv[1:])
    crc_witness(binary)
    source_witness(binary, checkout)
