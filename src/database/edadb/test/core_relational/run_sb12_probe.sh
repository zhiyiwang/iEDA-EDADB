#!/usr/bin/env bash
set -euo pipefail
: "${SOURCE:?SB12 input directory}" "${SQLITE_BUILD:?SQLite Release build}" "${DUCKDB_BUILD:?DuckDB Release build}"
: "${DUCKDB_SDK:?DuckDB v1.5.6}" "${DUCKDB_BIN:?unprobed DuckDB iEDA}" "${NATIVE_DEF:?verified SB12 native.def}"
here=$(realpath "$(dirname "$0")")
SOURCE=$(realpath "$SOURCE")
export SOURCE
export INPUT="$SOURCE/floorplan.def" IEDA_EDADB_READ_MODE=ordered EDADB_STAGE_TIMING=1 EDADB_BENCH_DUCKDB_THREADS=1
out=$(realpath -m "${1:?new output directory}")
mkdir "$out"
python3 "$here/build_sb12_probe.py" "$SQLITE_BUILD" "$out/sqlite"
python3 "$here/build_sb12_probe.py" "$DUCKDB_BUILD" "$out/duckdb"
g++ -std=c++17 -O1 "$here/sb12_replay.cpp" -I"$DUCKDB_SDK" -L"$DUCKDB_SDK" -Wl,-rpath,"$DUCKDB_SDK" -lduckdb -o "$out/replay"
mkdir "$out/run" "$out/replay-out"
sha256sum "$out"/*/iEDA "$SOURCE"/{tech.lef,cells.lef,floorplan.def} > "$out/run/inputs.sha256"

run() {
    local name="$out/run/$1" mode=$2 binary=$3
    local trace=()
    if [[ $mode == write && ${TRACE_SYNC:-0} == 1 ]]; then
        trace=(strace -f -qq --seccomp-bpf -e trace=fsync,fdatasync -yy -ttt -T -o "$name.sync")
    fi
    MODE=$mode /usr/bin/time -v -o "$name.time" "${trace[@]}" "$binary" -v -script "$here/physical_roundtrip.tcl" > "$name.log" 2>&1
    grep -axq ROUND_COMPLETE "$name.log"
}

for engine in duckdb sqlite; do
    export DB="$out/run/$engine.db" OUTPUT="$out/run/$engine.def"
    run "$engine-write" write "$out/$engine/iEDA"
    run "$engine-read" read "$out/$engine/iEDA"
    cmp "$NATIVE_DEF" "$OUTPUT"
done
export DB="$out/run/duckdb.db" OUTPUT="$out/run/control.def"
run control read "$DUCKDB_BIN"
cmp "$NATIVE_DEF" "$OUTPUT"
(cd "$out/replay-out" && "$out/replay" ../run/duckdb.db ../run/duckdb-read.log > queries.tsv)
mkdir "$out/recheck"
for engine in duckdb sqlite; do
    export DB="$out/run/$engine.db" OUTPUT="$out/recheck/$engine.def"
    MODE=read /usr/bin/time -v -o "$out/recheck/$engine-read.time" "$out/$engine/iEDA" \
        -v -script "$here/physical_roundtrip.tcl" > "$out/recheck/$engine-read.log" 2>&1
    cmp "$NATIVE_DEF" "$OUTPUT"
done
python3 "$here/summarize_sb12_layers.py" diagnostic "$out/run" > "$out/layers.tsv"
python3 "$here/summarize_sb12_layers.py" recheck "$out/recheck" > "$out/recheck.tsv"
python3 "$here/summarize_sb12_layers.py" replay "$out/replay-out" > "$out/operators.tsv"
