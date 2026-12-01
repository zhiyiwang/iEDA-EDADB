# Ordered full-design benchmark

The primary pair uses **one verified executable**: write a fresh database with
`EDADB_DUCKDB_NESTED_ROOT=iNetSD` or `iNetSD,iPinSD`, then restore it without a
selector. This isolates adding nested Pin under the candidate's shared Net/Pin
traversal. The third arm is the verified [old pin-batch product](../pin_batch/results/formal/manifest.json)
writing Net-only. Its *new Net-only / old Net-only* contrast detects a common-path
change but cannot attribute it to traversal alone: v2 also closes the file
inside the adapter write command, unlike the old control. Both binaries open
DuckDB with its engine default, then set one session thread. The candidate's
requested thread flag is not evidence of single-thread startup. No historical
times are reused.

## Verified result: 2026-11-30

The [v2 formal batch](results/formal/nested-inline-v2-formal-3way/report.md)
ran 23:05–23:28 CST **after** the v2 product gate and the separate core runs
finished. Below are full release-to-exit medians in milliseconds. Percentage
changes are medians of paired ratios, not ratios of column medians.

| Design / command | Old Net | V2 Net | V2 Net+Pin | Pin vs V2 Net | Pin faster | V2 Net vs old |
|---|---:|---:|---:|---:|---:|---:|
| Filler write | 555.807 | 559.007 | 590.163 | +5.57% | 1/6 | +0.49% |
| Filler read | 194.536 | 195.041 | 188.793 | −2.61% | 6/6 | +0.07% |
| Routed write | 524.682 | 526.923 | 607.540 | +15.30% | 0/6 | +0.73% |
| Routed read | 175.960 | 176.029 | 170.284 | −3.25% | 6/6 | −0.11% |

On these two snapshots the Pin layout improved every full read, but writes
were slower in 11/12 pairs. The Net-only cross-build paired medians all lie
within 0.74% of the old control; six pairs do not establish equivalence.
All observations are retained, including a routed Net+Pin write at 1.91×
its paired V2 Net time. These results do not identify the cause of write
variability or predict benefits on larger Pin graphs.

[Raw paired times](results/formal/nested-inline-v2-formal-3way/pairs.tsv) ·
[raw process clocks](results/formal/nested-inline-v2-formal-3way/samples.tsv) ·
[identities and hashes](results/formal/nested-inline-v2-formal-3way/manifest.json) ·
[v2 source/build](results/formal/nested-inline-v2-formal-3way/candidate-build.json) ·
[old source/build](results/formal/nested-inline-v2-formal-3way/old-build.json).

## What these inputs exercise

| Sky130 GCD DEF | Bytes | Instances (filler masters) | Regular nets | IO pins | Ports / shapes / rects | Net instance / IO pin refs | Segments / points / via refs |
|---|---:|---:|---:|---:|---:|---:|---:|
| `iPL_filler_result.def` | 726155 | 2604 (1760) | 677 | 56 | 56 / 56 / 56 | 1730 / 54 | 8997 / 14256 / 3716 |
| `iRT_result.def` | 616168 | 1460 (616) | 677 | 56 | 56 / 56 / 56 | 1730 / 54 | 8997 / 14256 / 3716 |

`python3 -B pairs.py dimensions` verifies and scans the actual inputs. The
physical counts were also checked on the accepted Net-only files in
`/tmp/start-one-check-final/{filler,routed_irt}/candidate.db`: at each Pin
child level, all 56 parent groups had exactly one child. The formal manifest
retains the matched product gate's per-level counts/maxima and the run records
fresh DB layouts and Net routing counts. Both DEFs have two special nets and
four via definitions. The extra 1144 instances are filler; these are **not**
two different Pin or routing scales. The 1730 ordinary Net-to-instance
references are not top-level Pin roots.

## Running and reading the evidence

Do not start while the product/core checks, compilers (including SQLite), or
other measurements are active. Use the actual final product gate path and
verified SHA, not a digest computed from an unverified executable. From here:

```bash
python3 -B pairs.py run /path/to/verified/iEDA /tmp/FRESH_BATCH \
  --gate /path/to/check/manifest.json --verified-sha256 VERIFIED_SHA --host-clear --publish
```

CPU 2; per design one warmup triple and six formal serial triples (all six
role permutations, reversed between designs). For each triple: three fresh
writes, three Ordered restores in the same order, then three independent
untimed DEF-export checks against the native oracle. Prewarm LEFs and source
DEF before each process, plus the route's own complete DB before restore.

The primary **full** clock spans command entry through normal process exit,
including final close; the **Tcl** clock ends at synchronous command return.
Both exclude LEF initialization and native DEF import/export. Across binaries
only full release-to-exit is comparable: Tcl values are retained raw but
cross-version Tcl ratios/deltas are deliberately blank. Do not add the two
clocks or call their difference pure DuckDB close time.

Only PASS batches are published under `results/formal/<batch>/`:
`pairs.tsv` gives three raw times per block/clock/operation and both ratios;
`samples.tsv` records the process clocks, order and RSS; `report.md` and
`summary.json` report formal medians, signed paired deltas and win counts.
Ratios are medians of within-triple ratios. `manifest.json` pins raw output,
inputs, LEFs, runners and gates; both build manifests carry source fingerprints.
The heavy DBs, exports and individual process logs stay in the raw directory.

**First gate, 2026-11-30:** no performance sample was taken for candidate
`5290a68ce8ab49e5a84e165d124e0711298c3de28948ef0d1c54bb8e1769a99e` on
the basis of `/tmp/nested-inline-check-v1/manifest.json`. That gate reported
FAIL for `design_fields`, `design_fallback`, `die_polygon` and `multi-rect`.
The read-only workload checks and mock scheduling checks are not performance
evidence. A later formal run must name its own passing product gate.
