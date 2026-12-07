# mgc_superblue12：原生 DEF、EDADB 关系库与 DuckDB 嵌套快照

输入为 ISPD 2015 的原始 tech.lef、cells.lef、floorplan.def（非放大数据，无需 design.v）。在 cherry13 上运行；原文件未修改。DEF SHA-256 为 `5a4d27c0e144d69fb8f8cac26120f117bf718542cdcc4d449a27c912fc81b18b`。

## 正确性

- 初始 writer 将未放置实例输出为缺少方向的 `+ UNPLACED ( -1 -1 )`；固定过孔只计入 VIAS 段头，矩形未输出。本轮只修正这两处 DEF 序列化，不改 EDADB schema 或计时边界。
- 原 DEF 的 VIAS 段声明 303，实际只有 297 个定义；按实际对象比较。实例 1,287,037、普通网 1,293,413、顶层引脚 5,908、特殊网 2。导出 DEF 由独立进程重新加载原 LEF 后读取，并再导出；EDADB 独立进程读取数据库后的 DEF 与原生导出逐字节比较。该标准不等同于工艺签核。
- 原生读取会输出大量 pin grid coordinate 诊断（原始输入有未放置实例）；保留诊断与日志开销。不要将本次带日志的 DEF 导入时间解释成仅解析文本的时间。

## 复现

以 `perf/duckdb-relational-appender` 的 iEDA `d398f2cb9`、core `95e5083` 加本次 writer 修复为源码基线。实测使用该 Appender 版本已构建的 adapter/core 库、分别重编 def_write.cpp 后重新链接的 Release 二进制，并非全量干净构建。主程序内嵌的旧版本字符串不能代替二进制哈希。

```bash
export SOURCE="$HOME/cs/arch/eda/data/mgc_superblue12"
export SQLITE_BIN=/tmp/sb12-perf-20261203/sqlite/iEDA
export DUCKDB_BIN=/tmp/sb12-perf-20261203/duckdb/iEDA
export NESTED_BIN=/tmp/sb12-nested-verify/iEDA
bash src/database/edadb/test/core_relational/physical_roundtrip.sh /tmp/superblue12-new-run
```

输出目录必须不存在。每条命令使用新进程；LEF 预加载不计入读写命令。读取 EDADB 用 Ordered；DuckDB 用关系表 Appender、1 线程。写库前加载 DEF、读库后导出 DEF 都不计入数据库命令。保留完整命令时间、内部阶段、退出状态与峰值 RSS（整进程）。一次实测用于验证可测性，不作为稳定加速比。

## 单次完整设计实测

**输入与结果文件（cherry13，实际字节数，不含日志或旁文件）。** 输入目录为 `~/cs/arch/eda/data/mgc_superblue12/`：`tech.lef` 75,122 字节、`cells.lef` 3,788,192 字节、`floorplan.def` 155,136,761 字节，共 **159,000,075 字节**。[输入来源与复现步骤](../../docs/performance/new-lef-def-dataset.md)。

| 实现 | 保存结果路径 | 保存结果字节 | 恢复后核验的 DEF |
|---|---|---:|---|
| 原生 DEF | `/tmp/sb12-perf-20261203/first.def` | 149,483,068 | 原生导出参照 |
| SQLite PK/FK | `/tmp/sb12-perf-20261203/sqlite/full.db` | 450,846,720 | 同目录 `full.def` |
| DuckDB PK/FK + Appender | `/tmp/sb12-perf-20261203/duckdb/full.db` | 330,838,016 | 同目录 `full.def` |
| DuckDB 全嵌套 | `/tmp/sb12-nested-verify/nested.db` | 139,735,040 | 同目录 `nested.def` |

三份数据库重开导出的 DEF 均为 149,483,068 字节；本次复核其 SHA-256 与原生导出一致。下表是已有单次实测，本次仅核对产物，没有重新计时。临时文件不随 Git 标签分发。

| 路径 | 完整读取 s | 完整写入 s | 读 speedup | 写 speedup | 峰值 RSS KiB（读 / 写进程） |
|---|---:|---:|---:|---:|---:|
| 原生 DEF | 41.884 | 5.148 | 1.00 | 1.00 | 4,019,992（同一进程） |
| SQLite 关系库 | 52.270 | 42.519 | 0.801 | 0.121 | 4,042,880 / 4,029,524 |
| DuckDB 关系库 | 58.050 | 54.353 | 0.722 | 0.095 | 4,730,996 / 4,478,772 |
| DuckDB 全嵌套快照 | 45.147 | 28.854 | 0.928 | 0.178 | 4,455,540 / 4,435,484 |

Speedup = 原生 DEF 对应命令耗时 ÷ 本行耗时。嵌套行是后续同机单次补测，另外三行沿用关系库提交 `5a0cfc28e` 的实测，没有重新配对多轮计时。

| 后端 | 读 init s | adapter 恢复 s | 其余读命令 s | 写 init s | 建表 s | 写数据 s | design COMMIT s |
|---|---:|---:|---:|---:|---:|---:|---:|
| SQLite | 0.00046 | 33.808 | 18.462 | 0.00021 | 0.095 | 36.497 | 5.926 |
| DuckDB | 0.045 | 40.970 | 17.035 | 0.062 | 0.046 | 40.237 | 14.007 |
| DuckDB 全嵌套 | 0.036 | 28.263 | 16.849 | 0.061 | 0.011 | 23.404 | 5.338 |

写数据从 data 阶段扣除 design BEGIN、COMMIT；建表阶段包含自己的事务。“其余读命令”是 Tcl 完整时间减去 adapter 内部计时，含 buildNet、buildBus 和诊断，不是 SQL 时间。DuckDB 比 SQLite 多用的 11.83 s 写时间中，8.08 s 来自 design COMMIT 的差额；本实验未进一步区分提交内部 CPU/I/O。

原生首次导出、空库重新读入再导出、SQLite 与 DuckDB 重开导出均字节一致：SHA-256 `df87396ecbe7c5cf32eb04072aba29017c749b008d2e023c42d3cd22fd35f4d7`。空库重读原生 DEF 42.763 s、再导出 4.356 s。原始读取产生 4,757,813 条 pin grid coordinate 诊断。本轮日志、time 文件、两份数据库以及二进制保存在 cherry13 的 `/tmp/sb12-perf-20261203/`（临时目录）；SQLite 二进制 SHA-256 `e009267e1ae8e21c5bda70a8af2bbaa2a3f47e894411ff6f4355eba73db42a8d`，DuckDB 为 `5eca0ba0f7cdd5e7efabd06aeffe7410b3b8260f4ffffcfe09c155d988ba0628`。

**嵌套验证与结论。** 基于 `perf/def-throughput`（iEDA `99a2908ce`、core `53cf901`）的既有 Release 库重新链接同一 DEF 修复；构建清单内 106 个源文件与配对提交对比，100 个哈希一致，其余 6 个仅注释不同。新二进制 SHA-256 为 `0c476c3e711a2315ece5dc8c39b794656430b42b64d45c0a0b2cc5bdf06ccf94`。独占新库、单事务、DuckDB 1 线程、Ordered 读取；实查库中有 15 张根表，其中 11 张含 LIST 列。库文件 139,735,040 字节，新进程重开后导出的 DEF 与原生逐字节相同。原始日志、资源统计、重链接脚本位于 `/tmp/sb12-nested-verify/`。

相对 DuckDB 关系版，嵌套版完整读、写分别加速 1.29×、1.88×；写数据阶段少 16.83 s，设计提交少 8.67 s。相对 SQLite 关系版，分别加速 1.16×、1.47×。两种 DuckDB 实现的布局、写入路径和事务边界都不同，不把全部收益归因于嵌套类型。相对原生 DEF，嵌套读仍多 3.26 s，写仍需 5.60 倍时间。
