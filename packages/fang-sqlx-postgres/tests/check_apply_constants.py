"""Independent test-only SHA-384 source, span and CRC constants witness."""
from pathlib import Path
import hashlib
import re
import zlib

source=(Path(__file__).resolve().parent/"apply_backend.rt").read_text(encoding="utf-8")
sources={}
for name in ("ONE","TWO","FAIL1","FAIL2","FAIL","THREE","FOUR","MULTI"):
    literal=re.search(r'const '+name+r':&\[u8\]=b"([^"]+)";',source)
    array=re.search(r'const D_'+name+r':\[u8;48\]=\[([^]]+)\];',source)
    if literal is None or array is None:
        raise AssertionError("fixture constants changed")
    raw=literal.group(1).replace(r"\n","\n").encode("ascii")
    sources[name]=raw
    assert bytes(int(value,16) for value in array.group(1).split(","))==hashlib.sha384(raw).digest()
assert sources["FAIL1"]+sources["FAIL2"]==sources["FAIL"]
key=re.search(r"const LOCK_KEY:i64=([0-9]+);",source)
assert key is not None
assert int(key.group(1))==0x3d32ad9e*zlib.crc32(b"fang_sqlx_apply")
print("Independent trusted fixture whole-file/span SHA-384 and SQLx CRC key confirmed")
