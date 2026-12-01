# 普通 Net 的 DuckDB 嵌套布局：整库 A/B

目的：同一个 Release iEDA、同一套 core Appender、相同 iDB 与事务，只改变普通 Net 是 8 张关系表还是 1 张含 LIST/STRUCT 的表。不是 Net 专项微基准，也不是 Parquet。

- A：不设 `EDADB_DUCKDB_NESTED_ROOT`，全部按关系表保存；B：仅新建库的写进程设置 `EDADB_DUCKDB_NESTED_ROOT=iNetSD`。读进程不设开关，按库中实际 schema 识别。两个 DuckDB 路线均为 Ordered、1 线程。SQLite Ordered 和原始 iEDA 文本使用已冻结、经指纹校验的各自程序。
- `check` 比对原生 DEF、数据库重开导出和真实 iDB 对象图。对 filler、routed、net_branches，以独立 DuckDB SQL 的 `UNNEST ... WITH ORDINALITY` 将 payload 投影为原来的 7 种子行，保留完整祖先身份和下标；对两种布局全部数据做双向 `EXCEPT ALL`。用合法 filler 在第二个普通 Net 批次已写入事务后注入异常，要求 Tcl 写命令失败、重开所有表均为空、重新写出相同内容。真实重复键另由 core 单测验证。不代表掉电测试。
- `timing` 在通过同一源码、输入和程序的检查后才启动。正式样本串行、固定 CPU、交替路线，先预热一轮；记录完整 Tcl 命令 ms 和进程峰值 RSS（包括未计时的 LEF 初始化）。读后导出及核对在计时外，首次写入包括建库、建表、数据和提交。不得把 OFF/ON 两批独立中位数或 Net 专项成绩冒充本实验配对收益。

在 cherry13，从仓库根目录运行。复用的 Release 链接输入经过 `core_relational/build.py` 的 SHA256 核对；输出目录必须未存在：

```bash
suite=src/database/edadb/test/core_nested
build=/tmp/my-nested-product
fixtures=/tmp/my-nested-fixtures
bash src/database/edadb/test/core_relational/fixtures.sh "$fixtures"
python3 src/database/edadb/test/core_relational/build.py --out "$build" --jobs 4 --lto-jobs 12
python3 "$suite/build_graph.py" "$build"
g++-10 -std=c++17 -O2 -fPIC -shared -I/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6 "$suite/fail_flush.cpp" -ldl -o "$build/fail_flush.so"
python3 "$suite/harness.py" check "$build/iEDA" /tmp/my-nested-check --fixtures "$fixtures" --jobs 8
python3 "$suite/harness.py" timing "$build/iEDA" /tmp/my-nested-timing --fixtures "$fixtures" --rounds 6 --passed-check /tmp/my-nested-check/manifest.json
python3 "$suite/stages.py" "$build/iEDA" /tmp/my-nested-stages
```

先看[整库结果第 6 节](../../docs/performance/sky130-filler-results.md)，再查[逐轮时间](results/samples.tsv)、[配对统计](results/summary.json)及[验收清单](results/check/manifest.json)。`stages.py` 另开进程测 filler 三对开启阶段计时的样本，不混入正式耗时。独立调用计数：`diagnose.py BINARY APPEND_PROBE SELECT_PROBE DUCK_SQL OUTPUT_DIR`，两份探针源码分别是 `../core_relational/append_calls.cpp` 和 `../ordered_paths/executions.cpp`。
