"""Hosted-only independent finite oracle for the static discovery public API.

No application configuration is read, and no peer or network is consulted.
The numerical oracle uses Python integers and a separate list/rotation model.
"""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

U32_MAX = (1 << 32) - 1
U64_MAX = (1 << 64) - 1
IDENTITIES = ((0, 1), (1, 0), (1, 1), (U64_MAX, 65535))
HEADERS = ((0, 0), (0, 1), (32, 1), (253, 0), (254, 0), (254, 127),
           (254, 128), (254, 191), (254, 192), (255, 0), (255, 255))
ARRIVALS = ((1, 1, 80), (2, 2, 80), (2, 1, 80), (3, 1, 80),
            (3, 1, 81), (4, 4, 80), (5, 5, 80), (1, 6, 90))


def v6_value(first, second, shape):
    # Independent integer construction. The low 112 bits use these fixed
    # suffixes; do not reproduce the native zero-prefix scanning algorithm.
    suffixes = (0, 1, (192 << 24) | 1,
                (0xffff << 32) | (192 << 24) | 1,
                (1 << 48) | (0xffff << 32) | 1,
                (1 << 32) | (192 << 24) | 1, 2)
    return (first << 120) | (second << 112) | suffixes[shape]


def v6_allowed(value):
    compatible = value < (1 << 32) and value != 1
    mapped = value >> 32 == 0xffff
    multicast = value >> 120 == 0xff
    scoped_link_local = value >> 118 == 0x3fa
    return not (compatible or mapped or multicast or scoped_link_local)


def expected():
    for cap in (0, 1, 2, 63, 64, 65, U32_MAX):
        yield f"C {cap} Y {cap} 0" if 1 <= cap <= 64 else f"C {cap} N"
    for first in range(256):
        for identifier, port in IDENTITIES:
            admitted = int(identifier > 0 and port > 0 and 1 <= first <= 223)
            yield f"V4 {first} {identifier} {port} {admitted}"
    for first, second in HEADERS:
        for shape in range(7):
            address = v6_value(first, second, shape)
            for identifier, port in IDENTITIES:
                admitted = int(identifier > 0 and port > 0 and v6_allowed(address))
                yield f"V6 {first} {second} {shape} {identifier} {port} {admitted}"

    for cap in range(1, 5):
        ids, sockets = set(), set()
        for identifier, last, port in ARRIVALS:
            socket = (last, port)
            if identifier in ids:
                status = 1
            elif socket in sockets:
                status = 2
            elif len(ids) == cap:
                status = 3
            else:
                ids.add(identifier)
                sockets.add(socket)
                status = 0
            yield f"A {cap} {identifier} {last} {port} {status} {len(ids)}"

    for size in range(1, 5):
        for first in range(1 << size):
            for second in range(1 << size):
                # Rotate an independent sequence of all configured IDs, not
                # native cursor arithmetic. A no-ready observation leaves it
                # untouched. Both health masks use this same ordered state.
                order = list(range(1, size + 1))
                for phase, mask in enumerate((first, second)):
                    ready = {i + 1 for i in range(size) if mask & (1 << i)}
                    for round_number in range(size + 1):
                        choice = next((item for item in order if item in ready), 0)
                        if choice:
                            split = order.index(choice) + 1
                            order = order[split:] + order[:split]
                        yield f"S {size} {first} {second} {phase} {round_number} {choice}"


CAP = 400_000
FIXED_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C", "TZ": "UTC"}


def validate(returncode, diagnostics, seen, wanted):
    if returncode != 0:
        raise AssertionError("oracle executable status")
    if len(seen) > CAP or len(diagnostics) > CAP:
        raise AssertionError("oracle output cap")
    if diagnostics:
        raise AssertionError("oracle unexpected diagnostic")
    if seen != wanted:
        raise AssertionError("oracle exact ordered rows")


def controls(wanted):
    # Pure verifier controls. The hosted subprocess fence below is separately
    # exercised with a harmless child that actually crosses the file cap.
    rows = wanted.splitlines(keepends=True)
    cases = (
        (1, b"", wanted, "oracle executable status"),
        (0, b"unexpected", wanted, "oracle unexpected diagnostic"),
        (0, b"", b"".join(rows[1:]), "oracle exact ordered rows"),
        (0, b"", wanted + rows[0], "oracle exact ordered rows"),
        (0, b"", b"X" + wanted[1:], "oracle exact ordered rows"),
        (0, b"", b"".join([rows[1], rows[0], *rows[2:]]), "oracle exact ordered rows"),
        (0, b"", b"X" * (CAP + 1), "oracle output cap"),
        (0, b"X" * (CAP + 1), wanted, "oracle output cap"),
    )
    for status, err, out, category in cases:
        try:
            validate(status, err, out, wanted)
        except AssertionError as error:
            if str(error) != category:
                raise
        else:
            raise AssertionError("accepted corrupt oracle control")
    validate(0, b"", wanted, wanted)
    return len(cases)


def invoke(argv):
    import resource

    def finite_output():
        resource.setrlimit(resource.RLIMIT_FSIZE, (CAP + 1, CAP + 1))

    with tempfile.TemporaryDirectory(prefix="discovery-oracle-") as directory, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        run = subprocess.run(argv, cwd=directory, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                             env=FIXED_ENV, timeout=30, check=False, preexec_fn=finite_output)
        out.seek(0)
        err.seek(0)
        seen = out.read(CAP + 1)
        diagnostics = err.read(CAP + 1)
    return run.returncode, diagnostics, seen


def main(path):
    rows = list(expected())
    wanted = ("\n".join(rows) + "\n").encode("ascii")
    if len(rows) != 4555 or len(wanted) > 400_000:
        raise AssertionError("independent oracle scope changed")
    # Actual cap control runs only in dedicated hosted CI, not as a proof.
    status, err, seen = invoke([sys.executable, "-I", "-c",
        "import os; os.write(1, b'X' * 400002); os.write(1, b'X')"])
    if status == 0 or len(seen) != CAP + 1:
        raise AssertionError("oracle process file cap not exercised")
    count = controls(wanted)
    status, diagnostics, seen = invoke([str(Path(path).resolve(strict=True))])
    validate(status, diagnostics, seen, wanted)
    print(f"oracle controls: {count} corrupt outputs refused; real file cap refused")
    print(f"static discovery oracle: {len(rows)} exact rows, SHA-256 {hashlib.sha256(seen).hexdigest()}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: independent.py EXECUTABLE")
    main(sys.argv[1])
