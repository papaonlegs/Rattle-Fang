"""Cross-check only synthetic fixtures, never print the PHC or passwords."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile


def call(args, data=b"", env=None):
    run = subprocess.run(args, input=data, capture_output=True, timeout=120, env=env)
    if run.returncode != 0 or run.stderr:
        raise AssertionError("independent fixture process failed (output withheld)")
    return run.stdout


def main():
    consumer, oracle, mode = sys.argv[1:]
    reference = call([oracle, "emit"])
    if len(reference) != 392 or not reference.endswith(b"\n"):
        raise AssertionError("reference fixture framing")
    if mode == "isolated":
        generated = call([consumer, "--cross"], reference)
        if len(generated) != 392 or not generated.endswith(b"\n"):
            raise AssertionError("Fang fixture framing")
        if call([oracle, "verify"], generated):
            raise AssertionError("unexpected verifier output")
        print("Four synthetic PHC fixtures verified both directions")
    elif mode == "system":
        if call([consumer, "--unavailable"], reference):
            raise AssertionError("unexpected compatibility output")
        # This is intentionally a system-mode negative fixture. The pinned
        # 3.0 baseline already lacks Argon2; this does not establish a
        # FIPS-certified or Argon2-capable system provider.
        with tempfile.TemporaryDirectory(prefix="fang-password-config-") as directory:
            config = Path(directory) / "strict.cnf"
            config.write_text("openssl_conf = openssl_init\n[openssl_init]\nalg_section = algorithms\n"
                              "[algorithms]\ndefault_properties = fips=yes\n", encoding="ascii")
            env = dict(os.environ, OPENSSL_CONF=str(config))
            if call([consumer, "--unavailable"], reference, env):
                raise AssertionError("unexpected strict mode output")
        print("System 3.0 and strict-policy unavailability passed")
    else:
        raise ValueError("unexpected fixture mode")


if __name__ == "__main__":
    main()
