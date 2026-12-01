# DuckDB scalar read: one cell materialization

2026-12-01, cherry13. **Adopted in the live core; measured on frozen binaries.** After the private A/B passed, main adopted exactly the two tested DuckDB headers. At 13:00 CST both live files compared byte-for-byte equal to the candidate and matched the postimage hashes below. No post-adoption binary was timed.

The [reversible two-header diff](fetch_once.diff) is relative to the **accepted core snapshot**, not clean Git HEAD. The SELECT primitive visitor gets NULL presence and the converted value from the same cell. It still advances one column, leaves non-pointer destinations unchanged on SQL NULL, releases nullable pointer storage on NULL, and reports conversion failures as failures. Strict statement reads still reject NULL. No new vector/validity fast path, adapter, schema, transaction or writer behavior.

## Frozen result

| Full Ordered read | Accepted → candidate, median Tcl ms | Median paired B/A; wins | Release → exit A/B ms; paired B/A | Actual Instance stage A → B ms |
|---|---:|---:|---:|---:|
| Filler (2,604 Instances) | 149.794 → 145.422 | 0.9708; 4/4 | 171.759 / 167.188; 0.9734 | 40.682 → 36.279 (−10.82%) |
| Routed (1,460 Instances) | 131.614 → 129.485 | 0.9845; 4/4 | 153.072 / 151.212; 0.9878 | 24.149 → 22.105 (−8.46%) |

Full reads took **2.92% and 1.55% less time** by median within-pair ratio, respectively. The last column is **one separately instrumented pair per fixture** on the same binaries and DB bytes, not a formal median or proof that all full-read savings came from Instance. Results cover two snapshots of one design on this host; no writer speedup or general DuckDB speedup is claimed.

Correctness: **3/3 focused executions**. For 30 mapped cells (25 present, 5 NULL), the linker wrapper observed **55 → 30** materializations with identical outputs. Coverage includes narrow signed/unsigned bounds and failures, uint64 max, float/long double, bool, nullable enum/pointer replacement, empty/long/embedded-NUL strings, strict NULL error, short projection, statement reset and cross-chunk reuse. For each real DB, both Ordered and Lookup DEF matched the frozen native export byte-for-byte (including each COMPONENTS entry); the graph executable also matched the native DEF and all **1,784 backlinks**.

**Frozen identities:** A = `f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0`; B = `e1684547654b59912bc6170b77bc5dcb7567151f6ba6215c9e18605e8dccb49c` (iEDA SHA-256, not commits). Private postimages: `/tmp/fetch-once.o4fDgCtr/capped/source/src/database/edadb/core/include/edadb/backend/duckdb/`. The diff applied and reversed to the exact bytes in scratch; publication uses the identical diff bytes under the non-ignored suffix `.diff`.

| Header | Frozen preimage SHA-256 | Tested postimage SHA-256 |
|---|---|---|
| DbStatement4Duckdb.h | e130aece5ee3e3327a7739264686e889dc618f70a37350a75ffe8a74a5d15763 | 88387f2da9ef05efaf717c2f010a12289fdf2c716a4a481cf246ce547b183652 |
| DbTableOpSelect4Duckdb.h | 1e39c495c7c2f797c554791979d0888d7a9cd0d9054af31bd6e324274396ce56 | dcf34cb37f6d0e110bec88c08d7d28017e3faf8ad3e72b1b4709abaf7657763f |

[Formal/warmup samples](fetch_once_results/samples.tsv) · [Instance diagnostic](fetch_once_results/stages.tsv) · [Paired ratios and exact identities](fetch_once_results/manifest.json) · [Readback/graph receipts](fetch_once_results/gate.json) · [Build recipes](fetch_once_results/build.json) · [Unit recipes](fetch_once_results/tests.json) · [Raw timing, gate and unit logs](fetch_once_results/raw_logs.tar.gz). Private uncompressed files, DEFs, DBs and binaries: `/tmp/fetch-once.o4fDgCtr`.

## Reproduce

From the repository root, on the fixture host, with a coordinated window:

```bash
exp=src/database/edadb/test/all_nested
run=$(mktemp -d /tmp/fetch-once.XXXXXXXX)
export TMPDIR="$run"
taskset -c 12,15,17 python3 -B "$exp/fetch_once_build.py" "$run/build"
taskset -c 13 python3 -B "$exp/fetch_once.py" compile-tests "$run/build" "$run/tests"
taskset -c 13 python3 -B "$exp/fetch_once.py" gate "$run/build" "$run/gate" --tests "$run/tests"
# Only after explicit timing go:
taskset -c 0,2,4,6 python3 -B "$exp/fetch_once.py" time "$run/build" "$run/pairs" --gate "$run/gate/gate.json" --go
```

The builder verifies the accepted `f28957bd…` binary and archived manifest, copies the fixed sources, checks the two-header delta, replays all five private Release compile recipes and compares each dependency closure. It replaces and verifies the archive members, relinks iEDA and the graph oracle, and rechecks frozen link inputs. The link-only change from `-flto=auto` to `-flto=3` bounds worker count. The original fixed header bytes are recoverable with `git apply -R` in a patched private core. Do not apply the patch over unrelated live edits.

The gate runs the same mapped scalar test on both header sets, wraps executable calls to `DataChunk::GetValue` at link time, and runs the existing DuckDB statement test on candidate. No instrumentation enters either iEDA binary. The product gate independently opens copies of the accepted single-transaction, 1 MiB, all-nested filler and routed files; it checks Ordered and Lookup full DEF bytes, counts actual COMPONENTS entries, and compares live graph backlinks/virtual points and graph DEF to the accepted native oracle. This is a readback gate on previously written snapshots, not a new writer acceptance suite.

Formal timing uses one excluded warmup and four fresh process pairs per fixture, copied identical DB bytes, one DuckDB thread and Ordered reads. Two setup processes stop after LEF load on separate physical cores; only one at a time runs the full read on CPU 2 through exit. AB/BA release order alternates across rounds and mirrors across fixtures. Primary clock: synchronous Tcl `edadb_read`; secondary: release to process exit, including teardown. No DEF export, stage tracing or write in either clock. One additional paired read per fixture enables the product's stage timers; `adapter.root.Instance` is inclusive, diagnostic only, and **never pooled with formal samples**. Gate and timing each acquire all three shared nonblocking locks.
