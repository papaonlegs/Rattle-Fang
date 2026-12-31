"""Validate and redact a single exit status and namespace transcript."""
import argparse
import json
import re
import sys


def parse(profile, output):
    if len(output) > 1024 or not output.endswith(b"\n"):
        raise ValueError("invalid transcript")
    lines = output[:-1].split(b"\n")
    compose = profile == "compose"
    checks = {}
    for name in (("probe", "exposed") if compose else ("probe",)):
        match = re.fullmatch(rb"META ([a-z]+) (\d+) (\d+) ([0-7]{4}) 1 regular ro", lines.pop(0))
        if not match or match[1] != name.encode():
            raise ValueError("unexpected metadata")
        euid, uid, mode = int(match[2]), int(match[3]), match[4].decode()
        if (euid == 0) != (profile == "service"):
            raise ValueError("wrong user")
        if compose and (euid != uid or mode != ("0400" if name == "probe" else "0444")):
            raise ValueError("wrong Compose policy")
        checks[name] = dict(euid=euid, uid=uid, mode=mode, links=1, regular=True, readonly=True)
    file = checks["probe"]
    allowed = file["uid"] == file["euid"] and file["mode"] in ("0400", "0600")
    expected = [b"PRESERVED StripOneLf Length" if allowed else b"REFUSED Read"]
    if compose:
        if checks["exposed"]["euid"] != file["euid"]:
            raise ValueError("inconsistent Compose user")
        expected.append(b"REFUSED Read")
    expected.extend((b"REFUSED Read", b"COMPLETE"))
    if expected != lines:
        raise ValueError("unexpected result")
    return dict(result="preserved" if allowed else "incompatible-policy", files=checks,
                directory="Read", **({"exposed": "Read"} if compose else {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("compose", "service", "dynamic"))
    parser.add_argument("status", type=int)
    parser.add_argument("version")
    parser.add_argument("--compose")
    args = parser.parse_args()
    version = r"v?[0-9][A-Za-z0-9.+~-]{0,60}"
    if not re.fullmatch(version, args.version) or (
            args.profile == "compose" and not re.fullmatch(version, args.compose or "")):
        parser.error("expected a runtime version")
    raw = sys.stdin.buffer.read(1025)
    record = dict(profile=args.profile, runtime=args.version)
    if args.profile == "compose":
        record["compose"] = args.compose
    if args.status == 77 and re.search(
            rb"(?:^|\n)UNAVAILABLE (?:namespace|profile|user|directory|path|mount|mapping)\n\Z", raw):
        print(json.dumps(dict(record, result="unavailable", reason=raw.split()[-1].decode())))
        return 77
    if args.status == 0:
        try:
            print(json.dumps(dict(record, **parse(args.profile, raw))))
            return 0
        except (ValueError, IndexError):
            pass
    # Never echo any unexpected output, including failed loader assertions.
    print(json.dumps(dict(record, result="failed", exit_code=args.status)))
    return 1


if __name__ == "__main__":
    sys.exit(main())
