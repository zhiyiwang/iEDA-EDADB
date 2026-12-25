#!/usr/bin/env bash
set -euo pipefail
umask 077
work=$(realpath "${1:?work directory from build_sb12_clean.sh}")
repo=$(git rev-parse --show-toplevel)
bench=src/database/edadb/test/core_relational
source_dir="$work/src-sqlite/$bench"
sdk=${DUCKDB_SDK:-$HOME/cs/db/duckdb/sources/v1.5.6}
export M9_DESIGN=${2:-sb12}
case $M9_DESIGN in
    sb12)
        data=${SOURCE:-$HOME/cs/arch/eda/data/mgc_superblue12}
        inputs=("$data"/{tech.lef,cells.lef,floorplan.def})
        report=superblue12-layers.md ;;
    test10)
        data=$(realpath "${SOURCE:?directory containing tech.lef and 15.t10.def}")
        inputs=("$data"/{tech.lef,15.t10.def})
        report=ispd19-test10-layers.md
        [[ $(dirname "$work") == "$HOME/edadb-bench" && $(basename "$work") == test10-m9-* ]]
        [[ $data != "$work" && $data != "$work/"* ]] ;;
    *) exit 2 ;;
esac
for input in "${inputs[@]}"; do test -s "$input"; done
test -f "$work/revisions.txt"
mkdir "$work/driver"
cp "$repo/$bench"/{build_sb12_clean.sh,run_sb12_clean.sh,report_sb12_clean.py,build_sb12_probe.py,paired_dataset.py,paired_heartbeat.py} "$work/driver/"
cp "$repo/$bench"/{run_sb12_ablation.py,run_sb12_paired.py,run_sb12_replay.py,run_sb12_stops.py,summarize_sb12_stops.py,physical_roundtrip.sh,sb12_stops.h} "$work/driver/"
cp "$repo/$bench/$report" "$work/before.md"
exec > "$work/progress.log" 2>&1
stage=wait
mark() {
    stage=$1
    printf '%s %s\n' "$(date -Is)" "$stage" | tee "$work/state"
}
finish() {
    result=$?
    trap - EXIT
    if [[ $result != 0 ]]; then mark "FAILED: $stage (exit $result)"; fi
    echo "$result" > "$work/run.exit"
    exit "$result"
}
trap finish EXIT
cd "$work"
unset LD_PRELOAD NESTED_BIN SB12_STOP SB12_DB_PROBE
export CCACHE_DISABLE=1
export LC_ALL=C
mark build-replays
taskset -c 2 true
mkdir builds replay
for variant in base perf; do
    flags=()
    if [[ $variant == perf ]]; then flags+=(-DSB12_DB_PERF); fi
    g++-10 -std=c++17 -O3 -Wall -Wextra "${flags[@]}" -isystem "$sdk" "$source_dir/sb12_db_read.cpp" \
        -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -lsqlite3 -pthread -o "replay/$variant"
done
mark waiting-for-release-builds
while [[ ! -s "$work/build.exit" ]]; do sleep 10; done
test "$(cat "$work/build.exit")" = 0
mark verify-builds
sha256sum -c sqlite.binary.sha256 duckdb.binary.sha256
for engine in sqlite duckdb; do
    git -C "$work/src-$engine" rev-parse HEAD | grep -Fx "$(awk '$1=="iEDA"{print $2}' revisions.txt)"
    git -C "$work/src-$engine/src/database/edadb/core" rev-parse HEAD | grep -Fx "$(awk '$1=="EDADB"{print $2}' revisions.txt)"
    grep -Fx 'CMAKE_BUILD_TYPE:STRING=Release' "build-$engine/CMakeCache.txt"
    grep -Fx "EDADB_BACKEND:STRING=${engine^^}" "build-$engine/CMakeCache.txt"
    grep -Fx 'EDADB_ENABLE_PROFILING:BOOL=OFF' "build-$engine/CMakeCache.txt"
    grep -Fx 'EDADB_DEBUG_TRACE_SQL_STMT:BOOL=OFF' "build-$engine/CMakeCache.txt"
    test -s "build-$engine/compile_commands.json"
    cp driver/* "src-$engine/$bench/"
done
mark build-13-variants
build_one() {
    local engine=$1 variant=$2 flag=--ablation
    if [[ $variant == baseline ]]; then flag=--method; fi
    echo "$(date -Is) start $engine-$variant"
    python3 -B "$work/src-$engine/$bench/build_sb12_probe.py" --stop-mode perf "$flag" "$variant" \
        "$work/build-$engine" "$work/builds/$engine-$variant" >"builds/$engine-$variant.log" 2>&1 || return 1
    echo "$(date -Is) linked $engine-$variant"
}
export work bench
export -f build_one
{
    for variant in stages inst0 net0 pin0 pin1 baseline; do
        printf '%s\n' "sqlite $variant" "duckdb $variant"
    done
    echo 'duckdb stages-vector'
} | xargs -P "${PROBE_JOBS:-2}" -n2 bash -c 'build_one "$1" "$2"' _
test "$(find builds -name iEDA -type f -executable | wc -l)" -eq 13
mark record-config
{
    date -Is
    hostname
    cat revisions.txt
    g++-10 --version
    python3 --version
    lscpu | grep -E 'Model name|^CPU\(s\)'
    taskset -c 2 sh -c 'taskset -pc $$'
    findmnt -T "$work" -o TARGET,SOURCE,FSTYPE
    echo "Release; CPU 2; Ordered; EDADB_STAGE_TIMING=1; EDADB_BENCH_DUCKDB_THREADS=1; R/N perf; D perf + independent checks"
    echo "Work $work"
    echo "Source $data"
    cat sqlite.ldd duckdb.ldd
    sha256sum "${inputs[@]}" "$sdk"/{duckdb.hpp,libduckdb.so} \
        original/*/iEDA builds/*/iEDA replay/{base,perf} driver/*
} > experiment.txt
mark paired-five-rounds
taskset -c 2 python3 -uB "$source_dir/run_sb12_paired.py" --cpu 2 "$data" "$work/original" \
    "$work/builds" "$work/replay" "$work/out" > "$work/experiment.log" 2>&1
mark validate-five-rounds
python3 -B "$source_dir/summarize_sb12_stops.py" out/run out > out/summary.tsv
date -Is >> experiment.txt
mark publish-verified-report
python3 -B "$source_dir/report_sb12_clean.py" "$work" "$repo/$bench"
if [[ $M9_DESIGN == test10 ]]; then
    mark cleanup
    (cd verified && sha256sum -c inputs.sha256)
    mkdir build-logs
    cp builds/*.log build-logs/
    for engine in sqlite duckdb; do
        test "$(git -C "src-$engine" rev-parse --show-toplevel)" = "$work/src-$engine"
        test "$(git -C "src-$engine" rev-parse HEAD)" = "$(awk '$1=="iEDA"{print $2}' revisions.txt)"
        grep -Fx "CMAKE_HOME_DIRECTORY:INTERNAL=$work/src-$engine" "build-$engine/CMakeCache.txt"
    done
    if find out -type f \( -name '*.db' -o -name '*.def' -o -name '*.wal' \) -print -quit | grep -q .; then
        echo 'Unexpected design output left under out/' >&2
        exit 1
    fi
    du -sh build-{sqlite,duckdb} src-{sqlite,duckdb} original builds replay
    rm -rf -- build-{sqlite,duckdb} src-{sqlite,duckdb} original builds replay
    du -sh "$work"
fi
mark COMPLETE
