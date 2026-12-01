# 为什么 DuckDB 嵌套写有时慢于 SQLite PK/FK？

**要区分三个问题：写一批 Net 的数据、首次保存到可重开的文件、保存整个设计。** 同一份 Sky130 GCD filler，这三者的瓶颈不同。下表均为本轮独立实验的中位数，单位 ms；不拿微基准时间从整库时间中相减。

## 1. 普通 Net：在内存里快，不代表首次写文件快

复用真实快照的字段值，从已准备好的缓冲开始，写至数据库关闭。DuckDB 用一张带名字 PK 的 LIST/STRUCT 表，SQLite 用原 8 张关系表、PK/FK/子表索引及最多 64 行的 INSERT。**既测已验收的 SQLite 两次提交，又测公平的单事务对照**；两者同步配置均不变。

| 普通 Net 数及目标 | DuckDB 嵌套，一次提交 | SQLite 关系，两次提交 | SQLite 关系，一次提交 |
| --- | ---: | ---: | ---: |
| 0，新文件 | 192.01 | 88.33 | 94.17 |
| 1，新文件 | 222.48 | 175.58 | 94.07 |
| 677，新文件 | **265.44** | 368.91 | **237.14** |
| 0，内存 | 19.23 | — | 1.22 |
| 677，内存 | **38.27** | — | **85.22** |

- **数据阶段 DuckDB 胜出。** 677 个 Net 写文件时，嵌套编码和 Appender 关闭约 **16.84 ms**；SQLite 单事务关系写约 **137.52 ms**，需要分 8 表写 30,107 条记录。这个对照同时改变引擎和布局，不能把差值全部说成 FK 检查时间。
- **小文件输在固定成本。** 0 个 Net 时没有子记录或字符串需要编码，DuckDB 打开/配置约 **54.18 ms**、关闭约 **102.88 ms**；SQLite 单事务分别约 **0.32 / 0.07 ms**，它的持久化成本主要落在提交（**92.63 ms**）。677 个 Net 时 DuckDB 关闭仍约 **147.06 ms**。独立系统调用跟踪：空 DuckDB 文件在主库/WAL 上共 **5 次 fsync**，空 SQLite 文件在主库/journal/目录上共 **4 次 fdatasync**；两边都没有关闭持久性。不能把整个 close 等同于 fsync。[DuckDB CHECKPOINT 语义](https://duckdb.org/docs/1.5/sql/statements/checkpoint)
- **事务口径会改变赢家。** 对原 SQLite 两次提交，DuckDB 在 677 个 Net 的文件对照中赢了 4/4 轮；把 SQLite 的 schema 和数据合并提交，SQLite 反而赢了 4/4 轮。在内存且同为单事务时，DuckDB 赢了 4/4 轮。三种规模不足以推出普适的交叉点。把 DuckDB 的一线程设置从打开后提前到构造时，677 个 Net 仍是 **276.28 vs 265.44 ms**，没有稳定改善。

## 2. 整库：慢的不是已嵌套的普通 Net

下表在**同一轮真实 Tcl 写命令**内给 15 个 root 分段，使用上轮验收的二进制，未改生产代码。只有普通 Net 使用嵌套；Instance、SpecialNet 和 Pin 仍走关系 writer。差值是逐轮“DuckDB 混合版 − SQLite”再取中位数；正数指 DuckDB 更慢。

| 写阶段 | DuckDB 混合版 | SQLite 关系 | 配对差 ms |
| --- | ---: | ---: | ---: |
| 完整命令 | 4,555.95 | 434.40 | +4,128.62 |
| Instance | 2,757.63 | 13.68 | **+2,743.95** |
| SpecialNet | 1,113.43 | 6.30 | **+1,107.13** |
| Pin | 171.38 | 1.03 | +170.35 |
| 普通 Net | **30.39** | 179.77 | **−149.38** |
| 整个 design 的数据提交 | 292.54 | 121.64 | +168.78 |

Instance 和 SpecialNet 合起来，占每轮整库净差的 **91.45%–93.89%**。普通 Net 反而抵消了约 149 ms 的差距。整库的 Net 行不包含独立开库、建整库 schema、最终设计提交和关库，不能与上一表的 265.44 ms 当作同一指标。

## 3. 为什么这两个关系 writer 慢：逐行执行，而且每行都重新绑定

**不是每行重新写 SQL，也不是每行 COMMIT。** [Instance writer](../../../manager/builder/def_builder/def_write_edadb.cpp#L414) 在循环外创建一次插入操作器，但每行仍调用一次 [bindStep](../../core/include/edadb/backend/duckdb/DbTableOpInsert4Duckdb.h#L235) → [Execute(params, false)](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L229)。[参数绑定](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L83)把窄整数统一传成 BIGINT/UBIGINT，把空值传成不带目标列类型的 NULL。DuckDB 1.5.6 会检查传入参数类型；与绑定表达式的返回类型不同，是请求重新绑定的条件之一。[DuckDB 对应版本源码](https://github.com/duckdb/duckdb/blob/v1.5.6/src/main/prepared_statement_data.cpp#L37-L61)

用**相同真实字段、原表 DDL 和 PK/FK/索引、同一个数据事务**，只切换参数类型或 API。目标是内存库，排除落盘；下表仅计准备及写完数据（含 Appender.Close），不计取源数据、参数预构造、建表、最终 COMMIT。时间和内部 rebind 次数分开跑；每次提交后逐表比较原始值、NULL 及行数。

| DuckDB 写法 | Instance：2,604 行，ms / rebind 次数 | SpecialNet：7 表合计 1,346 行，ms / rebind 次数 |
| --- | ---: | ---: |
| 逐行 Execute，模拟当前宽整数＋无类型 NULL | 2,183.48 / 2,604 | 884.05 / 1,346 |
| 仅整数变宽，NULL 保留列类型 | 2,135.39 / 2,604 | 866.60 / 1,346 |
| 整数精确，仅 NULL 不带列类型 | 2,148.84 / 2,604 | 643.43 / 639 |
| 逐行 Execute，整数与 NULL 均精确匹配列类型 | **775.08 / 0** | **354.71 / 0** |
| Appender，原列类型、分表缓冲 | **9.37 / 0** | **13.25 / 0** |

- **类型代价得到验证。** 独立跟踪未修改的整库混合二进制：Instance 的 **2,604 次 INSERT Execute 全部 rebind**；SpecialNet 的 **1,346 次也全部 rebind**。测试只改参数类型，执行次数不变，rebind 即降至 0。这里的 rebind 指 DuckDB 内部重新绑定预编译语句，不是调用方给占位符传值。两种类型问题在同一行可同时出现，收益不能相加。
- **逐行执行是另一项独立代价。** 类型全匹配后仍有 2,604 / 1,346 次 Execute；Appender 对同样的关系表、同样的字段仍然明显更快，且没有执行逐行参数化 INSERT。SpecialNet 的父表先写、每表关闭 Appender 后再写子表，FK 未关闭。这里没有将 SpecialNet 改成嵌套，所以**无需改变布局就能减少这项成本**。这个单元加速比不能直接套到产品命令。[DuckDB 批量 INSERT 指南](https://duckdb.org/docs/1.5/data/insert)

**建议顺序**：先在 DuckDB 关系 binder 对齐整数宽度，并按映射列传 typed NULL；用真实写入验证 rebind 消失、NULL 没有变成 0、DEF 独立读回不变，再复测整库。若逐行执行仍主导，先给没有子表的 Instance 试 Appender；再考虑有父子约束的 SpecialNet。暂不改普通 Net 编码，不删 FK，也没有证据支持为此更换线程配置。

**复核**：cherry13，CPU 2，DuckDB 1.5.6 一线程，SQLite 3.37.2，文件留在同一文件系统。整库与存储单元均为 1 次预热＋4 轮交替，参数对照为 1＋5 轮。每个磁盘写单元关闭后重开校验；另将同一数据的 **30,107** 条逻辑记录与原产品 SQLite 写出逐字段核对。两条整库路线最后一轮另起进程导出 DEF，均与原生 SHA-256 相同。这是一个设计和一台机器的结果，不代表任意嵌套结构或硬件。

后续验证：[Instance 关系表 Appender 的整库实测](instance-appender-results.md)。批写直接绕开逐行参数绑定，不必先为这条路径单独修 binder。

[测试代码、构建与复现](../../test/nested_net/write_units/README.md) · [各阶段中位数及范围](../../test/nested_net/write_units/results/summary.tsv) · [真实命令与单元的执行/重绑定计数](../../test/nested_net/write_units/results/counters.tsv)
