#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
sql="$here/../results/sb12-layers/paired/sql/1-duckdb.sql"
sdk=$(realpath "${DUCKDB_SDK:?directory containing DuckDB 1.5.6 duckdb.hpp and libduckdb.so}")
db=$(realpath "${1:?SB12 relational DuckDB file}")
out=${2:?new output directory}
cpu=${CPU:-2}
mkdir "$out"
cd "$out"
sha256sum "$db" "$sql" "$sdk/libduckdb.so" "$here"/*.cpp > inputs.sha256
build() {
    "${CXX:-g++-10}" -std=c++17 -O3 -isystem "$sdk" "$here/$1.cpp" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -lsqlite3 -o "${@:2}"
}
for source in compare stream; do
    build "$source" "$source-verify"
    build "$source" "$source-perf" -DSB12_DB_PERF
done
build interleave interleave
taskset -c "$cpu" ./interleave "$db" "$sql" > interleave.txt

measure() {
    local source=$1 round=$2 variant=perf mode
    shift 2
    if [[ $round == verify ]]; then
        printf 'round\tmethod\tread_s\tpost_execute_s\tstream_count\trows\tcells\tdigest\n'
        variant=verify
    fi
    for mode in "$@"; do
        printf '%s\t' "$round"
        taskset -c "$cpu" "./$source-$variant" duckdb "$mode" "$db" "$sql"
    done
}
{
    measure compare verify vector flat scan_copy scan_allow stream
    modes=(vector scan_allow flat stream scan_copy)
    for round in 1 2 3 4 5; do
        measure compare "$round" "${modes[@]}"
        modes=("${modes[@]:1}" "${modes[0]}")
    done
} > fetch.tsv
{
    measure stream verify stream raw view rawview
    measure stream 1 stream raw rawview view
    measure stream 2 view rawview raw stream
    measure stream 3 raw view stream rawview
    measure stream 4 rawview stream view raw
    measure stream 5 stream view raw rawview
    measure stream 6 rawview raw view stream
} > stream.tsv
sha256sum -c --quiet inputs.sha256
python3 -B "$here/summarize.py" "$PWD"
