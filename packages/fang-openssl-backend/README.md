# Shared optional OpenSSL backend selection

This independent module supplies the native provider selected by Fang's optional secure packages. It is not a Rattle FFI, registry release, or dependency of core. The first verification slice passed the [independent native and old-adapter baseline checks](https://github.com/hvckfy/Rattle-Fang/actions/runs/51411002771) at exact `a4cc2b028ece72b0efd04c4c233f442d51f60ceb`. See [#433](https://github.com/hvckfy/Rattle-Fang/issues/433) for migration evidence and outstanding acceptance review.

## One selection at the consuming root

Source verification uses a temporary public keyring and runs GnuPG with
`--no-autostart`. Importing the release keys and checking the pinned
signer and detached signature work without a signing agent or its socket.

The independent module `fang_openssl_backend` version 0.1.0 provides one native target `@fang_openssl_backend//:openssl`. The module's version describes this wrapper; the private OpenSSL source version is 3.5.10.

* Default `isolated`: signed, source-pinned, private PIC static archives; no system OpenSSL headers/libraries or system installation. Build configuration disables external DSO loading and automatic OpenSSL configuration loading (`no-dso no-autoload-config`). This deliberately ignores inherited system OpenSSL config. No FIPS claim.
* Explicit `system`: the existing supported distribution OpenSSL 3 compatibility family. Hosted reference pins the Ubuntu 24.04 amd64 3.0.13-0ubuntu3.18 package. The mode inherits administrator configuration and does not fall back from an isolated build failure. The adapters intersect inherited protocol ranges and server cipher policy, preserve client/system group and signature preferences and do not lower inherited security level or enlarge smaller inherited certificate-list limits; no compatible intersection causes failure. The server rejects inherited client-certificate auth, which is not supported.
* Never select two backend module versions or link an independent second libssl/libcrypto family in the same process. Selection is a Bazel target-graph choice, not a runtime switch. The two implementations are private; the supported graph uses the single public CcInfo target. Arbitrary prelinked native extensions are not guaranteed compatible. First-party negative graph and compile checks are not a general inspection of every possible external image.

The [independent consumer](tests/consumer/MODULE.bazel) is a separate Bzlmod root. For the checked-out repository:

```sh
cd packages/fang-openssl-backend/tests/consumer
bazel build //:combined_probe
bazel build --@fang_openssl_backend//:mode=system //:combined_probe
```

These are separate configurations and processes. A consumer outside the checkout must add a direct `bazel_dep` on this wrapper and a matching immutable source/local override from a reviewed Fang revision so the flag has the canonical module mapping; this module is not yet a registry entry. All adapters in a future combined consumer must resolve that same backend. Do not mix the two configurations' prelinked artifacts.

## Source and hosted verification

The [source pin](provenance/source-pin.txt) is shared with the separate [feasibility pilot](../fang-openssl35/README.md). The source repository authenticates the exact OpenSSL archive SHA-256, published checksum and detached signature against the reviewed official primary certificate. Signature metadata is not executed. The private sandbox build uses the reviewed Ubuntu amd64 host compiler, Perl, make and GPG; the compiled artifacts are not downloaded, installed globally or in the Fang source release. The wrapper currently disables shared remote/disk build caching for the native provider action; host tools are still implicit, so do not claim hermetic or bit-identical compiled output across hosts. Keep source identity, compile configuration, and actual evidence together. Re-verify security fixes before pin updates; do not silently use newer or older host libraries as fallback.

The [hosted workflow](../../.github/workflows/fang-openssl-backend.yml) exercises separate default and system configurations, independently declared native consumers, header/runtime version and selected link graph, source absence in the system build, static/shared ELF and live map evidence, strict config behavior, negative mixed-graph analysis without linking the mixed image, inert external provider refusal, and finite actual crypto/TLS capability tests. The system reference lacks ML-DSA-65 and ML-KEM-768; explicit requested PQ capability must be unsupported rather than silently fall back. The candidate must rerun the six selected upstream recipes with the isolation flags. The legacy artifact `17696667300` in run 51411002771 recorded exact old adapter classical negotiation; the [selected consumer workflow](../../.github/workflows/fang-openssl-consumers.yml) compares actual adapters with that baseline, tests stricter system configuration, and checks a real independent combined proved Rattle program exercising HTTPS/client TLS, HMAC, Redis TLS and NATS TLS. The exact conditional ledger and foreign link map are retained. No key material or packet payloads are retained by negotiation capture.

Current migration gates remain in [#433](https://github.com/hvckfy/Rattle-Fang/issues/433) until the exact selected-provider integration and regression workflows pass and are reviewed. Ordinary isolated transport uses measured classical key groups and signature algorithms, not hybrid or ML-DSA defaults; no silent enabling of PQ authentication. The exact negotiable cipher vector must match the captured legacy vector. The isolated 3.5.10 ClientHello omits the legacy `TLS_EMPTY_RENEGOTIATION_INFO_SCSV` (0x00ff); it is a signaling value, not a negotiable suite. [Upstream 3.5.10](https://github.com/openssl/openssl/blob/openssl-3.5.10/ssl/statem/statem_clnt.c) only emits it if TLS 1.0 is permitted; Fang keeps the TLS 1.2 floor and disables renegotiation. The system reference retains its historical signaling behavior. [#378](https://github.com/hvckfy/Rattle-Fang/issues/378) and [#380](https://github.com/hvckfy/Rattle-Fang/issues/380) are separate post-quantum features. Core and plaintext-only drivers do not acquire a provider dependency.
