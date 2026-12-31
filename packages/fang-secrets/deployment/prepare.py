"""Stage only reviewed fixture ELFs and local Debian x86-64 runtime libraries."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import subprocess
import tarfile

LOADER = "/lib64/ld-linux-x86-64.so.2"
LIBS = Path("/lib/x86_64-linux-gnu")
ALLOWED = frozenset(("ld-linux-x86-64.so.2", "libc.so.6", "libm.so.6", "libgcc_s.so.1",
                     "libstdc++.so.6", "libcrypto.so.3", "libssl.so.3", "libz.so.1", "libzstd.so.1",
                     "libpthread.so.0", "libdl.so.2", "librt.so.1"))
SYNTHETIC = b"\x00fang\xff\r\n\n"


def stage(root, files):
    staged = {}
    while files:
        dest, source = files.popitem()
        if dest in staged:
            continue
        target = root / dest.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        data = source.read_bytes()
        if not data.startswith(b"\x7fELF"):
            raise ValueError("expected an executable ELF")
        with target.open("xb") as out:
            out.write(data)
        target.chmod(0o555)
        staged[dest] = hashlib.sha256(data).hexdigest()
        # Inspect the copied files as data. Do not execute an unreviewed
        # interpreter or use ldd to discover transitive dependencies.
        elf = subprocess.check_output(["/usr/bin/readelf", "-W", "-l", "-d", str(target)],
                                      env={"LC_ALL": "C"}, text=True)
        for interp in re.findall(r"Requesting program interpreter: ([^]]+)", elf):
            if interp != LOADER:
                raise ValueError("unexpected interpreter")
            files[LOADER] = Path(LOADER)
        for name in re.findall(r"\(NEEDED\).*?\[([^]]+)\]", elf):
            if name not in ALLOWED:
                raise ValueError("unexpected shared library")
            files[str(LIBS / name)] = LIBS / name
    return staged


def archive(root, destination):
    with tarfile.open(destination, mode="x", format=tarfile.USTAR_FORMAT) as tar:
        for path in sorted(root.rglob("*")):
            item = tarfile.TarInfo(path.relative_to(root).as_posix())
            item.mode = 0o555
            if path.is_dir():
                item.type = tarfile.DIRTYPE
                tar.addfile(item)
            else:
                item.size = path.stat().st_size
                with path.open("rb") as source:
                    tar.addfile(item, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bin_dir", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    if os.geteuid() == 0 or os.getegid() == 0:
        parser.error("stage as a dedicated unprivileged user")
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        parser.error("requires Debian x86-64")
    if not re.fullmatch("[0-9a-f]{40}", args.revision):
        parser.error("expected a full SHA")
    os.umask(0o022)
    work = args.directory.absolute()
    work.mkdir(mode=0o700)
    root = work / "root"
    root.mkdir()
    for location in ("dev", "proc", "sys", "run/credentials", "run/secrets", "tmp"):
        (root / location).mkdir(parents=True)
    files = stage(root, {"/inspect": args.bin_dir / "mount_inspector",
                         "/probe": args.bin_dir / "mount_probe"})
    archive(root, work / "root.tar")
    for name, mode in (("probe", 0o400), ("exposed", 0o444)):
        with (work / name).open("xb") as source:
            source.write(SYNTHETIC)
        (work / name).chmod(mode)
    project = "fang-secret-" + secrets.token_hex(8)
    service = dict(image=project + ":fixture", pull_policy="never", read_only=True,
                   network_mode="none", cap_drop=["ALL"], init=False, pids_limit=8,
                   user=f"{os.geteuid()}:{os.getegid()}", security_opt=["no-new-privileges:true"],
                   entrypoint=["/inspect", "compose"], secrets=["probe", "exposed"])
    definition = {"name": project, "services": {"probe": service},
                  "secrets": {name: {"file": "./" + name} for name in service["secrets"]}}
    (work / "compose.json").write_text(json.dumps(definition, indent=2) + "\n")
    record = dict(project=project, source=args.revision, uid=os.geteuid(),
                  kernel=platform.release(), machine=platform.machine(), elf_sha256=files)
    (work / "manifest.json").write_text(json.dumps(record, indent=2) + "\n")
    print(project)


if __name__ == "__main__":
    main()
