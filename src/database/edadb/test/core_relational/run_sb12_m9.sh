#!/usr/bin/env bash
set -euo pipefail
: "${SOURCE:?SB12 LEF/DEF directory}" "${DUCKDB_SDK:?DuckDB 1.5.6 C++ SDK}"
: "${SQLITE_BUILD:?SQLite Release build}" "${DUCKDB_BUILD:?DuckDB Release build}"
bench=$(realpath "$(dirname "$0")")
db=$(realpath "${1:?directory containing sqlite.db and duckdb.db}")
work=$(realpath -m "${2:?new work directory}")
cpu=${CPU:-2}
mkdir "$work"
mkdir "$work"/{builds,replay,sql,results}
cp "$bench/results/sb12-layers/m9/1-sqlite.sql" "$work/sql"
cut -f3- "$bench/results/sb12-layers/queries.tsv" > "$work/sql/1-duckdb.sql"

for engine in sqlite duckdb; do
    build=$SQLITE_BUILD
    if [[ $engine == duckdb ]]; then build=$DUCKDB_BUILD; fi
    for method in baseline m6 m7; do
        python3 -B "$bench/build_sb12_probe.py" --method "$method" "$build" "$work/builds/$engine-$method"
    done
    for method in keys shadow sorted restore; do
        python3 -B "$bench/build_sb12_probe.py" --ablation "$method" "$build" "$work/builds/$engine-$method"
    done
done
for method in base m6 m7; do
    flags=()
    if [[ $method != base ]]; then flags+=(-DSB12_DB_PROBE); fi
    if [[ $method == m7 ]]; then flags+=(-DSB12_DIRECT); fi
    g++ -std=c++17 -O3 -Wall -Wextra -isystem "$DUCKDB_SDK" "$bench/sb12_db_read.cpp" "${flags[@]}" \
        -L"$DUCKDB_SDK" -Wl,-rpath,"$DUCKDB_SDK" -lduckdb -lsqlite3 -pthread -o "$work/replay/$method"
done

python3 -B "$bench/run_sb12_ablation.py" "$SOURCE" "$db" "$work/builds" "$work/probes" --cpu "$cpu"
python3 -B "$bench/run_sb12_replay.py" "$SOURCE" "$db" "$work/replay" "$work/sql" "$work/db-run" --cpu "$cpu"
python3 -B "$bench/run_sb12_ablation.py" "$SOURCE" "$db" "$work/builds" "$work/net" --cpu "$cpu" --net
cp "$work/probes"/{commands,probes}.tsv "$work/db-run"/{db,sql}.tsv "$work/net/net.tsv" "$work/results/"
python3 -B "$bench/summarize_sb12_ablation.py" "$work/results" > "$work/results/summary.tsv"
