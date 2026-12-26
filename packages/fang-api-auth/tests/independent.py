"""Compare exact synthetic profile bytes with Python standard-library primitives."""
import base64
import hashlib
import hmac
from pathlib import Path
import subprocess
import sys


def canonical(wire):
    if len(wire) != 32:
        raise AssertionError("incorrect wire length")
    decoded = base64.b64decode(wire, altchars=b"-_", validate=True)
    if len(decoded) != 24 or base64.urlsafe_b64encode(decoded) != wire:
        raise AssertionError("noncanonical URL-safe token")
    return decoded


def digest(wire):
    return hmac.digest(bytes([7]) * 32, b"fang-api-auth:opaque:v1\0" + wire, hashlib.sha256)


def legacy_digest(wire):
    return hmac.digest(bytes([7]) * 32, b"fang-api-auth:legacy-cli:v1\0" + wire, hashlib.sha256)


def main():
    run = subprocess.run([str(Path(sys.argv[1]).resolve())], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, timeout=30)
    # Do not echo captured output or include token text in an assertion message.
    if run.returncode != 0 or len(run.stdout) != 234:
        raise AssertionError("independent token consumer failed or returned invalid frame")
    known, legacy, api, second, tag, legacy_known, legacy_tag = (
        run.stdout[:32], run.stdout[32:64], run.stdout[64:101], run.stdout[101:138],
        run.stdout[138:170], run.stdout[170:202], run.stdout[202:234])
    try:
        canonical(legacy)
        for wire in (api, second):
            if not wire.startswith(b"fat1_"):
                raise AssertionError("incorrect API profile")
            canonical(wire[5:])
    except (ValueError, AssertionError):
        raise AssertionError("independent token codec rejected the frame") from None
    if hmac.compare_digest(api, second):
        raise AssertionError("duplicate synthetic generation")
    fixture = b"fat1_" + base64.urlsafe_b64encode(bytes(range(24)))
    if not hmac.compare_digest(known, digest(fixture)):
        raise AssertionError("fixed independent profile digest mismatch")
    if not hmac.compare_digest(tag, digest(api)):
        raise AssertionError("generated independent profile digest mismatch")
    if not hmac.compare_digest(legacy_known, legacy_digest(fixture[5:])):
        raise AssertionError("fixed independent legacy profile digest mismatch")
    if not hmac.compare_digest(legacy_tag, legacy_digest(legacy)):
        raise AssertionError("generated independent legacy profile digest mismatch")
    if hmac.compare_digest(known, legacy_known):
        raise AssertionError("independent domains unexpectedly agree")
    print("Independent fixed/generated URL-safe token and distinct full HMAC profile fixtures passed")


if __name__ == "__main__":
    main()
