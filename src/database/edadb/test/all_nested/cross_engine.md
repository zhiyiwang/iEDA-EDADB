# Same-batch production DEF / SQLite / ALL-nested DuckDB comparison

PASS, cherry13, 2026-12-01 (China Standard Time). Shared locks acquired 12:24:08; first warmup 12:25:53; first formal block 12:26:58; final fixture validated 12:31:20; fingerprints passed and runner finished 12:31:22. No pilot, no diagnostic samples, no pooled historical times.

## Results

Milliseconds, medians over four alternating formal blocks per fixture; one excluded warmup per route and fixture. Primary clock = synchronous Tcl command. Exit clock = parent release just before the same command through normal process exit. Columns are independent medians; clocks overlap and are not additive. Bytes below are the actual post-close file sizes, constant across the formal blocks.

| Fixture | Product | Tcl write | Tcl read | Exit write | Exit read | File bytes |
|---|---|---:|---:|---:|---:|---:|
| filler | native | 9.95 | 73.24 | 31.33 | 94.64 | 726,155 |
| filler | sqlite | 469.10 | 127.36 | 505.60 | 148.44 | 2,936,832 |
| filler | duckdb | 421.44 | 150.37 | 450.67 | 172.80 | 5,517,312 |
| routed_irt | native | 8.76 | 63.44 | 30.03 | 83.71 | 616,168 |
| routed_irt | sqlite | 464.08 | 116.09 | 500.50 | 136.86 | 2,797,568 |
| routed_irt | duckdb | 448.20 | 132.41 | 478.53 | 154.24 | 5,517,312 |

- Median **within-block** DuckDB/SQLite Tcl time ratios (lower is faster): filler write **0.974** (DuckDB faster in 3/4), read **1.181** (0/4); routed write **0.955** (4/4), read **1.141** (0/4). Native DEF was fastest on both operations. These are two snapshots of one GCD design, not a general throughput claim.
- Filler write block 2 was **964.348 ms DuckDB vs 481.047 ms SQLite**. It passed all gates and is retained; its cause was not established. Dividing the marginal write medians is not the median paired ratio.
- Native bytes are the generated DEF, not the input size or a database. The [filler](cross_engine_results_dkqx8fa8/filler-0-validation.json) and [routed](cross_engine_results_dkqx8fa8/routed_irt-0-validation.json) receipts retain the native export size and SHA-256; routed has the same size as its input but a different SHA. Generated exports and databases are not release artifacts.

## Products and correctness

| Product | Executable | SHA-256 |
|---|---|---|
| ALL nested, single transaction, checkpoint threshold 1 MiB | `/tmp/all-nested-snapshot-v1/iEDA` | `f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0` |
| Optimized production PK/FK SQLite, Ordered | `bin-release/iEDA` (repository root) | `7cb13938db7fb70ef7691f950b865c2aaf2453a4327002eff82d5d6463349a88` |
| Pre-EDADB native DEF | `/tmp/ieda-compare.LaZAQ4aa/bin-native/iEDA` | `de00f3c2306292c1a7c557948dcce302d4911c042b5bbb267ffa32683f80edf3` |

DuckDB [candidate PASS gate](results/bench-timing-v1-b4/gate.json): `/tmp/all-nested-candidate-check-v3/manifest.json`, SHA-256 `fa5ebcb2e4d76dcf1d5374c1dbb04af565ab6ed6cb697a9b8a8684b21d0b0739`. SQLite and native come from the [core_nested timing PASS manifest](../core_nested/results/manifest.json), SHA-256 `d4ecc6ae2d147d20c97166fa6d02664ab0c595225c572ae88cde89ffa963441c`. No engine replay, text-key experiment or current integrated native path.

All 20 DB writes targeted nonexistent files in fresh private directories; DB and possible journal/WAL/SHM sidecars were checked. Each closed DB was reopened in a separate product process without write selectors or probes. All exports matched both their **same-block pre-EDADB native bytes** and the frozen native SHA. Independent catalog checks found 15 DuckDB roots, 11 with STRUCT/LIST payloads, in each of 10 DBs. The 10 SQLite DBs matched the full catalog digest from the historical production filler and routed files (`/tmp/nested-timing-v4/{filler,routed_irt}-1-sqlite.db`, ordered `sqlite_master(type,name,sql)`: `a1ac53ab4978518e9f0d7ef83144e0e87ccbb4c16bb8f322fb8d87aab6bb105f`, 41 tables) and passed `foreign_key_check` and `quick_check`. Catalog and export verification are outside both clocks.

## Clock boundary and rerun

- Same hot source DEF and LEFs for each fixture; pre-read the DBs for restores. Three fresh processes stage on different physical cores, then stop at the Tcl barrier. All threads are pinned to CPU 2 and only one command is released at a time, through exit. Formal route order reverses in adjacent blocks, rotates between pairs, and mirrors across fixtures. DuckDB reports one thread. Both DB readers request Ordered.
- Native write times `def_save` after untimed input import; native read times `def_init` on the same original input. Each has a separate process/exit clock. DB write includes fresh schema, data and commit; DuckDB write includes the reused threshold/transaction receipt probe. DB read times `edadb_read`, without timing DEF export.
- Tcl stops when the command returns; it includes only closes that have already run. The frozen DuckDB file writer closes its owned connection before returning (`def_write_edadb.cpp:69` under its build's source snapshot). The separate close diagnostic in `/tmp/cost-now-1221/1-filler/{write,read}.log` shows final DuckDB close **before** the Tcl write record, **after** the Tcl read record. No diagnostic timings enter this batch. SQLite close was not instrumented; use release→exit when teardown must be included. The exit clock also includes Tcl logging, flow exit and other cleanup; subtracting clocks does not isolate close or prove device durability.

[Manifest and fingerprints](cross_engine_results_dkqx8fa8/manifest.json) · [all 60 raw clock rows](cross_engine_results_dkqx8fa8/samples.tsv) · [formal medians and all within-block Tcl ratios](cross_engine_results_dkqx8fa8/summary.json) · [per-fixture/block validation receipts](cross_engine_results_dkqx8fa8/). An independent read-back checked all recorded evidence hashes, independent export bytes, retained file sizes, 48 formal / 12 warmup rows and nonoverlap of all 60 CPU 2 windows.

From this directory: `python3 -B cross_engine.py` fingerprints the products and gates only. With a newly coordinated exclusive window and explicit GO, `python3 -B cross_engine.py --go` acquires the existing three locks nonblocking and creates a new private raw directory and a separate evidence batch. It never resumes an existing batch. No production files were modified by this experiment.
