#!/usr/bin/env bash
set -euo pipefail
umask 077
work=$(realpath -m "${1:?new work directory}")
repo=$(git rev-parse --show-toplevel)
sdk=${DUCKDB_SDK:-$HOME/cs/db/duckdb/sources/v1.5.6}
jobs=${JOBS_PER_BACKEND:-16}
revision=$(git -C "$repo" rev-parse HEAD)
core=$(git -C "$repo" rev-parse HEAD:src/database/edadb/core)
assigner=$(git -C "$repo" rev-parse HEAD:src/third_party/LSAssigner4iEDA)
test -r "$sdk/libduckdb.so"
test -r "$sdk/duckdb.hpp"
test "$(git -C "$repo/src/database/edadb/core" rev-parse HEAD)" = "$core"
mkdir "$work"
exec >"$work/build.log" 2>&1
trap 'status=$?; echo "$status" > "$work/build.exit"; date -Is; exit "$status"' EXIT
date -Is
printf 'iEDA %s\nEDADB %s\nLSAssigner %s\n' "$revision" "$core" "$assigner" | tee "$work/revisions.txt"
export CCACHE_DISABLE=1 CARGO_NET_OFFLINE=true CARGO_BUILD_JOBS=3
unset RUSTC_WRAPPER CARGO_TARGET_DIR CFLAGS CXXFLAGS LDFLAGS
mkdir "$work/original"
build_backend() (
    set -eu
    backend=$1
    source_dir="$work/src-$backend"
    build="$work/build-$backend"
    bin="$work/original/$backend"
    date -Is
    git clone --local --no-checkout --quiet "$repo" "$source_dir"
    git -C "$source_dir" -c advice.detachedHead=false checkout --quiet --detach "$revision"
    for path in src/database/edadb/core src/third_party/LSAssigner4iEDA; do
        git clone --local --no-checkout --quiet "$repo/$path" "$source_dir/$path"
        git -C "$source_dir/$path" -c advice.detachedHead=false checkout --quiet --detach "$(git -C "$source_dir" rev-parse "HEAD:$path")"
    done
    extra=()
    if [[ $backend == duckdb ]]; then extra+=("-DEDADB_DUCKDB_ROOT=$sdk"); fi
    cmake -S "$source_dir" -B "$build" -G 'Unix Makefiles' \
        -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=/usr/bin/gcc-10 -DCMAKE_CXX_COMPILER=/usr/bin/g++-10 \
        -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DCMD_BUILD=ON -DCOMPATIBILITY_MODE=OFF \
        -DCMAKE_RUNTIME_OUTPUT_DIRECTORY="$bin" -DEDADB_BACKEND="${backend^^}" \
        -DEDADB_ENABLE_PROFILING=OFF -DEDADB_DEBUG_TRACE_SQL_STMT=OFF "${extra[@]}"
    cmake --build "$build" --target iir --parallel "$jobs"
    test -s "$source_dir/src/operation/iIR/source/iir-rust/iir/target/release/libiir.a"
    echo "$(date -Is) libiir.a ready"
    cmake --build "$build" --target iEDA --parallel "$jobs"
    test -x "$bin/iEDA"
    ldd "$bin/iEDA" > "$work/$backend.ldd"
    if grep -q 'not found' "$work/$backend.ldd"; then exit 1; fi
    sha256sum "$bin/iEDA" > "$work/$backend.binary.sha256"
    date -Is
)
build_backend sqlite >"$work/sqlite.log" 2>&1 &
left=$!
build_backend duckdb >"$work/duckdb.log" 2>&1 &
right=$!
failed=0
wait "$left" || failed=1
wait "$right" || failed=1
exit "$failed"
