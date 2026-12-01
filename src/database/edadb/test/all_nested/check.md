# All-root DuckDB snapshot correctness gate

## 2026-12-01 release and evidence

**Released to timing: candidate run v3 PASS 26/26.** The product is `/tmp/all-nested-snapshot-v1/iEDA`, SHA-256 `f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0`. The product did not change between the three candidate gate runs; v1/v2/v3 below name the **test runs**. The [timing batch manifest](results/bench-timing-v1-b4/manifest.json) records the final gate path `/tmp/all-nested-candidate-check-v3/manifest.json` and SHA-256 `fa5ebcb2e4d76dcf1d5374c1dbb04af565ab6ed6cb697a9b8a8684b21d0b0739`. No correctness run is a formal timing sample.

| Run | Result | Archived evidence |
|---|---|---|
| Old nested-inline-duck-v2 preflight | 21/21 process/DEF/graph comparisons passed. Selecting all 15 names produced 31 physical tables, only Net and Pin nested; the other nine collection roots were not nested, not failed type conversions. | [Actual catalog per selector](check_evidence/preflight-v2/summary.json), [raw manifest](check_evidence/preflight-v2/manifest.json.gz) |
| Candidate gate v1 | **FAIL**: all 16 fixtures passed; the explicit single fault was never injected. The fixture flushed all 56 pins in one batch, so the second-flush target was unreachable. | [Summary](check_evidence/candidate-v1-first/summary.json), [raw manifest](check_evidence/candidate-v1-first/manifest.json.gz), [flush log](check_evidence/candidate-v1-first/rollback-single-fault.log.gz) |
| Candidate gate v2 | **FAIL 2/26**: repeated file read aborted after a second service installation (SIGABRT); memory reread after retry exited SIGSEGV. Neither is a verified ownership success. The three rollback tests passed. | [Summary](check_evidence/candidate-v1-retry/summary.json), [raw manifest](check_evidence/candidate-v1-retry/manifest.json.gz), [file log](check_evidence/candidate-v1-retry/protect-file-borrow.log.gz), [memory log](check_evidence/candidate-v1-retry/protect-memory-borrow.log.gz) |
| Old mixed-product reentry control | Same Tcl bytes as v2, explicit Net+Pin on the old product: file also rejected the second service and exited SIGABRT; memory also exited SIGSEGV. Both lacked the success marker. The memory failure's root cause was not established. This diagnostic is **not** part of the passing gate. | [Observation and hashes](check_evidence/reentry-control/observation.json), [file log](check_evidence/reentry-control/protect-file.log.gz), [memory log](check_evidence/reentry-control/protect-memory.log.gz) |
| Candidate gate v3 | **PASS 26/26**: 15 fixtures + filler, 3 interrupted writes, 4 ownership/path protections, 2 legacy readers, 1 empty-port/multi-rectangle graph. Each fixture compared all 34 legacy relations, native DEF and live graph. | [Summary](check_evidence/candidate-v1-final/summary.json), [raw manifest](check_evidence/candidate-v1-final/manifest.json.gz) |

Filler contained 2,604 instances, 677 nets and 1,784 live backlinks, but **no fixed Via shapes**. The separate via_branches fixture restored 5 vias, 3 fixed shapes and 4 rectangles with no SQL differences. Default/single fault reopen found 0 tables; split found 15 tables, all empty. Explicit single failed after two 64-row Pin flushes and retried all 1,025 pins on a fresh path. Rejected existing/symlink outputs preserved source bytes. For the *borrowed* file, schema and all 34 relations were unchanged, not file bytes; the open FD and a fresh-process DEF export were verified. Memory retention was checked by duplicate design key and original live DEF, **not** by a second EDADB read on the singleton.

## Reproduce

Run from the checkout root on the fixture host. No product build, test compilation, benchmark, or prepared database mutation is required. Each output directory must be new. The scripts and SQL reader use the same local DuckDB generation as the products.

```sh
cd src/database/edadb/test/all_nested
python3 -B check.py preflight --out /tmp/my-all-root-preflight --jobs 6
python3 -B check.py candidate --out /tmp/my-all-root-gate --jobs 6
```

**Gate semantics**

- The preflight invokes the old Net+Pin product using literal comma-separated root names: all 15, all 11 collection roots, and each root alone. The two list variants use filler, via_branches and aux_optional. Product success is not layout coverage: inspect the actual catalog. The four roots intentionally left scalar are iDesign, iRow, iGCellGrid and iInstSD.
- The candidate gate pins the product and companion graph hashes to their local build manifest. All 15 regression fixtures plus filler use the default layout and default transaction. No layout selector is supplied to reads. Separate ordered/lookup Tcl processes must export the exact native iDB canonical DEF, and the graph driver must exit zero, match ordered backlink/virtual-point traces and export the same DEF. It checks live pin/instance/layer/region/via references, not just names. A native-seeded graph adds non-null empty ports and an explicitly ordered two-rectangle case.
- A separate read-only DuckDB connection checks **exactly 15 roots, exactly 11 non-null STRUCT payloads with LISTs, no child tables**, unchanged root scalar column names/types, and both directions of EXCEPT ALL against all 34 legacy Net-only relations. The legacy Net payload is compared intact (including list order). The remaining persisted lists are expanded with ancestor keys, primitive positions and original scalar fields. Object vector indices are also checked against physical LIST ordinality. Reports contain counts, both difference counts and position mismatches per relation.
- Real writes are interrupted by the already-built, SHA-pinned `nested_inline/check_fault.cpp` interposer, *after* DuckDB has flushed rows, not before the command starts. Default and explicit single must leave no schema; split must leave precisely 15 empty root tables. Each must have written all instances, fail through Tcl, roll back, leave no WAL, then succeed with an identical flush prefix on a **fresh** path and export the native DEF in another process. Explicit single uses the existing multi-batch stress fixture.
- A legacy file and a symlink to it are **private copies/aliases**, never the reference database. Tcl must reject them before opening a write session, and fresh readers must recover their graph/DEF with the original file hash. For compatibility, a 41-table all-relational and a 31-table Net+Pin file are also copied and read without a selector.
- Each independent test/phase gets a fresh process except ownership tests, where the same connection **must** outlive the call under test. In memory the driver catches a mid-Pin fault, retries successfully, verifies the design key survived (a duplicate write fails), and compares the live source DEF against native. On disk a private legacy DB is opened by the caller, and an attempted duplicate write against the active connection must fail; the file descriptor must remain open, the live restored design must export the native DEF and a fresh process must reopen it. We compare every persisted row of the disk copy after failure. The schema-commit observation distinguishes split from single on these paths. This is not a concurrent-file-creation race or crash/power-loss test.
- The process exit status and completion marker must agree. Each catalog query uses a separate read-only attach. The entire gate holds the same three advisory locks as the formal timer; a busy lock refuses the run. No time from these tests is a benchmark result.

**Evidence.** `check_evidence.py MANIFEST LABEL` retains the exact compressed manifest, a compact summary and failing process logs under `check_evidence/LABEL/`; it refuses to replace an archive. For the preflight it reopens the actual produced files under the same locks rather than inferring layouts from the selector. Full product logs/DBs remain in the scratch paths recorded in the manifest. A failed or partial run is never a timing gate.

**Preflight finding.** The old product silently ignored selectors for nine collection roots; this was not a DuckDB type rejection or a demonstrated nested-reader failure. Only `iNetSD` and `iPinSD` had the on-disk marker. The other nine exercised the relational reader in both lookup and ordered modes:

| Candidate roots needing genuine nested coverage | Payload / read path |
|---|---|
| iDieSD, iBlockageSD, iFillSD | Coordinates or rectangles; direct root readers (Fill has two distinct lists). |
| iTrackGridSD, iGroupSD | Ordered strings; resolved back to layout layers or group membership. |
| iVia | Inline Shadow master owns `"_master_instance.fixed_layer_shape_list_sd"`; each shape in turn owns rectangles. The via_branches fixture, not filler alone, contains fixed geometry. |
| iRegion, iSlotSD | Boundary/slot rectangles; insertion-order reader for Region, shadow-family reader for Slot. |
| iSpecNetSD | String lists, pin references and nested wire/segment/point lists; insertion-order reader and live reference restoration. |
