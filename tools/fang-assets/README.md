# Optional build-time static asset experiment

This is an isolated evaluation for [#164](https://github.com/hvckfy/Rattle-Fang/issues/164). It generates ordinary Rattle source from explicitly listed local regular files before an application is built. It is not a Fang package, compiler extension, default build step, or runtime dependency. The [separate consumer](../../tests/static-assets/src/main.rt) contains no serving filesystem operations. The checked-in sample [generated source](../../tests/static-assets/src/generated.rt) does not need the generator to compile.

The generator uses the existing Python 3 standard library on Linux for this first build-only comparison. It is optional, not part of Fang or the ordinary consumer build. Its explicit input root and output directory are trusted build inputs; do not make either an HTTP request parameter. The pinned Rattle toolchain has no `include_bytes!` or build scripts, and its filesystem contracts do not establish safe rooted regular-file acquisition. A future native Rattle generator can use an independently established regular-file staging contract, or reassess that acquisition boundary before replacing this experiment. See the [evaluation](../../docs/STATIC_ASSETS_EVALUATION.md).

## Explicit input

A manifest is a UTF-8 JSON object with exactly two fields:

```json
{
  "response_body_limit": 4096,
  "assets": [
    {"name": "index.HTML", "file": "index.html"},
    {"name": "nested/site.CSS", "file": "site.css"}
  ]
}
```

Files are relative to the selected root, without implicit enumeration. Names are relative to the example's fixed `/assets/` prefix. Only case-sensitive ASCII alphanumeric, dot, underscore and hyphen segments separated by single slashes are accepted; empty segments, dot/parent traversal, percent escapes, backslashes, controls, non-ASCII and absolute paths are rejected. Each path is at most 128 bytes and eight segments, each segment at most 64 bytes. Names must be unique. A zero-byte asset and an empty table are allowed. The explicit body cap is 10–65,536 bytes, including room for the example's fixed 404 body; each file must fit that cap. At most 32 entries and 262,144 aggregate bytes are accepted. Manifest input is capped at 16,384 bytes. These are conservative experiment limits, not Fang's maximum buffered response size.

The builder walks retained Linux directory handles without following asset symlinks, inspects an `O_PATH` descriptor before opening that same regular object for reading, refuses hard-linked or special-file leaves and detects changes in the opened file's identity/size/metadata. The builder is not a theorem about hostile concurrent changes or mount policy. It assumes an operator-controlled build tree with no hostile writers or changed mounts. It does not recursively discover files or probe request names.

Generation sorts names, uses fixed byte-literal escaping, emits neither original file paths nor timestamps, and creates a new output file exclusively after all inputs pass. An invalid manifest or asset produces no new source file. Do not list secrets; embedded bytes are part of the application binary and intentionally public through the example.

The check and generation commands are exercised only in the [hosted evaluation workflow](../../.github/workflows/static-assets-evaluation.yml). The following illustrates its explicitly chosen generator invocation; this is not a step in the normal Fang build:

```bash
python3 -I tools/fang-assets/generate.py --root tests/static-assets/fixtures --manifest manifest.json --output generated-example.rt
```

The generated module provides only an exact raw path lookup and the declared application response cap. The consumer chooses MIME types using Fang's existing `mime_type_for_name`, serves owned bytes through `Response::binary`, and returns a fixed 404 for unlisted GET/HEAD paths. Query strings are not names, and percent-encoded paths are not aliases. HEAD follows Fang's current framing and suppresses body and content length. Changing a published asset requires regenerating source and rebuilding the application. No conditional GET, range handling, dynamic templates, compression, or runtime static filesystem serving is provided.
