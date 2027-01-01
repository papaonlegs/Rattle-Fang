# JSON string work

This diagnostic for [#817](https://github.com/hvckfy/Rattle-Fang/issues/817)
separates two changes on the same synthetic pages:

- **Scan.** The parser passes a string that nobody reads with a
  [proven byte scan](../../docs/GUARANTEES.md#json-strings-that-nobody-reads)
  instead of a walk over whole characters. The two builds share
  [main.rt](main.rt) and differ in the Fang revision.
- **Borrow.** `JsonValue::borrow_string` returns plain text without a copy.
  Both arms run in the candidate build.

It calls the parser in process. HTTP, UUID rules and aliases stay outside. The
[codec profile](../json-codec/README.md) is the HTTP control for the same pair
of revisions.

## Pages

A page is an array of 1, 10 or 100 records with a UUID, two names, a
timestamp and about 750 bytes of `data`. `plain` holds base64 text, `unicode`
raw characters of one to four bytes, and `escaped` quotes, backslashes, a line
feed, a control character and a `\u` escape. The driver parses each printed
page with Python and compares the decoded size of the strings.

| Mode | Work of one operation |
| --- | --- |
| `parse` | `JsonText::parse_with_limits` |
| `index` | `JsonTree::parse_with_limits` and the list of records |
| `owned` | `index`, then `string()` for `id` and `data` of each record |
| `borrowed` | `index`, then `borrow_string()` for both, with `string()` for escaped text |

## Reproduce

Request the profiles `json-strings` and `json-string-allocations` of the
[measurement workflow](../../.github/workflows/package-measurements.yml). The
first builds the reference revision named in
[run.sh](../optional/run.sh) and the checkout on one runner. The second counts
Rattle heap requests with the [calibrated debugger counters](../sync/allocations.py)
in a separate build without inlining.

The timed plan has nine pages, eleven arms and six pairs, so 594 fresh
processes. Arms rotate and reverse between pairs. Each comparison has a control
of two equal arms. A sample discards 16 operations, then records every latency
and the CPU time of the process around the timed loop. A failed check leaves no
completion record, and such a run is not evidence.

## Decision rule

The rule was fixed before the first run.

- A page **gains** if CPU per operation falls in all six pairs and the median
  change exceeds the largest change of its control.
- A page **regresses** if CPU per operation or P99 rises by more than 3% in the
  median, in at least five pairs, and by more than the largest change of its
  control. The scan is then revised or removed.
- Anything else is no difference. Report it as such.

Shared runners add noise. Results describe these pages, not an application.

## Result

[Hosted run 53000698267, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/53000698267)
compared `106a7ee4a6f0c652ea5de6cedb7e72a0b1816851` with the reference
`1142e2b10a962cdcd148dd7c47b37863665782f8` on one Ubuntu 24.04 VM with an Intel
Xeon Platinum 8573C. All 594 samples completed. Each change is the median of six
paired changes of CPU time per operation. P99 belongs to `parse`.

| Page | Records | `parse`, CPU µs | `parse` | `index` | `owned` | Borrow | `parse` P99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| plain | 1 | 3.4 → 0.7 | −78.3% | −77.4% | −41.6% | −75.8% | −79.9% |
| plain | 10 | 34.8 → 6.8 | −80.4% | −79.2% | −44.9% | −76.6% | −78.6% |
| plain | 100 | 347.3 → 67.9 | −80.5% | −80.0% | −46.5% | −77.0% | −77.9% |
| unicode | 1 | 2.3 → 1.1 | −53.7% | −48.0% | −31.9% | −57.1% | −60.7% |
| unicode | 10 | 22.4 → 10.4 | −53.7% | −54.4% | −34.0% | −58.2% | −43.4% |
| unicode | 100 | 221.3 → 103.7 | −53.1% | −52.4% | −36.7% | −58.4% | −53.6% |
| escaped | 1 | 2.7 → 0.9 | −65.6% | −64.4% | −30.1% | −4.0% | −66.4% |
| escaped | 10 | 26.6 → 8.7 | −67.4% | −68.0% | −31.9% | −4.1% | −58.3% |
| escaped | 100 | 264.8 → 86.2 | −67.4% | −67.5% | −34.5% | −4.6% | −62.3% |

- **The scan gains on every page** in `parse`, `index` and `owned`. CPU fell in
  all six pairs of each. The largest change of a control is 8.7%.
- **Borrowing gains on every page** against `string()` in the same build. On the
  escaped page only the ID can be borrowed, so the gain is small.
- **Heap requests.** Validation makes none. Reading two strings from each of 100
  plain records makes 1,215 requests with `string()` and 15 with
  `borrow_string()`, which are the 15 of the index. The escaped page needs 1,115
  and 715.
- No page meets the rule for a regression. Peak memory of the process stays
  below 1 MiB in both builds.

### HTTP control

The [codec profile](https://github.com/hvckfy/Rattle-Fang/actions/runs/53000702714)
sent the same bytes to both revisions over loopback, on another VM with an Intel
Xeon 6975P-C. The `/record` route reads one field through the index, and
`/string` decodes one string. Both write the answer again. All 288 paired
samples completed without a failed request. Each cell gives the median paired
change of requests per second, server CPU per request and P99.

| Route | Body | Text | 1 client | 16 clients | 64 clients |
| --- | ---: | --- | ---: | ---: | ---: |
| `/record` | 512 B | printable | −3% / −7% / −1% | +13% / −16% / −4% | +10% / −19% / −6% |
| `/string` | 512 B | printable | +18% / −16% / −13% | +13% / −18% / −4% | +16% / −19% / −9% |
| `/record` | 512 B | escaped | −6% / 0% / +3% | +8% / −10% / −3% | +6% / −15% / −5% |
| `/string` | 512 B | escaped | −6% / 0% / −1% | +9% / −14% / −4% | +14% / −15% / −14% |
| `/record` | 8 KiB | printable | +47% / −36% / −22% | +48% / −34% / −26% | +49% / −34% / −37% |
| `/string` | 8 KiB | printable | +57% / −39% / −24% | +46% / −34% / −24% | +45% / −34% / −11% |
| `/record` | 8 KiB | escaped | +3% / −10% / −10% | +32% / −26% / −24% | +29% / −26% / +23% |
| `/string` | 8 KiB | escaped | +22% / −20% / −11% | +32% / −28% / −25% | +35% / −28% / −46% |

With 16 and 64 clients server CPU fell in every pair of every cell. One client
gives unstable results: single pairs move between −52% and +236% in throughput.
P99 with 64 clients and 8 KiB bodies moves between −86% and +290%, so the +23%
of one cell is not a result: P99 fell in three of its six pairs. No cell meets
the rule for a regression.

[All 594 sample summaries](samples.csv) retain the pairs. SHA-256 of the
`samples.jsonl` with each latency is
`3dca4d9e66f38e110fc923da8b51c23153b1325f4b96f680a4a25d0df139d1c4`, of the
allocation counts `e9195ea07f8e8a1b5785812c0392fe3bc12b011ac7fe169d17c217241c44a838`
and of the HTTP `results.json`
`afc72742dc16de5b6affec3d74e3c287e4c4602d3f0a1968286fbe0664e16bb7`. Hosted
artifacts expire after 30 days.
