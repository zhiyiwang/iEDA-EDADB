#!/usr/bin/env bash
set -euo pipefail
: "${SOURCE:?SB12 input directory}" "${SQLITE_BUILD:?SQLite Release build}" "${DUCKDB_BUILD:?DuckDB Release build}"
: "${DUCKDB_SDK:?DuckDB v1.5.6}" "${NATIVE_DEF:?verified SB12 native.def}"
here=$(realpath "$(dirname "$0")")
dbdir=$(realpath "${1:?directory containing sqlite.db and duckdb.db}")
work=$(realpath -m "${2:?new output directory}")
cpu=${CPU:-2}
SOURCE=$(realpath "$SOURCE")
native=$(realpath "$NATIVE_DEF")
export SOURCE MODE=read IEDA_EDADB_READ_MODE=ordered EDADB_STAGE_TIMING=1 EDADB_BENCH_DUCKDB_THREADS=1
export INPUT="$SOURCE/floorplan.def"
mkdir "$work"
python3 "$here/build_sb12_probe.py" --split-read "$SQLITE_BUILD" "$work/sqlite"
python3 "$here/build_sb12_probe.py" --split-read "$DUCKDB_BUILD" "$work/duckdb"
g++ -std=c++17 -O3 "$here/sb12_db_read.cpp" -I"$DUCKDB_SDK" -L"$DUCKDB_SDK" \
    -Wl,-rpath,"$DUCKDB_SDK" -lduckdb -lsqlite3 -o "$work/db-read"
mkdir "$work/out"
cd "$work/out"
sha256sum "$work"/*/iEDA "$dbdir"/{duckdb,sqlite}.db "$SOURCE"/{tech.lef,cells.lef,floorplan.def} "$native" > inputs.sha256
for round in 1 2 3; do
    engines=(sqlite duckdb)
    if (( round % 2 == 0 )); then engines=(duckdb sqlite); fi
    for backend in "${engines[@]}"; do
        label="$round-$backend"
        echo "$label starting $(date '+%T')"
        export DB="$dbdir/$backend.db" OUTPUT="$PWD/$label.def"
        /usr/bin/time -v -o "$label.time" taskset -c "$cpu" "$work/$backend/iEDA" -v -script "$here/physical_roundtrip.tcl" > "$label.log" 2>&1
        grep -axq ROUND_COMPLETE "$label.log"
        cmp "$native" "$OUTPUT"
        LC_ALL=C grep -aE '^SB_SQL' "$label.log" | cut -f2- > "$label.sql"
        cmp "1-$backend.sql" "$label.sql"
        LC_ALL=C grep -aE '^ELAPSED_US' "$label.log"
    done
done


printf 'round\tengine\tmode\tinit_s\tread_s\tcpu_s\tread_bytes\tfile_bytes\trows\tcells\tnulls\tstring_bytes\tdigest\n' > raw.tsv
for round in 1 2 3; do
    engines=(sqlite duckdb)
    if (( round % 2 == 0 )); then engines=(duckdb sqlite); fi
    case $round in
        1) modes=(file cursor scalar vector);;
        2) modes=(vector scalar cursor file);;
        3) modes=(scalar vector file cursor);;
    esac
    for engine in "${engines[@]}"; do
        for mode in "${modes[@]}"; do
            if [[ $mode == vector && $engine == sqlite ]]; then continue; fi
            printf '%s\t' "$round" >>raw.tsv
            taskset -c "$cpu" "$work/db-read" "$engine" "$mode" "$dbdir/$engine.db" "1-$engine.sql" >>raw.tsv
            tail -1 raw.tsv
        done
    done
done
sha256sum -c inputs.sha256
python3 "$here/summarize_sb12_layers.py" split-read "$PWD" > idb-read.tsv
awk -F '\t' '
    $3 == "scalar" || $3 == "vector" {
        if ($9 != 7485660 || $10 != 56551710 || $11 != 10548966 || $12 != 116418636 ||
            "hash:" $13 != "hash:4619646822927761380") exit 1
        count++
    }
    END { if (count != 9) exit 1 }
' raw.tsv
