# What is inside the ~41 ms DuckDB read init?

**The DuckDB database constructor takes 36.59 of 40.95 ms on filler (89.4%).** Opening the SQL connection is only 0.024 ms. The late thread SET and its verification are real costs, but together they account for 3.22 ms, not the other 36 ms. Routed shows the same split in a single diagnostic read.

## Actual product — mutually exclusive wall times

Arithmetic means, ms; percentages use **read init**, not Tcl time or GO→exit. The first four components are independent `LD_PRELOAD` entry/return timings on the real DuckDB calls; the last is **not independently timed**.

| Read stage | Filler (3 processes) | Share | Routed (1 process) |
|---|---:|---:|---:|
| DuckDB constructor, target file, null config | 36.593 | 89.37% | 36.812 |
| Connection constructor on that instance | 0.024 | 0.06% | 0.025 |
| `Query("SET threads = 1")` | 2.403 | 5.87% | 2.480 |
| `Query` verifying `current_setting('threads') = 1` | 0.815 | 1.99% | 0.845 |
| Uninstrumented remainder: stage minus four calls | 1.111 | 2.71% | 1.094 |
| **Read init** | **40.946** | **100%** | **41.256** |

Filler stages in execution order: **40.771, 41.194, 40.873** ms. The four calls cover 97.29% of filler init and 97.35% of routed init. As a calibration independent of this probe, the [previous stage diagnostic](cost_now.md) on this exact executable measured 40.71 / 40.88 ms. It used different processes and a close probe; the small between-batch difference is not an estimate of instrumentation overhead.

**Boundaries verified against the frozen build, not inferred from the log order:**

- [Reader](../../../manager/builder/def_builder/def_read_edadb.cpp#L146): init surrounds setting the iDB helper and `initReadDb`; reading design roots and reconstructing iDB are in the *next* stage. LEF setup, wrapper time, process teardown and final DB close are outside init. Outer adapter detail timers overlap the stage and must not be added to the table.
- [Read adapter](../../idb/edadb_idb_init.cpp#L120) → [core](../../core/include/edadb.h#L158) → [DuckDB manager](../../core/include/edadb/backend/duckdb/DbManager4Duckdb.h#L28): check library version, open target DB **with no DBConfig**, construct Connection, then run the two queries on that session. The product emitted exactly one successful configuration receipt per read. The probe matches file, DB and session, not every Connection constructed internally by DuckDB; it forwards the original arguments, injects no queries, and emits its records at exit. Times are CLOCK_MONOTONIC wall, not CPU or syscall times.
- After verification the adapter sets primary-key traits and calls `initAllTables(false)`: obtain C++ table definition mappings for 15 roots, **not** create SQL tables or read all their design rows. These operations, the helper, wrapper/result destruction, probe lookup/dispatch and stage bookkeeping are included in the remainder as applicable. No separate claim of “1.11 ms of mapping” or “36.59 ms of catalog parsing.”

## Controlled comparison — fresh standalone processes, same files and library

Six pairs per file, rotating file order and balancing default-first/early-first. CPU 2, prewarmed files; no iEDA, preload, LEF, design scans or exports. Each pair reopens the *same path* in normal read/write mode, with null config versus explicit pre-open `maximum_threads=1`. Both then run the **same SET and verification**. DuckDB reported 40 versus 1 thread before SET and 1 after it. Table-count query ran after timing: 15 user tables in each 5,517,312-byte snapshot, zero in the existing 12,288-byte empty file. File hashes unchanged; no WAL left. Total includes constructing the explicit config (~0.20 ms), both constructors, the thread observation (~0.001 ms) and both checked queries including result destruction; it excludes close.

| File | Constructor default → early (ms) | SET default → early (ms) | Total default → early (ms) | Paired saving mean [min, max] (ms) |
|---|---:|---:|---:|---:|
| Filler | 22.562 → 20.387 | 2.388 → 0.216 | 25.656 → 21.439 | **4.216 [3.810, 4.969]** |
| Routed | 22.446 → 20.303 | 2.407 → 0.216 | 25.547 → 21.356 | **4.191 [3.959, 4.410]** |
| Empty on disk | 17.696 → 15.720 | 2.362 → 0.226 | 20.738 → 16.762 | **3.977 [3.487, 4.232]** |

- Even a clean empty file at one thread costs **15.72 ms** in the constructor. The populated-minus-empty constructor difference is **4.87 ms default / 4.67 ms early** for filler. This isolates a file-content-dependent increment in this harness, *not* pure catalog time: file size, metadata, schema and stored contents change together. Empty open still includes the engine and its built-in catalog and file handling; this is not a cold-storage test.
- **Calibration limit:** the null-config harness reproduces filler Connection and SET closely (0.021 vs 0.024 ms; 2.388 vs 2.403 ms), but its constructor is **14.03 ms shorter** than the real product's (22.56 vs 36.59 ms). That unexplained difference is *inside* constructor time, not the adapter remainder. Do not subtract the empty-file baseline from the product constructor or call the difference iEDA overhead. No measurement here isolates internal DuckDB subroutines.
- Early threads are a **few-ms hypothesis**, not a way to eliminate init. If the entire neutral filler difference transferred unchanged, 4.22 ms would be ~10.3% of init but only ~2.4% of the observed 172.62 ms GO→exit full read. **Neither is a measured product improvement.** The [earlier, different Pin-layout product A/B](../../docs/performance/sky130-filler-results.md#connection-options) observed 7.96% / 7.63% median paired complete-read reductions, below its 10% retention gate. Its [worker count](../storage_block/read_scout_product.md) supports the startup/late-SET explanation in that build; it is not a current-product thread count. The early option was not adopted. No product A/B, persistent-handle reuse, skipped validation or relaxed reopen/close semantics in this diagnostic.

## Provenance and replay

2026-12-01, cherry13. Product timed serially 12:47:24–12:48:06 CST (including setup); controls finished 12:48:39, slot released. This is a **stage diagnostic**, not a formal throughput batch. Accepted Release binary SHA-256 `f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0` (not a commit); [build and snapshot file hashes](results/bench-timing-v1-b4/build.json), [gate](results/bench-timing-v1-b4/gate.json), [SDK, Tcl/LEF/DEF and formal identities](results/bench-timing-v1-b4/manifest.json). Parent `071d1e7fd`, core `03b43ee47`, plus snapshotted changes. Constructor `dladdr` and harness `ldd` resolve the same DuckDB 1.5.6 library, SHA-256 `3f4962cdd266eab2b479a5b5a4a6d063d279b2954ae814ed00385d553b747633`.

Private copies of [the preceding diagnostic's](cost_now.py) first filler and routed single-transaction, 1 MiB checkpoint DBs, not regenerated lookalikes. The same copies were used throughout both batches. Origin write log hashes match [previous receipts](cost_now_receipts.json) and name the corresponding DEFs. Product log counts match 2,604/1,460 instances and 677 nets. Read flags: Ordered, stage on, both thread environment variables 1, default layout, no txn/checkpoint override; LEFs loaded before GO. No fresh native-export comparison: semantic acceptance belongs to the existing gate, not to a timer.

[Product raw clock pairs, stage receipts, identities, log hashes](init_cost_product.json) · [all 36 control rows, ns](init_cost_controls.tsv) · [passive probe](init_cost_probe.cpp) · [neutral harness](init_cost_control.cpp). Full logs and private copies: `/tmp/init-cost-APwSNd0J`. From this directory, offline:

```bash
python3 -B init_cost_audit.py          # arithmetic and archived receipts only; starts no DB or product
python3 -B init_cost_audit.py --local  # additionally verify frozen sources, SDK/driver, originating and new logs, DBs
```

Only in a **newly allocated serial slot**, with the frozen inputs still present:

```bash
raw=$(mktemp -d /tmp/init-cost-XXXXXXXX); export TMPDIR="$raw"
duck=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
g++ -std=c++17 -O2 -shared -fPIC init_cost_probe.cpp -I"$duck" -ldl -o "$raw/probe.so"
python3 -B init_cost_run.py "$raw"
g++ -O2 -std=c++17 init_cost_control.cpp -I"$duck" -L"$duck" -Wl,-rpath,"$duck" -lduckdb -o "$raw/control"
python3 -B init_cost_controls.py "$raw"
```
