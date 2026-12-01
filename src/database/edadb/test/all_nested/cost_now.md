# Where all-nested time goes — 2026-12-01, Sky130 GCD

**Filler: COMMIT is the largest write cost (238.89 ms, 52.66%); read init and Instance are essentially tied (40.71 and 40.37 ms), followed by Net (34.76 ms).** The 30.21 ms outside the write Tcl command is **not** DuckDB close: the final database destructors ran *inside* that command. On read they ran *after* the command.

Independent diagnostic on `cherry13`, CPU 2, 12:22:40–12:24:07 CST (87 s including tool startup). Four fresh DBs, eight serial processes, no extra warmup or sync batch. Accepted Release SHA256 `f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0`. This is a binary hash, **not** a Git commit: [frozen build](results/bench-timing-v1-b4/build.json) has parent `071d1e7fd`, core `03b43ee47` plus snapshotted changes. No rebuild or product edit.

## Measured rows

**Total = parent GO to pidfd exit**. Excludes LEF preparation, write-side DEF import and any export; includes adapter init, synchronous command and process teardown. All times ms. Work = adapter data stage **minus explicit COMMIT** on write; complete root-read stage on read. Each write had exactly one BEGIN and one COMMIT, no separate schema commit. Final close = raw monotonic envelope from last Connection destructor entry to DuckDB destructor return, *not* all time until exit.

| Pair | Snapshot | Op | Total | Tcl | Init | Work | COMMIT | Final close | Outside Tcl |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | filler | write | 460.53 | 429.25 | 63.55 | 99.52 | 247.24 | 8.04 | 31.28 |
| 1 | filler | read | 174.45 | 151.51 | 40.89 | 105.77 | — | 3.85 | 22.94 |
| 2 | routed | write | 383.96 | 354.96 | 73.31 | 82.66 | 179.81 | 8.20 | 29.00 |
| 2 | routed | read | 155.16 | 132.60 | 40.88 | 88.27 | — | 3.74 | 22.57 |
| 3 | filler | write | 486.30 | 455.13 | 64.46 | 99.30 | 272.41 | 8.00 | 31.17 |
| 3 | filler | read | 173.45 | 150.41 | 40.68 | 105.08 | — | 3.80 | 23.03 |
| 4 | filler | write | 414.17 | 385.98 | 71.17 | 99.71 | 197.03 | 7.12 | 28.19 |
| 4 | filler | read | 173.05 | 150.40 | 40.58 | 105.10 | — | 3.75 | 22.66 |

## Exclusive attribution

Arithmetic mean ms and share of **sum of GO→exit walls for the same design/op**. Each column partitions one total, up to rounding. Rows for individual roots are not added back into a parent data timer. Every other root and the small unnamed data residual are in “remaining data.” Ordered root time includes database access and iDB reconstruction together.

| Wall bucket | Filler write, n=3 | Routed write, n=1 | Filler read, n=3 | Routed read, n=1 |
|---|---:|---:|---:|---:|
| Total | **453.67** | **383.96** | **173.65** | **155.16** |
| Adapter init | 66.39 (14.6%) | 73.31 (19.1%) | 40.71 (23.4%) | 40.88 (26.3%) |
| Create, including BEGIN | 10.85 (2.4%) | 10.88 (2.8%) | — | — |
| Explicit COMMIT | 238.89 (52.7%) | 179.81 (46.8%) | — | — |
| Instance | 41.27 (9.1%) | 23.51 (6.1%) | 40.37 (23.2%) | 24.40 (15.7%) |
| Net | 40.21 (8.9%) | 41.09 (10.7%) | 34.76 (20.0%) | 34.79 (22.4%) |
| SpecialNet | 5.32 (1.2%) | 5.22 (1.4%) | 8.43 (4.9%) | 7.30 (4.7%) |
| Remaining data | 12.70 (2.8%) | 12.85 (3.3%) | 21.76 (12.5%) | 21.79 (14.0%) |
| Final close | 7.72 (1.7%) | 8.20 (2.1%) | 3.80 (2.2%) | 3.74 (2.4%) |
| Staged other excluding close + Tcl wrapper | 0.09 (<0.1%) | 0.10 (<0.1%) | 4.74 (2.7%) | 3.44 (2.2%) |
| Outside Tcl excluding close | 30.21 (6.7%) | 29.00 (7.6%) | 19.08 (11.0%) | 18.82 (12.1%) |

- **Write work vs COMMIT:** filler data work 99.51 ms (21.9%), routed 82.66 ms (21.5%). If “non-commit” means *all remaining wall*, including init, DDL and teardown, it is 214.78 ms (47.3%) / 204.15 ms (53.2%) instead. COMMIT varied by 75.38 ms on filler; data work varied by only 0.41 ms.
- **Read residual:** the 15 root timers leave just 0.013 / 0.009 ms inside the filler/routed data stage. The 4.74 / 3.44 ms Tcl-minus-staged-command residual is separate wrapper/setup/return time, not an unmeasured Net or Instance substage. No attempt to assign it all to DB open.
- **Raw wall check on init:** from GO to final close entry, subtract only the measured data stage and DDL. This leaves 66.52 / 73.45 ms on write versus staged init 66.39 / 73.31; 45.88 / 44.74 ms on read versus 40.71 / 40.88. The latter residual includes the wrapper and scheduling; it is **not** a separately probed pure open interval. Launch→GO itself averaged 10,364 / 10,273 ms on write and 10,264 / 10,265 ms on read, mainly the excluded harness/product preparation, not EDADB init.
- **Raw wall check on close:** last destructor return→process exit was 30.17 / 28.96 ms on write and 18.66 / 18.40 on read. Outside Tcl = GO→exit minus Tcl wall, so it includes GO dispatch as well as exit. It is not exact command-return→exit, and it should not be summed with the close-end→exit interval. The earlier short-lived Connection destruction was not counted as final close.
- **Scope:** all four DBs closed without WAL, reopened successfully, size 5,517,312 bytes; fresh native export comparisons were not repeated. [Accepted correctness gate](results/bench-timing-v1-b4/gate.json) covers the same input snapshots: 2,604 / 1,460 Instance rows, 677 Net rows, 56 Pin rows and 2 SpecialNet rows each. Independent four-block [formal medians](results/bench-timing-v1-b4/report.md) for this configuration: filler 414.283/170.695 ms write/read, routed 377.678/152.270 ms; no formal or legacy timings enter the diagnostic denominator.

## Sync evidence, separate observations

Re-audited the hash-matched write logs from the [earlier single/1 MiB sync batch](results/bench-sync-v1-b4/sync.tsv), **one other process per design**, same binary and layout. Raw start/end times and TID establish nesting, not just counts. All observed syncs were successful `fsync` calls on the DB on the commit thread; no WAL sync or `fdatasync`. First call occurred before the init/config receipt; the other two were fully inside the measured SQL COMMIT call.

| Snapshot | Pre-config fsync ms | In-COMMIT fsync ms | Total sync ms (3 calls) | SQL COMMIT ms | % of that COMMIT in fsync |
|---|---:|---:|---:|---:|---:|
| filler | 28.23 | 117.26 + 33.35 | 178.84 | 214.38 | 70.3% |
| routed | 51.68 | 84.81 + 24.97 | 161.46 | 171.75 | 63.9% |

Thus neither “all COMMIT is sync” nor “all sync is in COMMIT” describes these traces. No sync times were subtracted from or added to today's stage rows. These are time spent inside intercepted libc calls, not a device-level latency profile.

## Evidence and replay

[Per-run clocks, all 15 root times and residuals](cost_now_rows.tsv); [monotonic timestamps, EDADB/config/close records, sync events and full log hashes](cost_now_receipts.json). TSV columns **from init onward** are exclusive; preceding columns are overlapping wall clocks/checks. Full logs/DBs are under `/tmp/cost-now-1221`. Reuses the accepted configuration probe and completion Tcl, the shared nonblocking locks, and the destructor interception points from the legacy storage-block diagnosis. Stage timers were enabled, write selector unset, snapshot txn single, `BENCH_CHECKPOINT_MIB=1`, both `EDADB_DUCKDB_THREADS=1` and `EDADB_BENCH_DUCKDB_THREADS=1`; each write returned the 1.0 MiB session receipt. Fresh Ordered readers had no checkpoint/txn/layout override, only the passive destructor probe. The read process does not export a DEF.

```bash
cd src/database/edadb/test/all_nested
python3 -B cost_now_audit.py | diff -u cost_now_rows.tsv -   # offline; must match
python3 -B cost_now_audit.py sync                           # offline; old sync clocks
# Only in another released host slot, with a fresh private output path:
python3 -B cost_now.py /tmp/cost-now-NEW
python3 -B cost_now_audit.py capture /tmp/cost-now-NEW
```
