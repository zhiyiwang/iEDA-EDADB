#!/usr/bin/env bash
set -eu -o pipefail
full=$(realpath "${1:?commands output required}")
sqlite_graph=$(realpath "${2:?ordered_paths/graph.cpp SQLite build required}")
duck_graph=$(realpath "${3:?ordered_paths/graph.cpp DuckDB build required}")
out=$(realpath -m "${4:?new output directory required}")
mkdir "$out"
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
export FOUNDRY_DIR="$root/scripts/foundry/sky130" SDC_FILE=/dev/null EDADB_BENCH_DUCKDB_THREADS=1
export IEDA_EDADB_READ_MODE=ordered EDADB_STAGE_TIMING=0
unset LD_PRELOAD PATHS_MULTI_RECT PATHS_SEED_DB
workspace="$root/scripts/design/sky130_gcd"
export DESIGN_TCL_SCRIPT_DIR="$workspace/script"
mapfile -t lefs < <(printf 'source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl\nputs $TECH_LEF_PATH\nforeach f $LEF_PATH {puts $f}\n' | tclsh)
cd "$out"
printf 'engine\texport_sha256\tgraph_sha256\tgraph_records\tchecker_sha256\n' > graph.tsv
for engine in native sqlite duckdb; do
    binary="$sqlite_graph"
    db="$full/5-$engine.db"
    if [[ $engine == native ]]; then db=native; elif [[ $engine == duckdb ]]; then binary="$duck_graph"; fi
    taskset -c 2 "$binary" "$db" "$workspace/result/iPL_filler_result.def" "$engine.def" "${lefs[@]}" > "$engine.log" 2>&1
    grep -qx 'GRAPH PASS' "$engine.log"
    grep -E '^(BACKLINK|VIRTUAL)[[:space:]]' "$engine.log" > "$engine.graph"
    cmp "$full/0-native-native-formal.def" "$engine.def"
    cmp native.graph "$engine.graph"
    printf '%s\t%s\t%s\t%s\t%s\n' "$engine" "$(sha256sum "$engine.def" | cut -d' ' -f1)" \
        "$(sha256sum "$engine.graph" | cut -d' ' -f1)" "$(wc -l < "$engine.graph")" \
        "$(sha256sum "$binary" | cut -d' ' -f1)" >> graph.tsv
done
