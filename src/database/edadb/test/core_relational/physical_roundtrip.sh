#!/usr/bin/env bash
set -euo pipefail
: "${SOURCE:?directory with tech.lef, cells.lef and floorplan.def}"
: "${SQLITE_BIN:?SQLite iEDA executable}" "${DUCKDB_BIN:?DuckDB iEDA executable}"
driver=$(realpath "$(dirname "$0")/physical_roundtrip.tcl")
export SOURCE=$(realpath "$SOURCE")
sqlite=$(realpath "$SQLITE_BIN")
duckdb=$(realpath "$DUCKDB_BIN")
backends=(sqlite duckdb)
case ${RELATIONAL_ORDER:-sqlite-first} in
    sqlite-first) ;;
    duckdb-first) backends=(duckdb sqlite) ;;
    *) echo "expected RELATIONAL_ORDER=sqlite-first or duckdb-first" >&2; exit 2 ;;
esac
if [[ -n ${NESTED_BIN:-} ]]; then
    nested=$(realpath "$NESTED_BIN")
    backends+=(nested)
fi
mkdir "${1:?new output directory}"
cd "$1"
export IEDA_EDADB_READ_MODE=ordered EDADB_STAGE_TIMING=1 EDADB_BENCH_DUCKDB_THREADS=1
if [[ ${M9_DESIGN:-sb12} == test10 ]]; then
    export INPUT="$SOURCE/15.t10.def" EDADB_BENCH_COMBINED_LEF=1
    sha256sum "$sqlite" "$duckdb" "$SOURCE/tech.lef" "$INPUT" > inputs.sha256
else
    export INPUT="$SOURCE/floorplan.def"
    sha256sum "$sqlite" "$duckdb" "$SOURCE"/{tech.lef,cells.lef,floorplan.def} > inputs.sha256
fi
run() {
    local label=$1 binary=$2
    if [[ ${M9_DESIGN:-sb12} == test10 ]]; then printf '%s original: %s\n' "$(date -Is)" "$label"; fi
    MODE=$3 /usr/bin/time -v -o "$label.time" "$binary" -v -script "$driver" >"$label.log" 2>&1
    grep -qx ROUND_COMPLETE "$label.log"
}
export OUTPUT="$PWD/native.def"
run native "$sqlite" native
counts() {
    LC_ALL=C awk '
        /^(COMPONENTS|PINS|NETS|SPECIALNETS|VIAS) [0-9]+/ {section=$1; count[section]=0; next}
        section && $1=="END" && $2==section {section=""; next}
        section && $1=="-" {count[section]++}
        END {for (name in count) print name, count[name]}
    ' "$1" | LC_ALL=C sort
}
counts "$INPUT" > input.counts
counts "$OUTPUT" > native.counts
diff -u input.counts native.counts
INPUT="$PWD/native.def" OUTPUT="$PWD/reopened.def" run reopen "$sqlite" native
cmp native.def reopened.def
for backend in "${backends[@]}"; do
    export DB="$PWD/$backend.db" OUTPUT="$PWD/$backend.def"
    if [[ $backend == nested ]]; then
        unset EDADB_DUCKDB_NESTED_ROOT
        export IEDA_EDADB_SNAPSHOT_TXN=single
        sha256sum "$nested" >> inputs.sha256
    fi
    run "$backend-write" "${!backend}" write
    run "$backend-read" "${!backend}" read
    cmp native.def "$OUTPUT"
done
