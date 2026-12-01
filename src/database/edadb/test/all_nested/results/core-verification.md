# Core verification — 2026-12-01

**Debug correctness gate: DuckDB 1.5.6 passed 80/80; SQLite passed 45/45.** The hot benchmark uses a separate **Release** build. Neither the Debug binaries nor their CTest timings are benchmark evidence. This gate covers standalone core, not the iEDA adapter or formal QA.

## Source and artifacts

- Source: `src/database/edadb/core` in the iEDA worktree, branch `perf/def-throughput`, HEAD `03b43ee471467e8318510500d980721cddb8596b` **plus uncommitted and untracked changes**. HEAD alone does not reproduce this run.
- Artifact root: `/tmp/ieda-core-default.2QyTUp`. The SHA-256 of `source-final.sha256` is `9356c00c7922c769d62aa4c605e31cb1be6293afb303d12037178e014718cf6e`. The manifest covers files under core's `include/`, `src/` and `test/`; their checksums matched at verification end.
- Both backends used Ninja, Debug (`-g1 -O0`), profiling OFF. SQLite SQL tracing was ON. The accepted DuckDB build is `duckdb-final/`, **not** the preliminary `duckdb/`.

## Commands

From the iEDA repository root; these are the recorded build and gate commands, with log redirection omitted:

```bash
cd src/database/edadb/core
B=/tmp/ieda-core-default.2QyTUp
D=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6

cmake -G Ninja -S . -B "$B/duckdb-final" -DEDADB_BACKEND=DUCKDB -DEDADB_DUCKDB_ROOT="$D" \
  -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS_DEBUG='-g1 -O0'
cmake --build "$B/duckdb-final" --parallel 20 -- -k 0
env -u EDADB_DUCKDB_NESTED_ROOT ctest --test-dir "$B/duckdb-final" --output-on-failure -j16

cmake -G Ninja -S . -B "$B/sqlite" -DEDADB_BACKEND=SQLITE -DEDADB_DEBUG_TRACE_SQL_STMT=ON \
  -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_FLAGS_DEBUG='-g1 -O0'
cmake --build "$B/sqlite" --parallel 8
env -u EDADB_DUCKDB_NESTED_ROOT ctest --test-dir "$B/sqlite" --output-on-failure -LE vector_limit -j8
env -u EDADB_DUCKDB_NESTED_ROOT ctest --test-dir "$B/sqlite" --output-on-failure -L vector_limit -j1
```

## Gate evidence

| Gate | Passed | Log under artifact root |
| --- | ---: | --- |
| DuckDB full suite | 80/80 | `duckdb.ctest.log` |
| SQLite excluding `vector_limit` | 33/33 | `sqlite.regular.ctest.log` |
| SQLite `vector_limit`, serial | 12/12 | `sqlite.boundary.ctest.log` |

DuckDB's 80 include 25 object shapes each run with the selector unset (new default) and explicitly empty (relational). The nested fixtures checked physical layout for direct and inline collections and reopened persisted layouts under the opposite selection. Tests that inspect physical child tables or relational cursors explicitly selected relational mode; the suite was not globally forced into that mode. No unsupported generic case was observed among the tested shapes.

## Milestone freeze: final source, including single-fetch

On cherry13, the final core source was configured into **new** Debug build directories with the options above. DuckDB passed **80/80**; SQLite passed **33/33** regular and **12/12** serial vector-limit tests. These are correctness results, not new performance samples. The integration gate below is separate.

For an independent integration check, use the two CMake Release builds of the complete iEDA target (one per backend), the matching DuckDB 1.5.6 SDK, and the Sky130 GCD DEF/LEF and Tcl assets. From the iEDA repository root, with `work` a fresh directory under `/tmp`:

```bash
p=src/database/edadb/test
sdk=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
for engine in duckdb sqlite; do
  build="$work/full-$engine"
  cmake -S . -B "$build" -DCMAKE_C_COMPILER=gcc-10 -DCMAKE_CXX_COMPILER=g++-10 \
    -DCMD_BUILD=ON -DCOMPATIBILITY_MODE=OFF -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_RUNTIME_OUTPUT_DIRECTORY="$build/bin" -DEDADB_BACKEND="${engine^^}" \
    -DEDADB_DUCKDB_ROOT="$sdk" -DEDADB_ENABLE_PROFILING=OFF -DEDADB_DEBUG_TRACE_SQL_STMT=OFF
  cmake --build "$build" --target iEDA --parallel 24
done
bash "$p/core_relational/fixtures.sh" "$work/fixtures"
g++-10 -std=c++17 -O2 -I"$sdk" -fPIC -shared "$p/nested_inline/check_fault.cpp" \
  -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -ldl -o "$work/flush-fault.so"
g++-10 -std=c++17 -O2 -I"$sdk" "$p/net_identity/duck_sql.cpp" \
  -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -o "$work/duck-sql"
for engine in duckdb sqlite; do
  build="$work/full-$engine"
  python3 -B "$p/ordered_paths/build_graph.py" "$build" "$build/bin/graph"
  extra=()
  if [[ $engine == duckdb ]]; then extra=(--duckdb-rollback "$work/flush-fault.so" "$work/duck-sql"); fi
  python3 -B "$p/all_nested/verify_snapshot.py" "$build/bin/iEDA" "$build/bin/graph" \
    "$work/fixtures" "$work/$engine-roundtrip" "${extra[@]}"
done
python3 -B "$p/run_adapter_fault.py" "$work/full-sqlite/bin/iEDA" "$work/sqlite-fault"
```

The release check writes new databases and reopens them in **separate processes**. Each of the 16 fixtures must match its native DEF digest and its native reference/backlink trace in both Lookup and Ordered modes. The failure checks are untimed; they do not simulate power loss.

**Final integration result: PASS.** Both clean Release iEDA builds passed 16/16 fixtures in both modes. DuckDB failed after successful Pin flushes with 1,458 prior Instances: single-transaction rollback retained no tables; split rollback retained 15 empty tables. Both retries matched native DEF. SQLite rolled back all previously inserted rows, retried in the same process and reopened byte-equivalent DEF. The [paired release receipt](snapshot-freeze.json) records core `3d0f7dc`, binary fingerprints, fixture results and checksums of the independently reproduced performance audit; the timing samples were not rerun.
