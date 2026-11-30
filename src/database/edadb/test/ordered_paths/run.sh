#!/usr/bin/env bash
set -eu -o pipefail
here=$(cd "$(dirname "$0")" && pwd)
source "$here/../run_idb_roundtrip_regression.sh"
work=$(realpath -m "${1:?new output directory required}")
mkdir "$work"
mkdir "$work"/{sqlite,duckdb}
sdk=${DUCKDB_ROOT:?DuckDB SDK required}
duck_build=${DUCK_BUILD:?DuckDB iEDA build required}
duck_bin=${DUCK_BIN:?DuckDB iEDA binary required}
sqlite_build=${SQLITE_BUILD:-$REPO_ROOT/build-release}
sqlite_bin=${SQLITE_BIN:-$REPO_ROOT/bin-release/iEDA}
generate_via_branch_fixture "$ROUTED_DEF" "$work/via.def"
generate_net_branch_fixture "$work/via.def" "$work/net.def"
generate_aux_optional_fixture "$work/net.def" "$work/aux.def"
generate_pin_branches_fixture "$work/aux.def" "$work/pin.def"
generate_special_net_branch_fixture "$work/pin.def" "$work/special.def"
generate_grid_branch_fixture "$work/special.def" "$work/grid.def"
awk '
    /^ - req_msg\[0\] / {sub(/\+ NET req_msg\[0\]/,"+ NET clk")}
    /^- req_msg\\\[0\\\] / {sub(/ \( PIN req_msg\[0\] \)/,"")}
    /^- clk \( PIN clk \)/ {sub(/\( PIN clk \)/,"( PIN clk ) ( PIN req_msg[0] )"); extra_wire=1}
    extra_wire && /^ ;$/ {print "  + FIXED met1 ( 1000 1000 ) ( 1200 * )"; extra_wire=0}
    {print}
' "$work/grid.def" > "$work/all.def"
export INPUT_DEF="$work/all.def" EDADB_BENCH_DUCKDB_THREADS=1
unset LD_PRELOAD IEDA_EDADB_READ_MODE PATHS_SEED_DB
mapfile -t lefs < <(printf 'source $::env(TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl\nputs $TECH_LEF_PATH\nforeach f $LEF_PATH {puts $f}\n' | tclsh)
prepare() (
    cd "$work/$1"
    export EDADB_DB_PATH="$PWD/design.db" OUTPUT_DEF="$PWD/native.def"
    python3 "$here/build_graph.py" "$3" "$PWD/graph" > build.log 2>&1
    if [[ -n ${PATHS_MULTI_RECT:-} ]]; then
        PATHS_SEED_DB="$EDADB_DB_PATH" ./graph native "$INPUT_DEF" "$OUTPUT_DEF" "${lefs[@]}" >seed.log 2>&1
    else
        for phase in write native; do
            PERF_MODE=$phase "$2" -script "$REPO_ROOT/scripts/edadb/performance/benchmark.tcl" >"$phase.log" 2>&1
        done
    fi
)
prepare sqlite "$sqlite_bin" "$sqlite_build" & sqlite_pid=$!
prepare duckdb "$duck_bin" "$duck_build" & duck_pid=$!
g++ -std=c++17 "$here/../net_identity/duck_sql.cpp" -I"$sdk" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -o "$work/duck-sql"
g++ -shared -fPIC "$here/executions.cpp" -ldl -lsqlite3 -o "$work/sqlite/trace.so"
g++ -shared -fPIC -std=c++17 -DTRACE_DUCK -I"$sdk" "$here/executions.cpp" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -ldl -o "$work/duckdb/trace.so"
wait "$sqlite_pid"
wait "$duck_pid"
python3 "$here/reverse.py" "$work" "$work/duck-sql"
verify() (
    cd "$work/$1"
    for mode in native ordered lookup; do
        db="$PWD/reverse.db"
        if [[ $mode == native ]]; then db=native; fi
        LD_PRELOAD="$PWD/trace.so" IEDA_EDADB_READ_MODE=$mode ./graph "$db" "$INPUT_DEF" "$mode-graph.def" "${lefs[@]}" > "$mode-graph.log" 2>&1
        cmp native.def "$mode-graph.def"
    done
)
verify sqlite & sqlite_pid=$!
verify duckdb & duck_pid=$!
wait "$sqlite_pid"
wait "$duck_pid"
python3 "$here/audit.py" "$work"
