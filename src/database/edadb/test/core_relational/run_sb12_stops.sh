#!/usr/bin/env bash
set -euo pipefail
: "${SOURCE:?SB12 LEF/DEF directory}"
: "${SQLITE_BUILD:?SQLite Release build}" "${DUCKDB_BUILD:?DuckDB Release build}"
bench=$(realpath "$(dirname "$0")")
db=$(realpath "${1:?directory containing sqlite.db and duckdb.db}")
work=$(realpath -m "${2:?new output directory}")
cpu=${CPU:-2}
stop_mode=${SB12_STOP_MODE:-perf}
if [[ $stop_mode != perf && $stop_mode != verify ]]; then
    echo "SB12_STOP_MODE must be perf or verify" >&2
    exit 2
fi
echo "M9 R/N mode: $stop_mode"

build_stops() {
    local engine=$1 variant=$2 build=$SQLITE_BUILD flag=--ablation
    if [[ $engine == duckdb ]]; then build=$DUCKDB_BUILD; fi
    if [[ $variant == baseline ]]; then flag=--method; fi
    echo "$(date +%T) build $engine-$variant"
    python3 -B "$bench/build_sb12_probe.py" --stop-mode "$stop_mode" "$flag" "$variant" "$build" \
        "$work/builds/$engine-$variant" >"$work/builds/$engine-$variant.log" 2>&1
}

rn_args=()
replay=("$work/db-run")
if [[ ${3:-all} == rn ]]; then
    rounds=${4:-1}
    [[ $rounds == 1 || $rounds == 5 ]] || { echo "Expected 1 or 5 R/N rounds" >&2; exit 2; }
    rn_args=(--rn-rounds "$rounds")
    replay=()
    mkdir "$work"
    mkdir "$work/builds"
elif [[ ${3:-all} == all ]]; then
    : "${DUCKDB_SDK:?DuckDB 1.5.6 C++ SDK}"
    mkdir "$work"
    mkdir "$work"/{replay,builds,sql}
    cp "$bench/results/sb12-layers/m9/1-sqlite.sql" "$work/sql/"
    cut -f3- "$bench/results/sb12-layers/queries.tsv" > "$work/sql/1-duckdb.sql"
    g++ -std=c++17 -O3 -Wall -Wextra -isystem "$DUCKDB_SDK" "$bench/sb12_db_read.cpp" \
        -L"$DUCKDB_SDK" -Wl,-rpath,"$DUCKDB_SDK" -lduckdb -lsqlite3 -pthread -o "$work/replay/base"
    python3 -B "$bench/run_sb12_replay.py" --no-probes --cpu "$cpu" "$SOURCE" "$db" \
        "$work/replay" "$work/sql" "$work/db-run"
elif [[ $3 != builds ]]; then
    echo "Expected all, builds, or rn [1|5]" >&2
    exit 2
fi

export -f build_stops
export work bench stop_mode
{
    for variant in stages net0 inst0 pin0 pin1 baseline; do
        printf '%s\n' "sqlite $variant" "duckdb $variant"
    done
    if [[ ${3:-all} != rn ]]; then echo "duckdb stages-vector"; fi
} | xargs -n2 -P "${JOBS:-2}" bash -c 'build_stops "$1" "$2"' _
echo "$(date +%T) linked"
python3 -B "$bench/run_sb12_stops.py" "${rn_args[@]}" --stop-mode "$stop_mode" --cpu "$cpu" "$SOURCE" "$db" "$work/builds" "$work/run"
python3 -B "$bench/summarize_sb12_stops.py" "${rn_args[@]}" "$work/run" "${replay[@]}" > "$work/summary.tsv"
echo "$(date +%T) completed"
