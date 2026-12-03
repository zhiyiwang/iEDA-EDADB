#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 7 ]]; then
  echo "usage: bash $0 BEFORE_BIN AFTER_BIN INPUT_DEF DB NATIVE_DEF CPU NEW_OUT_DIR" >&2
  exit 2
fi
before=$(realpath -e "$1")
after=$(realpath -e "$2")
input=$(realpath -e "$3")
database=$(realpath -e "$4")
native=$(realpath -e "$5")
cpu=$6
output=$(realpath -m "$7")
mkdir "$output"
source "$(dirname "${BASH_SOURCE[0]}")/../run_idb_roundtrip_regression.sh"
cd "$output"
export IEDA_EDADB_READ_MODE=ordered EDADB_BENCH_DUCKDB_THREADS=1 EDADB_STAGE_TIMING=0
export PERF_MODE=read INPUT_DEF="$input" EDADB_DB_PATH="$database"
unset LD_PRELOAD
driver="$REPO_ROOT/scripts/edadb/performance/benchmark.tcl"
sha256sum "$before" "$after" "$input" "$database" "$native" "$driver" > inputs.sha256
gold=$(sha256sum < "$native" | cut -d' ' -f1)
printf 'round\treader\tfull_read_us\tdef_sha256\n' > samples.tsv
for round in 0 1 2 3; do
  routes=(before after)
  if (( round % 2 )); then routes=(after before); fi
  for route in "${routes[@]}"; do
    stem="$round-$route"
    binary=$before
    if [[ $route == after ]]; then binary=$after; fi
    export OUTPUT_DEF="$output/$stem.def"
    sha256sum "$database" >/dev/null
    taskset -c "$cpu" "$binary" -script "$driver" > "$stem.log" 2>&1
    grep -Fxq $'EDADB_BENCH_CONFIG\tduckdb\tthreads\t1' "$stem.log"
    cmp "$native" "$OUTPUT_DEF"
    time_us=$(awk -F '\t' '$1=="EDADB_PERF" && $2=="edadb_read" && $3~/^[0-9]+$/ {count++; us=$3}
      END {if (count!=1) exit 1; print us}' "$stem.log")
    printf '%s\t%s\t%s\t%s\n' "$round" "$route" "$time_us" "$gold" >> samples.tsv
  done
done
