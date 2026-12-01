# Native DEF boundary diagnostic — Sky130 GCD filler

**PASS, 2026-12-01, cherry13.** Slots held 12:51:53–12:53:47 CST. Native executable SHA-256 `de00f3c2306292c1a7c557948dcce302d4911c042b5bbb267ffa32683f80edf3`. On local ext4, the arithmetic mean public write rose from **9.977 to 142.376 ms** (paired mean increase **132.399 ms**). The formatter window did not grow: 9.476 vs 9.301 ms. The file fsync alone took 297.897 ms in block 3; that accepted observation is retained. These four pairs describe this run, not a stable storage latency or a direct DB-vs-file commit comparison.

| Formal pair | Write order | Normal write | Durable write | Durable − normal | File fsync | Dir fsync | Normal fresh read | Durable fresh read |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | N,D | 9.575 | 67.054 | 57.479 | 40.134 | 16.821 | 75.677 | 75.652 |
| 2 | D,N | 9.982 | 111.737 | 101.755 | 68.420 | 33.440 | 75.230 | 76.473 |
| 3 | N,D | 9.414 | 325.132 | 315.718 | 297.897 | 16.876 | 74.879 | 75.529 |
| 4 | D,N | 10.935 | 65.580 | 54.645 | 39.412 | 16.715 | 75.232 | 75.547 |

Means in ms (n=4 per row). Public = entire synchronous Tcl operation. **Pre, open, body, close, post** partition its inner monotonic bracket. The exit clock overlaps the command. Durability is a writer property: both read rows run the same native reader.

| Operation | Public | Pre | Payload open | Payload body | Payload close | Post | GO→exit |
|---|---:|---:|---:|---:|---:|---:|---:|
| Write normal | 9.977 | 0.280 | 0.022 | 9.476 | 0.174 | 0.016 | 30.501 |
| Write durable | 142.376 | 0.296 | 0.011 | 9.301 | 0.171 | 132.590 | 164.678 |
| Read normal output | 75.255 | 0.210 | 0.015 | 69.924 | 0.008 | 5.088 | 95.997 |
| Read durable output | 75.800 | 0.191 | 0.016 | 70.296 | 0.008 | 5.281 | 96.609 |

Every write had **2 target opens / 2 clean closes**, every read **1 / 1**. Across both write streams, mean summed fopen/fclose was 0.088/0.180 ms normal and 0.038/0.176 ms durable. After both closes, each durable write had **1 file fsync** (mean 111.466 ms), **1 rename** (0.029 ms), **1 directory fsync** (20.963 ms), all successful. No libc fsync/fdatasync was observed inside any normal command or fresh read. No sync-call time is added to the public clock.

All 10 outputs (8 formal, 2 warmup) were byte-identical to the original filler, 726,155 bytes, SHA-256 `b2a8ade6f7e74f620491f56914a34d8fb89dd3efe957e4dc3ec4a42d50104c5e`. All 10 new readers logged 2,604 instances, 56 IO pins, 677 nets (8,997 segments), 2 special nets (639 segments). Offline audit also checked the 20 disjoint release→exit windows, log hashes, per-row payload intervals and exclusive bucket sums. This is **not** the phase trio's timing batch: use its own native samples for same-batch ratios.

[All 20 raw rows](def_boundary_rows.tsv) · [PASS manifest and exact build command](def_boundary_manifest.json). Raw logs, snapshots, compiled probe and generated Tcl: `/tmp/def-boundary-dvvzp8fn`. The manifest's samples SHA covers the retained TSV byte-for-byte.

From this directory, `python3 -B def_boundary.py` fingerprints the native executable, DEF, LEFs and common drivers, then builds the probe and Tcl driver in a fresh private directory. No iEDA process starts. Only in an explicitly reserved host slot: `python3 -B def_boundary.py --go --wait-seconds 180`. A busy lock drops the entire partial reservation before retry; timeout starts no samples. No product changes.

## Share the passive probe

Use the preparation's `def_boundary_probe.so` in `LD_PRELOAD` for **only the native child**, and set `DEF_BOUNDARY_TARGET` to the exact absolute plaintext DEF path. Separate read and write processes avoid attributing the write-side setup import to the test. No change to Tcl is needed to collect stream times. The optional Tcl extension (`load $::env(DEF_BOUNDARY_SO) Defboundary`) supplies a matching monotonic clock and the durable helper.

`DEF_STREAM <mode> <open-enter> <open-return> <close-enter> <close-return> <ferror> <fclose-rc>` (tab-separated, Linux CLOCK_MONOTONIC nanoseconds). Accept exactly one successful `r` row on read, two successful `w+` rows on write, non-overlapping and inside that command; require both error fields zero. For each formal row, **payload body ms = (close-enter − open-return) / 1e6 on the last stream**. Report the arithmetic mean separately by operation and route over the four formal blocks; no warmup, pooled historical rows, or ratio of independently timed phases. All-open/all-close sum the actual libc intervals across matching streams.

In the native build source under `/tmp/ieda-compare.LaZAQ4aa/native/`:

- Read: `IdbBuilder::buildDef` → `IdbDefService::DefFileInit` (sets path, no file open) → `DefRead::createDb`. The payload window includes reader setup, `defrRead` with iDB callbacks, buffered input, and reader cleanup. After `fclose`, `buildNet`, `buildBus`, `log` and the enclosing `DataManager::initDef` still do work. Neither the window nor Tcl time minus stdio time is pure parser time.
- Write: `IdbBuilder::saveDef` → `IdbDefService::DefFileWriteInit` (first open/close, file creation check) → `DefWrite::writeDb` → `initFile`, `writeChip`, `closeFile`. Payload body includes formatting and buffered writes. Native code does not reliably propagate stream errors to Tcl; the probe checks the real stream error flag and both close returns.

## What is compared

One excluded warmup pair and four formal normal/durable pairs (AB, BA, AB, BA). Both lanes use the exact SHA-pinned pre-EDADB product, common LEF/source prewarming, separate setup cores, stopped/pinned children, and serial GO→exit on CPU 2. Each write imports the same source outside the command. Each read is a new native process opening **its own writer's published file**. A separate parent reopen/SHA and the fresh reader's actual design/segment counts are mandatory. No DB timing runs in this batch.

- **Normal:** actual `def_save` to a new public path. **Durable:** inside the public write timer, exclusively create a new same-directory temp in a private trial directory, call actual `def_save` on it, require two clean closes, reopen and check file fsync/close, rename to the public name, then check parent-directory fsync/close before reporting success. Failures invalidate the sample. No second serializer, external helper process or preexisting destination. Timing includes instrumentation on both arms.
- The raw `DEF_COMMAND` monotonic bracket partitions into pre-payload, payload fopen, payload body, payload fclose and post-payload. The write check stream is inside pre-payload. In the durable lane the two syncs and rename are **inside** post-payload, not additional wall time. The common Tcl clock spans the whole public operation; GO→exit additionally includes dispatch, logs and teardown. Read/write setup excluded.
- `DEF_IO` measures intercepted libc fsync/fdatasync and the helper's actual rename, including rc and path. It is not a block-device trace or crash injection. Same-directory atomic **publication of one complete file** in an established directory is not a database transaction: no isolation, rollback of changes across objects, constraint checking, or equivalent WAL/commit protocol is claimed. A failed directory sync after rename is not a rollback guarantee.
