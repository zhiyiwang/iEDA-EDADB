#!/usr/bin/env bash
set -eu -o pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${1:?new tool directory required}")
mkdir "$out"
sdk=${DUCKDB_ROOT:?DuckDB SDK matching DuckDB build required}
build() {
    local engine=$1 build_dir=$2
    python3 "$here/../ordered_paths/build_graph.py" "$build_dir" "$out/probe-$engine" "$here/probe.cpp"
    python3 "$here/../ordered_paths/build_graph.py" "$build_dir" "$out/net-$engine" "$here/../ordered_paths/filler_net_read.cpp"
}
build sqlite "${SQLITE_BUILD:?SQLite Release build required}" & sqlite_pid=$!
build duckdb "${DUCK_BUILD:?DuckDB Release build required}" & duck_pid=$!
g++ -O2 -shared -fPIC "$here/../ordered_paths/executions.cpp" -ldl -lsqlite3 -o "$out/trace-sqlite.so"
g++ -O2 -std=c++17 -shared -fPIC -DTRACE_DUCK -I"$sdk" "$here/../ordered_paths/executions.cpp" \
    -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -ldl -o "$out/trace-duckdb.so"
g++ -O2 -std=c++17 "$here/../net_identity/duck_sql.cpp" -I"$sdk" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -o "$out/duck-sql"
wait "$sqlite_pid"
wait "$duck_pid"
