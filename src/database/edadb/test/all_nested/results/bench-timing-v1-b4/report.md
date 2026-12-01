# Sky130 snapshot timings

Binary SHA256: `f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0`.
Correctness gate: `/tmp/all-nested-candidate-check-v3/manifest.json`. Raw files: `/home/zhiyiwang/cs/arch/eda/iEDA-EDADB/src/database/edadb/test/all_nested/bench-work/bench-timing-v1-b4`.

Medians of 4 formal blocks in milliseconds. Release to process exit includes final close; LEF setup, native DEF import/export and layout inspection are outside this clock.

| Design | Txn | MiB | Layout | Write ms | Read ms |
|---|---|---:|---|---:|---:|
| filler | single | 1 | all | 414.283 | 170.695 |
| filler | single | 1 | mixed | 509.765 | 188.630 |
| filler | single | 1 | rel | 3957.805 | 291.089 |
| filler | single | 16 | all | 523.293 | 170.404 |
| filler | single | 16 | mixed | 596.379 | 188.152 |
| filler | single | 16 | rel | 3966.953 | 295.835 |
| filler | split | 1 | all | 475.146 | 170.058 |
| filler | split | 1 | mixed | 564.864 | 188.204 |
| filler | split | 1 | rel | 4093.274 | 290.870 |
| filler | split | 16 | all | 590.684 | 170.763 |
| filler | split | 16 | mixed | 664.444 | 189.362 |
| filler | split | 16 | rel | 4055.951 | 292.847 |
| routed_irt | single | 1 | all | 377.678 | 152.270 |
| routed_irt | single | 1 | mixed | 498.339 | 169.032 |
| routed_irt | single | 1 | rel | 3967.199 | 273.769 |
| routed_irt | single | 16 | all | 483.909 | 151.920 |
| routed_irt | single | 16 | mixed | 588.836 | 169.834 |
| routed_irt | single | 16 | rel | 3967.756 | 275.120 |
| routed_irt | split | 1 | all | 444.248 | 153.118 |
| routed_irt | split | 1 | mixed | 539.056 | 170.527 |
| routed_irt | split | 1 | rel | 4057.259 | 274.846 |
| routed_irt | split | 16 | all | 550.683 | 151.600 |
| routed_irt | split | 16 | mixed | 628.729 | 169.059 |
| routed_irt | split | 16 | rel | 4072.840 | 273.025 |

See `summary.json` for within-block ratios (numerator/denominator), signed deltas and Tcl timings. `samples.tsv` includes the excluded warmup, both clocks, whole-process RSS, DB size and native-export SHA. No sync diagnostics or prior batches enter these medians.
