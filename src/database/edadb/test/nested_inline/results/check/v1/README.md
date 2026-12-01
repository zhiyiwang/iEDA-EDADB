# v1: FAIL, not released for timing

The original 16-case gate passed 13. Both rollback tests passed; the additional multi-rectangle/empty-Port graph test received SIGSEGV. `manifest.json.gz` is the byte-preserved original manifest (uncompressed SHA-256 `3dd1a8caf03b30e31f5b98f882a19ed4e20a67410f578197ff4bfe5adca8d34a`). Candidate: `5290a68ce8ab49e5a84e165d124e0711298c3de28948ef0d1c54bb8e1769a99e`.

- `design_fields`, `design_fallback`, `die_polygon`: the original Net+Pin write logs end at Tcl `PB_OK` without the final session marker. The original harness did **not** retain these three writer exit codes. On independent copies of those DB/WAL pairs, SQL rows and ordered DEF bytes matched, but all three readback products exited **−11** and all three restored graphs received SIGSEGV. Serial fresh writer successes did not replace the failing runs.
- Extra graph fixture: the same candidate graph executable exited normally for Net-only but received SIGSEGV for Net+Pin. `close-stack.txt` records the GDB signal and close-time DuckDB checkpoint stack. The old/new seeded DEF hashes match; SQL on a private copy of the failed DB/WAL also matches. This is not a successful process close.
- `ordered-exit.json` is a fresh, unprobed v1 ordered read of a private copy of the original `design_fields` DB/WAL, using the corrected harness without a startup override: one Tcl OK, one session marker, matching native DEF, **actual exit −11/SIGSEGV**. It is not a retroactive exit code for the original writer.
- Injected failures: 1,458 Instance rows already flushed in each design. After real Pin root flushes of `[56]` or `[64,64]`, respectively, the fault made the writer exit 1. Both independently reopened with 31 empty physical tables; normal retries passed.
- Original manifest's legacy `startup_threads:1` denotes a request, **not** a measured initial value. The separate startup probe observed 40 before the adapter's SET; the post-open session was 1. New gates record only `session_threads`.

DB/WAL counterexamples are outside the repo:

| Archive | SHA-256 |
| --- | --- |
| `/tmp/nested-inline-check-v1/multi-rect-failure.tar.gz` | `d97e47d07e977e0f837f026358351a7c7fc18a9f2d15dbd0933d3aef55fd80e4` |
| `/tmp/nested-inline-check-v1/three-writer-failures.tar.gz` | `6b7f99f1f5da272dbbe679c169a8ff10b91f222ab71a06f1e2d0b2280473ec5b` |

Debugger reproduction: `python3 -B src/database/edadb/test/nested_inline/check_repro.py /tmp/fresh-v1-trace --candidate /tmp/nested-inline-duck-v1/iEDA --graph-seed --stack`. Compare inferior exit/signal, not GDB's own exit status.
