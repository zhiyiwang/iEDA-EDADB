# ISPD19 test10：重跑完整读写与读取消融

本轮与 [SB12](superblue12-layers.md) 同口径：[原版 M1/M2](timing-methods.md#m1) 读写、[M9](timing-methods.md#m9) 的 D、R、N、无探针重链接和 DuckDB 三列向量读取。历史多机诊断（含 M5–M8）不参与本轮计时。

- 输入取自[竞赛原包和 Dr. CU 布线结果](datasets.md)，不是未布线的输入 DEF。已有经[指纹核对](results/ispd19-test10-layers/inputs.sha256)的目录可直接设为 `SOURCE`，不必重新解包。
- 两个 Release 从同一 iEDA 提交及固定的 core 编译。每轮单独运行原生 DEF、新进程重读、SQLite 和 DuckDB 写入与重读；轮换数据库先后顺序。读取消融复用本轮新库，不复用上轮库。
- 计时进程串行绑定 CPU 2，DuckDB 1 线程；不主动清缓存。按轮配对，保留全部五轮。输入的合并 LEF 由 [Tcl](physical_roundtrip.tcl) 在计时前一次加载。
- 需要 GCC 10、Python 3.10+、本地 DuckDB 1.5.6 SDK、完整 iEDA 构建依赖及足够磁盘。单轮开始前检查至少 48 GiB 空闲；编译目录另计。以下命令在仓库根执行。

```bash
set -euo pipefail
bench=src/database/edadb/test/core_relational
src="$HOME/cs/arch/eda/data/corpus-20261203/raw/10_references/20_benchmarks/lef-def/ispd-2019-initial-detailed-routing"
export SOURCE="$HOME/edadb-bench/test10-input"
mkdir "$SOURCE"
tar -xOzf "$src/ispd19_test10/ispd19_test10.tgz" ispd19_test10/ispd19_test10.input.lef > "$SOURCE/tech.lef"
tar -xOzf "$src/top-team-routed-outputs/test10/test10.tgz" test10/def/15.t10.def > "$SOURCE/15.t10.def"
work="$HOME/edadb-bench/test10-m9-$(date +%Y%m%d-%H%M%S)"
bash "$bench/build_sb12_clean.sh" "$work"
bash "$bench/run_sb12_clean.sh" "$work" test10
```

**结果与清理**：`$work/progress.log` 记录阶段，`experiment.log` 记录轮次，`run.exit` 为 0 才表示成功。每轮在独立临时目录运行，导出 DEF 先与原生写回比对，读取前后核对数据库指纹，随后删除该轮数据库。全部通过后生成 [报告](ispd19-test10-layers.md) 和 `results/ispd19-test10-layers/clean-paired/`，再清理本批临时编译树和可执行文件。保留输入、脚本、指纹、紧凑日志和原始计时表。

若检出版本或报告有改动，或已有同名结果目录，脚本会停止发布，不覆盖现有结果。此时查看 `$work/verified/` 和 `$work/ispd19-test10-layers.md`。复算不需要数据库：

```bash
batch="$work/verified"
(cd "$batch" && sha256sum -c inputs.sha256)
M9_DESIGN=test10 python3 -B "$bench/summarize_sb12_stops.py" "$batch" | diff -u "$batch/summary.tsv" -
```
