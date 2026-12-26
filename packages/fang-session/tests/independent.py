"""Hosted-only independent finite oracle for public scalar policy results.

Every case is fixed and synthetic. Compare exact ordered output, including
refusals; no credentials, token values, database, network or time source.
"""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

MAX = (1 << 64) - 1
ISSUE_CASES = (
    (0, 0, 0, 0, 0), (0, 1, 0, 0, 0), (1, 1, 0, 1, 1),
    (0, 1, 1, 1, 2), (0, 1, 2, 1, 3), (1, 2, 1, 2, 4),
    (0, 3, 0, 0, 5), (MAX - 1, 1, 0, 0, MAX),
    (MAX, 1, 0, 0, 0), (0, MAX, 0, 0, 1),
    (1, MAX, 0, 0, 1), (0, 1, MAX - 1, MAX - 1, 0),
)
WINDOWS = (
    (0, 0, 1), (2, 1, 3), (0, 1, 0), (0, 1, 1), (1, 3, 2),
    (1, 3, 1), (0, MAX, MAX), (0, MAX, MAX - 1),
    (MAX - 1, MAX, 1), (MAX - 1, MAX, MAX),
)


def expected():
    # Python's unbounded integer arithmetic is independent of the checked
    # native arithmetic/branch order. Admission evaluates prospective counts.
    for account_cap in (0, 1, 2, MAX):
        for total_cap in (0, 1, 2, MAX):
            for maximum in (0, 1, 3, MAX):
                for now, lifetime, account, total, epoch in ISSUE_CASES:
                    inputs = (account_cap, total_cap, maximum, now, lifetime, account, total, epoch)
                    admitted = (
                        0 < account_cap <= total_cap and maximum > 0
                        and account <= total
                        and account + 1 <= account_cap and total + 1 <= total_cap
                        and 0 < lifetime <= maximum and now + lifetime <= MAX
                    )
                    fields = ("I", *inputs, "Y", now, now + lifetime, maximum, epoch,
                              account + 1, total + 1) if admitted else ("I", *inputs, "N")
                    yield " ".join(map(str, fields))
    for issued, expires, bound in WINDOWS:
        for now in (0, 1, 2, 3, MAX - 1, MAX):
            for epoch in (0, 1, MAX):
                for current in (0, 1, MAX):
                    for revoked in (0, 1):
                        valid = 0 < expires - issued <= bound
                        active = valid and 0 <= now - issued < expires - issued and epoch == current and revoked == 0
                        code = 2 if active else 1 if valid else 0
                        yield " ".join(map(str, ("O", issued, expires, bound, now, epoch, current, revoked, code)))
    for epoch in (0, 1, MAX - 1, MAX):
        fields = ("E", epoch, "Y", epoch + 1) if epoch + 1 <= MAX else ("E", epoch, "N")
        yield " ".join(map(str, fields))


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

    with tempfile.TemporaryDirectory(prefix="session-oracle-") as directory, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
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
    if len(rows) != 1852 or len(wanted) > 400_000:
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
    print(f"session policy oracle: {len(rows)} exact rows, SHA-256 {hashlib.sha256(seen).hexdigest()}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: independent.py EXECUTABLE")
    main(sys.argv[1])
