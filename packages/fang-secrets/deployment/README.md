# Exercise the startup loader in disposable Linux namespaces

Use an isolated Debian x86-64 runner with the pinned compiler, system OpenSSL,
Docker Engine with Compose, and systemd 257 or newer. The manager must support
[private PID and user namespaces](https://manpages.debian.org/trixie/systemd/systemd.exec.5.en.html#SANDBOXING)
and [service credentials](https://manpages.debian.org/trixie/systemd/systemd.exec.5.en.html#CREDENTIALS).
This procedure uses the local manager and daemon only. No image, package or
service configuration is fetched. Use neither host credentials nor a checkout
as a container volume or service root.

## Prepare and review

Run these commands **unprivileged** in `packages/fang-secrets`. Choose a
fresh directory `D` under a private, trusted parent. Set `REVISION` to the
full source SHA.

```sh
bazel test --override_module=rattle="$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:secrets_test //:private_file_test
bazel build --override_module=rattle="$RATTLE_WORKSPACE" --sandbox_default_allow_network=false --@fang_openssl_backend//:mode=system //:mount_probe //:mount_inspector
python3 -I deployment/test_result.py
python3 -I deployment/prepare.py bazel-bin "$D" --revision "$REVISION"
```

The [stager](prepare.py) creates two synthetic files outside the image.
The image includes just the [Rattle consumer](probe.rt), the [metadata
inspector](inspect.c), and the closure of their ELF dependencies from a
fixed list of system libraries. The inspector is a manual native test
exception. It uses libc to check PID, UID, file type, mode, link count and
the mount's read-only flag, then `exec`s the probe. It does not read the file
contents, extend Rattle's FFI or link into the loader. The probe calls
`Secret::read_private`, checks every byte including NUL, non-UTF-8, CR and two
final LFs, strips just the last LF, and checks a wrong length. Both profiles
must refuse the directory as `Error::Read`. A successful loader check requires
the positive marker as well as negative controls.

Review both executables and the verdict ledger, file hashes in
`manifest.json`, tar member names, modes and types, and the complete generated
`compose.json` before delegating the following commands to an authorized
operator. Set `P` manually to the printed unique project name. Use an unused
project, image tag and unit names. Keep the reviewed inputs protected from
changes during the run. Never run Python from this checkout as root.

## Docker Compose

[Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/) from
local files use individual bind mounts. Preserve the staged files' UID and
modes. This is a Compose test, with no Swarm or cluster changes. Confirm a
local Docker context and use a clean environment with no Compose overrides.
[Import](https://docs.docker.com/reference/cli/docker/image/import/) only
the reviewed archive. Run the fixed entrypoint without a network, capabilities
or writable root filesystem. Record the status even on failure. Remove this
specific image after the run.

```sh
docker version --format '{{.Server.Version}}'
docker compose version --short
docker image import - "$P:fixture" < "$D/root.tar"
status=0
docker compose --env-file /dev/null -p "$P" -f "$D/compose.json" run --rm --no-deps --pull never -T probe </dev/null > "$D/compose.log" || status=$?
printf '%s\n' "$status"
docker image rm "$P:fixture"
```

The container runs as the staging UID. Its 0400 secret must load, the
world-readable 0444 control must fail even though it has identical bytes.
A different UID mapping or a writable mount makes this profile unavailable.

## Transient system services

The operator provisions `R` as a fresh protected **root-owned** copy of
the reviewed minimal image filesystem on an executable mount. Recheck all
ELF hashes and retain 0555 permissions. Keep a root-owned 0400 copy of the
synthetic `probe` input outside that filesystem at `S`. Use simple absolute
paths with no spaces or specifiers. Use the system manager's own credentials
directory. Do not mount the staged input into the unit. Run each profile
separately with [systemd-run](https://manpages.debian.org/trixie/systemd/systemd-run.1.en.html).
Use `profile=service` and `dynamic=no` for the isolated UID 0 case, then
`profile=dynamic` and `dynamic=yes` for a transient unprivileged user.
Capture stdout in a fresh operator-owned location `OUT` and return the log
to the unprivileged reviewer.

```sh
systemd-run --version
status=0
systemd-run --quiet --wait --collect --pipe --service-type=exec \
  --unit="$P-$profile.service" -p "RootDirectory=$R" -p "LoadCredential=probe:$S" \
  -p "DynamicUser=$dynamic" -p PrivateUsers=yes -p PrivatePIDs=yes -p PrivateNetwork=yes \
  -p PrivateDevices=yes -p PrivateIPC=yes -p NoNewPrivileges=yes -p CapabilityBoundingSet= \
  -p ProtectSystem=strict -p ProtectHome=yes -p ProtectKernelTunables=yes \
  -p ProtectControlGroups=yes -p RuntimeMaxSec=15s -p LimitCORE=0 \
  /inspect "$profile" </dev/null > "$OUT" || status=$?
printf '%s\n' "$status"
```

The UID 0 profile uses only reviewed native executables inside the isolated
root and drops all capabilities. No shell is present there. For DynamicUser,
[systemd 257 can grant read access by ACL or change ownership](https://github.com/systemd/systemd/blob/v257/src/core/exec-credential.c#L322-L337).
A readable root-owned file for a different UID still has to fail this
loader. If systemd supplies matching ownership and 0400 or 0600, the
consumer must instead preserve every byte. Keep the observed mode and
ownership in either case. After both units have exited and been collected,
discard the operator's temporary root and synthetic input.

## Record outcomes

As the unprivileged reviewer, supply the observed exit code and numeric
runtime versions for each invocation. Keep the manifest and JSON records
together. Inspect launcher diagnostics separately. Never publish raw logs
or dump the environment.

```sh
python3 -I deployment/result.py compose "$status" "$engine_version" --compose "$compose_version" < "$D/compose.log"
python3 -I deployment/result.py "$profile" "$status" "$systemd_version" < "$D/$profile.log"
```

The [validator](result.py) requires exactly the expected markers and exits
nonzero on missing, inconsistent or unexpected output. Only an observed
policy mismatch followed by the expected loader refusal is
`incompatible-policy`. A namespace or mount prerequisite rejected by the
inspector is `unavailable` (77). If the runtime is absent or fails before
starting the inspector, record the provisioning failure separately. Neither
outcome proves compatibility. Remove the disposable staging directory after
retaining the redacted records.
