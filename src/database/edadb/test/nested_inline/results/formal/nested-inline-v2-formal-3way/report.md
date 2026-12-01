# Ordered full-product comparison

Raw run directory: `/tmp/nested-inline-v2-formal-3way`; host `cherry13`, CPU 2.
The primary contrast changes only the selector on the same candidate executable. The secondary old-to-new Net-only contrast measures the whole product change, not just traversal. V2 closes the file inside the adapter write command; the old product closes it at process exit. Only release-to-exit is compared across binaries. DuckDB opens with engine defaults; session SET threads=1 is verified, not a one-thread startup. No historical times enter either contrast.

- Candidate: `/tmp/nested-inline-duck-v2/iEDA` (`2def14ca55ce20644e587e69469161f7f591990a6359100ab85945a8eb383876`).
- Old pin-batch-v1: `/tmp/pin-batch-duck-v1/iEDA` (`e02b41406448fd11d882aa2fc7876d44d65830ea2b884faf7736683e04478d42`).
- See candidate-build.json and old-build.json for source snapshots, revisions and build commands; manifest.json pins the acceptance evidence, drivers, input and output hashes.

## Actual workloads

| Design | DEF bytes | Instances (filler masters) | IO pins | Ports/shapes/rectangles | Nets | Regular segments/points/via refs |
|---|---:|---:|---:|---:|---:|---:|
| filler | 726155 | 2604 (1760) | 56 | 56/56/56 | 677 | 8997/14256/3716 |
| routed_irt | 616168 | 1460 (616) | 56 | 56/56/56 | 677 | 8997/14256/3716 |

These are two snapshots of the same GCD design, not two independent Pin scales. The physical child counts refer to top-level IO pins, not ordinary Net-to-instance pin references.

## Formal medians

One excluded warmup triple; six serial triples per design covering all role permutations. For each triple, all writes then all reads in the same order; each restore uses its own fresh DB. A separate untimed restore checks the native DEF hash of every file. Inputs are prewarmed.
Full = immediately before command release to normal process exit, including database close; excludes LEF setup, DEF import and DEF export. Tcl = synchronous command only. These clocks observe the same operation and are not summed.

| Design | Clock | Command | Old Net ms | New Net ms | New Net+Pin ms | Paired (Net+Pin)/Net | Faster / 6 | Paired new/old Net | Faster / 6 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| filler | release_to_exit_ms | write | 555.807 | 559.007 | 590.163 | 1.0557 | 1 | 1.0049 | 2 |
| filler | tcl_ms | write | 512.541 | 526.813 | 557.985 | 1.0592 | 1 | n/a | n/a |
| filler | release_to_exit_ms | read | 194.536 | 195.041 | 188.793 | 0.9739 | 6 | 1.0007 | 2 |
| filler | tcl_ms | read | 171.293 | 171.308 | 166.450 | 0.9710 | 5 | n/a | n/a |
| routed_irt | release_to_exit_ms | write | 524.682 | 526.923 | 607.540 | 1.1530 | 0 | 1.0073 | 3 |
| routed_irt | tcl_ms | write | 481.649 | 496.659 | 575.803 | 1.1580 | 0 | n/a | n/a |
| routed_irt | release_to_exit_ms | read | 175.960 | 176.029 | 170.284 | 0.9675 | 6 | 0.9989 | 3 |
| routed_irt | tcl_ms | read | 153.500 | 153.487 | 148.037 | 0.9636 | 6 | n/a | n/a |

Ratios are medians of within-triple ratios; below 1 means the numerator took less time. Win counts describe these six blocks, not statistical significance. pairs.tsv contains every raw three-way time, order, signed difference and ratio, including warmups. samples.tsv retains both clocks, launch-to-exit and peak RSS for each process.

Reproduce in a fresh directory after verification and builds clear:

```bash
python3 -B src/database/edadb/test/nested_inline/pairs.py run /tmp/nested-inline-duck-v2/iEDA /tmp/NEW_BATCH --gate /tmp/nested-inline-check-v2/manifest.json --verified-sha256 2def14ca55ce20644e587e69469161f7f591990a6359100ab85945a8eb383876 --host-clear --publish
```
