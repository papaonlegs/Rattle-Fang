# Records of the open-connection calibration for hvckfy/Rattle-Fang#513

Raw records of `benchmarks/h2_paced.py --persistent` at commit `ed0c3cb34466ae679534437a8947f07edbea07a0`. **Author runs on two rented Intel machines with four CPUs, not hosted evidence.** The machines are not pooled.

- `machine-1`, `machine-2`: one run each. `samples.jsonl.xz` has all 66 samples (two warm-ups, then 64) with the due, send and answer time of every stream. `metadata.json` has the hashes, the topology, the CPU affinity, the kernel and the planned order. `summary.md` has every sample and the comparison of the four identical copies. `run.log` is the whole output. In it the processor is called `DO-Regular`, because the host hides the model.
- `run.sh` is what ran on both, with the files `provenance` and `revision`. The lines of the first stand under `declared` in the metadata.
- `counts`: a separate run of an instrumented server, for the numbers of calls only. Its timings rank nothing. `count.py` ran it, `counts.md` is the result, and `profiles.tar.xz` has what the server wrote.
- `check.py` recomputes every line of a machine's `summary.md` from its raw records, without the code that measured:

```sh
python3 -I check.py machine-1
python3 -I check.py machine-2
```

The two servers are not here. The ordinary one is `839b8bdb0ac62e89e660cdc64519bdfb24b307be6f38b66c946883fa705a022c`, the instrumented one `1f59d7806b8e98bf5e54ca06adb6f561a6345a5ed8825a96c210cf2f79118f00`, both made from `6357faf8902bce48b04bf36f14e67ffe845eeb47`.
