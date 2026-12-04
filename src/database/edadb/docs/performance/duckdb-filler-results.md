# Sky130 GCD filler：iEDA 存取性能

**看 Appender v2 的现场演示数据，请读[第 12 节](#appender-v2)。** 之前的 [Ordered Scan 精简结果](sky130-filler-results.md)和[历史总表（含 DuckDB 40 / 1 线程 Lookup）](#full-comparison)仍保留；两批分别使用自己的文本基线。


## 1. 实验配置

- **输入：** 同一份 Sky130 GCD `iPL_filler_result.def`（726,155 字节；2,604 个 Component、677 个 Net），使用 Sky130 HS LEF。
- **环境：** `cherry13`，固定逻辑 CPU 2，串行、热 OS 缓存；GCC 10、Release、`-O3`/LTO。SQLite 与 DuckDB 不是同批测试，Core 和内核版本不同。
- **第 1–6 节历史批次的源码：** 当时 iEDA HEAD 为 `1ec76562a`，锁定 Core `494ce79`，两批 DuckDB 实测检出的是 `8b8566a`，含当时的[建库修复](../../../manager/builder/builder.cpp#L382)；单线程批次额外使用[连接线程设置](../../idb/edadb_idb_init.cpp#L24)。当时的工作区差异见各批次 manifest，不是第 7 节使用的版本。

| 配置 | 优化 SQLite 参照 | DuckDB 复测 |
| --- | --- | --- |
| 引擎 / EDADB Core | SQLite 3.37.2 / `494ce79` | DuckDB 1.5.6 / `8b8566a` |
| 并行与约束 | 固定 CPU 2，FK 开启 | 固定 CPU 2，读写连接均核验 `threads=1`，保留 PK/FK |
| 持久化与缓存 | `DELETE/FULL`；`cache_size=-2000`、`page_size=4096`、`mmap_size=0` | 原生 WAL/检查点、默认内存上限；不与 SQLite 页缓存参数强行等同 |

**默认配置批次：** DuckDB 设置为 `threads=40`，但 iEDA 进程同样固定 CPU 2，**并非使用 40 个 CPU 的跑分**。默认配置诊断记录的 `memory_limit` 为 100.5 GiB。

## 2. 测试过程

预热 1 轮，正式 5 轮取中位数；正式计时关闭 SQL trace、core profiling 和阶段计时。用同一 [Tcl 入口](../../../../../scripts/edadb/performance/benchmark.tcl)计完整命令：

- **读取：** 从新进程打开数据库、恢复 iDB。LEF 加载、读后导出 DEF 和校验不计时。
- **写入：** 从已加载的 iDB 写入新数据库；计连接、建表、数据写入与提交。不计写前的 DEF 解析。

DuckDB 每轮严格核对恢复 DEF，6 轮和另一次阶段诊断均通过。建表和数据各用一个事务，仍逐行执行 INSERT。

## 3. 读取结果

| 实现 | 完整读取中位数（ms） | 相对原始 iEDA 耗时比 |
| --- | ---: | ---: |
| 原始 iEDA（DEF 文本） | 47.484 | 1.00× |
| iEDA＋EDADB SQLite，未优化 | 11,931.378 | 251.27× |
| iEDA＋EDADB SQLite，已优化 | 103.668 | 2.18× |
| iEDA＋EDADB DuckDB，默认 40 线程 | 23,431.180 | 493.45× |
| **iEDA＋EDADB DuckDB，单线程** | **20,656.599** | **435.02×** |

耗时比 = 各组读取中位数 ÷ 原始 iEDA 读取中位数（47.484 ms），越小越好。

**结论：** DuckDB 读耗时是未优化／已优化 SQLite 的 **1.73×／199.26×**。独立诊断中，Net 恢复约 **20.04 秒**。当前仍逐父查子表，Point、ViaRef 的代表性计划为 `SEQ_SCAN`；这解释了为何会反复扫描，但未量化扫描独占耗时。

## 4. 写入结果

| 实现 | 完整写入中位数（ms） | 相对原始 iEDA 耗时比 |
| --- | ---: | ---: |
| 原始 iEDA（DEF 文本） | 6.855 | 1.00× |
| iEDA＋EDADB SQLite，未优化 | 2,277.177 | 332.19× |
| iEDA＋EDADB SQLite，已优化 | 391.170 | 57.06× |
| iEDA＋EDADB DuckDB，默认 40 线程 | 29,233.615 | 4,264.57× |
| **iEDA＋EDADB DuckDB，单线程** | **24,859.674** | **3,626.50×** |

**结论：** DuckDB 写耗时是未优化／已优化 SQLite 的 **10.92×／63.55×**。独立诊断中，Net 写入约 **20.17 秒**，最后一次 `COMMIT` 约 **0.47 秒**。优先验证逐行 `Execute()`，目前未拆出 PK/FK、ART 维护与 Shadow 转换各自的耗时。

单线程批次比默认 40 线程批次读少 **11.84%**、写少 **14.96%**；两批并非同一二进制交替运行，不能把降幅全归给线程数。同批原生 DEF 控制：默认组读 **71.236 ms**、写 **8.601 ms**；单线程组读 **71.082 ms**、写 **8.596 ms**。它们不替代接入 EDADB 前的原始 iEDA。SQLite 为跨批参照，耗时差也不是引擎的独立净效应。

## 5. 慢在哪里

**读：逐父查询重复扫描。** 实际库有 27 条 PK、26 条 FK。Point 没有 PK，`_vec_idx` 只是位置；它用 Net 名、Wire 键、Segment 键引用 Segment 的复合 PK。查询形如 `WHERE net = ? AND wire = ? AND segment = ?`（简写），[代表性计划](../../../../../scripts/edadb/performance/duckdb-filler/results/20261117/query-plans.txt#L248)为 `PROJECTION → SEQ_SCAN`，扫描时按三列过滤。

[DuckDB 1.5 官方《ART Index Scans》](https://www.duckdb.org/docs/1.5/guides/performance/indexing#art-index-scans)明确指出，只有**无表达式的单列索引**有资格做 ART 索引扫描，并将 `CREATE INDEX idx_multi_column ON tbl (col1, col2)` 列为反例。复合主键同样会创建多列 ART，用于检查唯一性，但不能用**这个多列 ART**给下面的查询做点查，即使过滤条件包含主键的所有列：

```sql
CREATE TABLE segment (wire_id INTEGER, segment_id INTEGER,
                      PRIMARY KEY (wire_id, segment_id));
EXPLAIN SELECT * FROM segment WHERE wire_id = 1 AND segment_id = 2;
```

这不是说查询不能用任何索引：如果另有符合条件且足够有选择性的单列索引，优化器仍可考虑使用它，再过滤另一列。我们的 Point 查询没有用三列父键 ART，而是走了 `SEQ_SCAN`。补建 13 个 SQLite P1 同款索引后，6 个非空表的代表性访问方式都没变；单轮完整读取仅少 0.38%，不足以证明收益。

**写：时间主要在数据路径，不在建表或最终提交。** 单线程诊断中，连接与建表合计 **116.113 ms**。DuckDB [每行一次 `Execute()`](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L207)，随后重置；复用预编译和合并事务都不减少执行次数。PK/FK 检查与 ART 维护仍要做，但未独立量化。[DuckDB 官方导入指南](https://duckdb.org/docs/lts/guides/performance/import)建议批量导入；下一步应固定线程、约束和事务，对比逐行写入与批量写入。

## 6. 编译与运行

在保留上述集成改动的 iEDA 仓库根目录执行；需要 GCC 10 和配套的 DuckDB 1.5.6 头文件及共享库。

```bash
bench_dir=/tmp/edadb-filler-repro
cmake -S . -B "$bench_dir/build" \
  -DCMAKE_C_COMPILER=gcc-10 -DCMAKE_CXX_COMPILER=g++-10 \
  -DCMAKE_BUILD_TYPE=Release -DCMD_BUILD=ON -DCOMPATIBILITY_MODE=OFF \
  -DCMAKE_RUNTIME_OUTPUT_DIRECTORY="$bench_dir/bin" \
  -DEDADB_BACKEND=DUCKDB \
  -DEDADB_DUCKDB_ROOT=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6 \
  -DEDADB_ENABLE_PROFILING=OFF -DEDADB_DEBUG_TRACE_SQL_STMT=OFF
cmake --build "$bench_dir/build" --target iEDA -j32

runner=scripts/edadb/performance/duckdb-filler/run.py
python3 "$runner" "$bench_dir/bin/iEDA" "$bench_dir/run-default" --build "$bench_dir/build"
python3 "$runner" "$bench_dir/bin/iEDA" "$bench_dir/run-threads1" --build "$bench_dir/build" --duckdb-threads 1
```

两组顺序运行，输出路径必须不存在。不传线程参数时采用引擎默认值，只有在本机原配置下才对应 40 线程。脚本依次输出样本、汇总和 DEF 审计。

**原始数据：** [单线程复测与诊断](../../../../../scripts/edadb/performance/duckdb-filler/results/20261118/)、[默认配置归档](../../../../../scripts/edadb/performance/duckdb-filler/results/20261117/)、[iEDA 历史基线](optimization-results.md)、[SQLite 配置与结果](sqlite-cost-results.md)。两批的 `manifest.json` 与 `production-diff.txt` 记录实际提交和源码差异。


## 7. 首轮：仅 TrackGrid、SpecialNet 使用 OrderedCursor

先看[有序扫描结果总结：收益、瓶颈与 SQLite 执行计划](sky130-filler-ordered-scan-summary.md)。

本节独立于第 1–6 节的历史批次。iEDA 以 `2df29f4bd` 为起点，core 固定到 EDADB dev `03b43ee471467e8318510500d980721cddb8596b`。本轮是**读路径实验**，不改写入、schema 或 PK/FK。

- 不设 `IEDA_EDADB_READ_MODE` 或设为 `lookup`：沿用逐父查子。设为 `ordered`：仅 TrackGrid、SpecialNet 改为按表路径扫描，比较完整祖先键、保留下一组的首行。普通 Net 等仍按旧路径读取；不可将本轮解释为全设计消除了逐父查询。
- SpecialNet 没有持久化根顺序列，writer 按列表顺序写入。为避免按名字交付改变 DEF，实验模式先按 `rowid` 检查新写入库的名字顺序；遇逆序，该 family 保持 Lookup。此检查的成本包含在读时间内。另用交换 VDD/VSS 的输入验证回退，不将其作为跑分样本。不将 rowid 当作跨重排或更新的业务顺序保证。
- 固定 CPU 2；DuckDB 1.5.6 配置一个线程。每后端用同一二进制写一次新库，再用新进程交替读取同一个库。1 对预热、5 对正式；计时区间为 Tcl 的完整 `edadb_read`，不包含 LEF 加载和导出。每次导出都与同二进制原生 DEF 导出逐字节核验。RSS 为整个进程峰值，不是游标缓冲大小。
- [独立复测脚本](../../../../../scripts/edadb/performance/duckdb-filler/ordered_reads.py)：`python3 scripts/edadb/performance/duckdb-filler/ordered_reads.py {sqlite,duckdb} /path/to/iEDA /tmp/new-output`。最后两次分阶段诊断不计入正式数据。写库时间仅为准备记录，不用于估算写入加速。

**完整读取：同库、同二进制，5 个正式样本的中位数。** 耗时变化以本行 Lookup 为分母；相对原始 iEDA 的比值以历史 47.484 ms 为分母，仅作跨批参照。

| 后端 | Lookup ms | Ordered ms | 耗时变化 | 相对原始 iEDA（Lookup → Ordered） | 进程峰值 RSS 中位数 MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| SQLite | 137.612 | 139.534 | +1.40% | 2.90× → 2.94× | 266.98 → 267.31 |
| DuckDB 单线程 | 21,488.859 | 20,984.815 | −2.35% | 452.55× → 441.93× | 278.40 → 278.57 |

**读取收益在哪里？** 以下是另跑一次的 root 阶段计时，不是正式样本的中位数，也不能与上表相减：

| 后端（Lookup → Ordered，ms） | TrackGrid（切换） | SpecialNet（切换） | 普通 Net（未切换） |
| --- | ---: | ---: | ---: |
| SQLite | 0.124 → 0.137 | 6.920 → 7.164 | 101.151 → 99.428 |
| DuckDB | 7.374 → 2.675 | 458.380 → 19.473 | 20,810.552 → 20,756.384 |

DuckDB 的 5 对完整读取均变快；诊断中 SpecialNet 约快 23.5×，但原本占时最大的普通 Net 没有切换，因此整次读取只少 504.044 ms，仍慢于原生 DEF。SQLite 的 5 对中有 4 对有序模式更慢，不建议据此更改默认值。下一步应优先验证：普通 Net 能否按 PK 扫描子表，同时仍按 `_order_sd` 创建和关联最终对象；不能直接删掉原排序。

**写入与校验。** 本轮仅以写入准备同一文件：SQLite 465.956 ms、DuckDB 24,944.169 ms，各一次，不是写性能复测。每后端另测反序 SpecialNet；原始样本及校验见[SQLite 样本](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/sqlite-samples.tsv)、[SQLite 审计](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/sqlite-audit.json)、[DuckDB 样本](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/duckdb-samples.tsv)、[DuckDB 审计](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/duckdb-audit.json)。这不是完整 adapter 用例矩阵或并发更新测试。

## 8. 全部 15 个 DEF root 使用 OrderedCursor

- **范围：** 仍以 `03b43ee` 为 core；不设 `IEDA_EDADB_READ_MODE` 时使用 Lookup，设为 `ordered` 时 Design、Die、Row、TrackGrid、GCellGrid、Via、Region、Instance、Pin、Blockage、Slot、Group、Fill、SpecialNet、普通 Net 均通过 OrderedCursor 读取。子集合由 core 沿各自表路径读取；嵌入父行的标量不需要独立游标。写入、schema、约束未改。
- **为什么之前只接两类：** SQL 按 PK/FK 顺序扫描，不等于 DEF 对象应按该顺序创建。第一次全量试跑即因 Via 顺序不同未通过字节校验，该批次未用于统计。现在 Row、Slot、Instance、Pin、普通 Net 先取得完整 Shadow，再按 `_order_sd` 交付，保留 ID 分配及关联顺序。Via、Region、Group、GCellGrid、SpecialNet 则暂存有序结果，用一次轻量键查询按本次快照写入次序交付；反序 SpecialNet 不再回退到 Lookup。此做法需要暂存一个 family；不保证大型设计内存有界，也不把 rowid 当作长期业务 ID。
- **实验：** 用本轮新二进制与新建库重跑第 7 节的同库、固定 CPU、1 对预热、5 对正式交替读取。第 7 节是另一批次，判断全量方案收益只除以本轮 Lookup 中位数。复现：在第 7 节脚本命令末尾加 `--all-roots`，使用新输出目录。

| 完整读取（本轮 5 次中位数） | Lookup ms | 全量 Ordered ms | 加速比 | 耗时降低 | Ordered / 历史原生 DEF 耗时 | 进程峰值 RSS 中位数 MiB（Lookup → Ordered） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| DuckDB，单线程 | 20,683.565 | 268.896 | 76.92× | 98.70% | 5.66× | 278.44 → 278.40 |
| SQLite | 136.917 | 125.655 | 1.09× | 8.23% | 2.65× | 267.12 → 267.21 |

- **主要收益来自普通 Net。** 两个后端均为 5 对全快。独立阶段诊断（ms）：DuckDB 的普通 Net **20,002.176 → 130.262**，SpecialNet **458.929 → 19.314**；SQLite 的普通 Net **99.405 → 89.770**，SpecialNet **6.646 → 7.173**。这是整个 family 的恢复时间，不是纯 SQL 耗时。DuckDB 不再对每个普通 Net 的每个父对象重复执行子查询；读取仍慢于历史原生 iEDA（47.484 ms）。
- **证据与边界：** 两引擎的 filler 逐轮与原生导出逐字节比较；额外检查反序 SpecialNet，以及含非空 Region、Blockage、Slot、Group、Fill 的 DEF，不计入计时。原始数据：[DuckDB 样本](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/duckdb-all-samples.tsv)、[15 类阶段诊断与校验](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/duckdb-all-audit.json)、[SQLite 样本](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/sqlite-all-samples.tsv)、[SQLite 审计](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/sqlite-all-audit.json)。未测并发更新、完整回归矩阵或更大 routed 设计；本轮不报告写入加速。

<a id="core-read-cost"></a>

## 9. 纯 EDADB：切换读取策略的直接代价

本节不是 Sky130 端到端耗时。直接调用同一版 core（`03b43ee`）的 `makeReadAllOp`，只切换 Lookup / OrderedCursor；不调用 iEDA adapter，不做 DEF 比较。每个后端、每种根键共用同一数据库。表中为热读中位数，差值 = Ordered − Lookup。

| 后端 | 根主键 | Lookup ms | Ordered ms | 差值 ms | Lookup / Ordered |
| --- | --- | ---: | ---: | ---: | ---: |
| SQLite 3.37.2 | int64 | 5.229 | 4.504 | −0.725 | 1.16× |
| SQLite 3.37.2 | 32 字节字符串 | 5.605 | 5.817 | +0.212 | 0.96× |
| DuckDB 1.5.6 | int64 | 570.110 | 8.346 | −561.764 | 68.31× |
| DuckDB 1.5.6 | 32 字节字符串 | 626.133 | 11.525 | −614.608 | 54.33× |

- **测了什么：** 三层对象图（256 个根、928 个子对象、3,712 个 int64 叶值），两种根键表示相同的逻辑数据。计时从创建读取操作器之前，到全部对象放入输出 vector 并销毁操作器之后；不计开库、BEGIN/COMMIT、建库写入和校验。计时外按键比对根、子对象及其叶值，80 次读取全部通过；不验证原始根交付顺序。
- **怎么复测：** 在 cherry13 从当前 core 源码编译已有[基准程序](../../core/md/experiments/shared-read-20261124/benchmark.cpp)，GCC 11.4、`-O3 -DNDEBUG -DEDADB_SHARED_READ=1 -DEDADB_ENABLE_PROFILING=0`。每组先运行 `<binary> seed <db> <int|text> 256 4 4 32`，再把 seed 依次换成 lookup、ordered、ordered、lookup，四个新进程串行绑定 CPU 2，DuckDB 设置一个线程。每进程读 5 次，丢弃第 1 次，每模式取 8 个正式样本的中位数。[全部原始时间、RSS 和校验结果](../../../../../scripts/edadb/performance/duckdb-filler/results/20261127/core-read.tsv)。
- **结论：** 不含 adapter 时，DuckDB 两种键都明显受益；SQLite 整数键少 13.86%，字符串键多 3.78%（仅 0.212 ms）。这是两种完整读取策略的净差，不是排序或某个函数的独占耗时，也不是删除 adapter 顺序补偿能节省的时间。进程峰值 RSS（每模式两个进程的最终峰值取中位数）在 DuckDB 上分别增加约 1.56 / 2.60 MiB，SQLite 两组差异均小于 0.1 MiB。写入仅用于造数，未测写性能。
- **整数键不保证插入顺序：** 此基准故意按根 ID 从 255 到 0 插入。按 ID 升序读是 0 到 255，仍与写入顺序相反。整数比较和能否保存业务顺序是两个问题。

<a id="original-schema-rerun"></a>

## 10. Sky130 原 schema：完整复测

**保持不变的内容。** 使用原始 `iPL_filler_result.def`（2,604 个 Component、677 个普通 Net），按现有 writer 重新建库。iEDA schema 声明和 core 的 `Table4Class.h` 均无源码差异；逐后端与第 8 节数据库对比，41 张表的建表语句和索引定义不变。没有把名字改为整数键，也没有修改写入事务或 adapter。复用第 8 节两份 Release 二进制（SHA-256 一致），而不是用第 9 节的测试类型代替真实设计。

**整库读取。** 原 `ordered_reads.py --all-roots` 流程；固定 CPU 2，DuckDB 一线程，每个后端用同一新库做 1 对预热、5 对正式交替读取。下表为完整 `edadb_read` 命令中位数，包含打开连接、查询和全部 15 个根的 iDB 重建；不含 LEF 加载、导出及 DEF 比较。

| 后端 | Lookup ms | Ordered ms | 加速比 | Ordered / 历史原生 iEDA 耗时 |
| --- | ---: | ---: | ---: | ---: |
| SQLite 3.37.2 | 137.470 | 126.650 | 1.09× | 2.67× |
| DuckDB 1.5.6 | 21,455.746 | 270.795 | 79.23× | 5.70× |

两个后端 5 对均变快。**按原表和原键，DuckDB 相对自身 Lookup 收益更大，但 SQLite Ordered 的绝对时间更短；两者均未快过历史原生 iEDA 的 47.484 ms。** 原生数值是历史参照，不是本轮对接入 EDADB 前二进制的重测。

**15 个 DEF root 是否都走 Ordered？** 是，但仅当 `IEDA_EDADB_READ_MODE=ordered`；未设置时，全部沿用 Lookup 路径。下表按 [adapter 读取入口](../../../manager/builder/def_builder/def_read_edadb.cpp#L196) 的调用顺序列出。第二列都是**使用 OrderedCursor 之后**的处理方式，不是回退到 Lookup。

| DEF root | Ordered 扫描后如何交付给 iDB | SQLite：Lookup → Ordered（ms） | DuckDB：Lookup → Ordered（ms） |
| --- | --- | ---: | ---: |
| Design | 随游标返回直接恢复 | 0.720 → 0.706 | 1.154 → 2.003 |
| Die | 随游标返回直接恢复 | 0.093 → 0.109 | 1.408 → 2.103 |
| Row | 按 `_order_sd` 排列后交付 | 0.158 → 0.147 | 2.268 → 1.851 |
| TrackGrid | 随游标返回直接恢复 | 0.122 → 0.125 | 7.292 → 2.610 |
| GCellGrid | 非空时再按 `rowid` 恢复根交付顺序 | 0.041 → 0.087 | 0.735 → 2.186 |
| Via | 非空时再按 `rowid` 恢复根交付顺序 | 0.162 → 0.226 | 3.549 → 4.568 |
| Region | 非空时再按 `rowid` 恢复根交付顺序 | 0.034 → 0.037 | 0.378 → 0.630 |
| Instance | 按 `_order_sd` 排列后交付 | 24.836 → 22.749 | 40.552 → 39.818 |
| Pin | 按 `_order_sd` 排列后交付 | 0.994 → 0.868 | 115.135 → 7.496 |
| Blockage | 随游标返回直接恢复 | 0.061 → 0.072 | 0.596 → 1.026 |
| Slot | 按 `_order_sd` 排列后交付 | 0.039 → 0.039 | 0.677 → 0.677 |
| Group | 非空时再按 `rowid` 恢复根交付顺序 | 0.028 → 0.032 | 0.377 → 0.625 |
| Fill | 随游标返回直接恢复 | 0.031 → 0.036 | 0.412 → 0.701 |
| SpecialNet | 非空时再按 `rowid` 恢复根交付顺序 | 6.790 → 7.138 | 462.115 → 19.266 |
| Net | 按 `_order_sd` 排列后交付 | 98.312 → 93.465 | 20707.293 → 131.137 |

逐类耗时来自[同批独立阶段诊断](../../../../../scripts/edadb/performance/duckdb-filler/results/20261127/filler-original-audit.json)，每模式各一次，包含该 reader 的重建工作；不是上面 5 次整库中位数的分解。覆盖不等于每类都加速：例如 DuckDB 普通 Net 从 20,707.293 ms 降到 131.137 ms，而 Via 从 3.549 ms 增到 4.568 ms。26 条持久化一对多子路径的独立非空验证见[逐路径清单](../../test/ordered_paths/coverage.tsv)。

**写入单列。** 本轮仅为读取准备新库，filler 完整写命令各执行一次：SQLite **368.265 ms**、DuckDB **24,758.870 ms**。没有 Lookup / Ordered 两种写法，这两个单样本不作为写入优化或回退的证据。

**直接测 EDADB：同库普通 Net，不经过 iDB 重建。** 使用真实的 `Shadow<IdbNet>` 和原 schema，不再定义合成表。独立进程在连接和表映射就绪后计时：创建 `makeReadAllOp`、逐个 `readNext`、计数并释放 Net Shadow、销毁读取操作器；不调用根级 `fromShadow(IdbNet*)`，不做 adapter 根重排、DEF 解析或导出。单独执行 1 对预热、5 对正式交替读（CPU 2、热缓存），每次均得到与数据库记录一致的 677 个 Net、677 个 Wire、8,997 个 Segment。

| 仅普通 Net 的 core 读取 | Lookup ms | Ordered ms | 加速比 |
| --- | ---: | ---: | ---: |
| SQLite | 90.822 | 82.293 | 1.10× |
| DuckDB | 20,571.200 | 116.585 | 176.45× |

**解释：** 在相同的字符串 Net 主键和原复合父键下，不做 adapter 顺序补偿，DuckDB 的普通 Net 读取就已少约 **20.45 秒**。因此无需换整数键就能获得主要读收益。这个局部测量不是完整设计，也不能从整库时间中直接减出 adapter 排序的代价。

**复现与核查：** 整库沿用第 8 节流程，两个后端审计均通过（含反序 SpecialNet 与可选区段，检查在计时外）。[Net 计时入口](../../test/ordered_paths/filler_net_read.cpp)、[全部预热和正式样本](../../../../../scripts/edadb/performance/duckdb-filler/results/20261127/filler-original-samples.tsv)、[源码/二进制哈希、DDL 一致性及逐类诊断](../../../../../scripts/edadb/performance/duckdb-filler/results/20261127/filler-original-audit.json)。独立 Net 程序可按下面的方式对同一文件重跑（每个后端使用对应的原 Release 构建目录）：

```bash
suite=src/database/edadb/test/ordered_paths
python3 "$suite/build_graph.py" "$BUILD" "$OUT/net-read" "$suite/filler_net_read.cpp"
EDADB_BENCH_DUCKDB_THREADS=1 taskset -c 2 "$OUT/net-read" "$DB" lookup
EDADB_BENCH_DUCKDB_THREADS=1 taskset -c 2 "$OUT/net-read" "$DB" ordered
```

<a id="full-comparison"></a>

## 11. 最终读写总表：原生 DEF、SQLite、DuckDB

同一份 Sky130 GCD filler（726,155 B，2,604 个 Component、677 个普通 Net），预热 1 轮，正式 5 轮取完整命令中位数。**读／文本**以原生 DEF 读取 **75.307 ms** 为分母；**写／文本**以原生 DEF 写入 **8.536 ms** 为分母，均越小越好。

| 实现（读取方式） | 读取 ms | 读／文本 | 写入 ms | 写／文本 |
| --- | ---: | ---: | ---: | ---: |
| 原始 iEDA（DEF 文本） | 75.307 | 1.00× | 8.536 | 1.00× |
| SQLite 未优化（Lookup） | 18,947.358 | 251.60× | 1,895.904 | 222.11× |
| SQLite 已优化（Lookup） | 138.163 | 1.83× | 376.497 | 44.11× |
| SQLite 已优化（Ordered） | **125.956** | **1.67×** | 376.497¹ | 44.11× |
| DuckDB 初版，默认 40 线程（Lookup） | 23,491.114 | 311.94× | 29,217.822 | 3,422.89× |
| DuckDB 初版，1 线程（Lookup） | 20,765.823 | 275.75× | 24,830.308 | 2,908.89× |
| DuckDB 当前版，1 线程（Lookup） | 20,741.590 | 275.43× | 24,872.923 | 2,913.89× |
| DuckDB 当前版，1 线程（Ordered） | **269.106** | **3.57×** | 24,872.923¹ | 2,913.89× |
| DuckDB 当前版，1 线程，补 13 个父键索引（Lookup） | 20,841.220 | 276.75× | — | — |

¹ Ordered 只改读取。每轮同一后端写一次新库，Lookup 和 Ordered 分别读它；两行列出的是**同一组写入样本**，不是两次写实验。最后一行是在已写好的 DuckDB 副本上建索引，仅测读取。

**读取结论**

- SQLite 旧版到优化 Lookup 快 **137.14×**，这是多项修改的合计。保持同库、同二进制再切到 Ordered，快 **1.10×**（少 8.84%）；旧查询方式在已优化库上可以使用父键索引。
- DuckDB 同库从 Lookup 切到 Ordered 快 **77.08×**（少 98.70%）；两个引擎各 **5/5 对**均变快。仅升级 core 保持 Lookup，DuckDB 耗时仅少 0.12%；只补索引反而多 0.48%。明显收益来自减少逐父查询，而非换版本或加索引。普通 Net 的独立证据见[第 10 节](#original-schema-rerun)。
- 两种数据库最快的完整恢复仍慢于同批原生 DEF。早期原生 47.484 ms 属于另一批次，**不用于本表计算**。

**写入结论**

- SQLite 优化后写入快 **5.04×**（少 80.14%）；本轮不拆分事务合并和其他改动各自的净收益。
- 旧 DuckDB 在同一二进制、同一逻辑 CPU 上把线程设置从 40 改为 1，读少 **11.60%**、写少 **15.02%**。这不是 40 核与 1 核的比较。固定 1 线程，新旧 writer 的中位数仅差 **0.17%**，没有写入加速证据；Ordered 未改变逐行写入路径。

**版本与计时边界**
- 原始 iEDA：`007435241`，未集成 EDADB；文本基线是原生 `def_init` / `def_save`，不是逐行文本微基准。
- SQLite 未优化：iEDA `62504bd9d` / core `be6bbdd`，无 13 个子表父键索引，未合并建表和 design 写事务。SQLite 已优化、DuckDB 当前版：iEDA `2df29f4bd` 加全量 reader / core `03b43ee`，按各自后端编译；SQLite 已有父键索引，两者都已合并事务并使用流式 Shadow。
- DuckDB 初版：iEDA `2df29f4bd` / core `8b8566a`，已继承合并事务和流式 Shadow；40 线程与 1 线程使用同一二进制，区别是配置，不是代码优化。
- 各路线轮换先后，新进程绑定 CPU 2、预读输入。数据库计完整 `edadb_read` / `edadb_write`（新库，含建表、插入和提交），不计 LEF 加载、写前 DEF 解析或读后 DEF 导出校验。

**证据：** [原始样本（微秒，轮 0 不参与统计）](../../../../../scripts/edadb/performance/duckdb-filler/results/full-comparison/samples.tsv) · [审计、二进制与输入哈希、13 条索引 DDL](../../../../../scripts/edadb/performance/duckdb-filler/results/full-comparison/manifest.json)。共 75 个正式计时；含预热共 6 份原生导出、48 份数据库恢复导出，全部与原生参考逐字节相同。旧版从上述提交重编；当前两后端复用第 10 节已核验哈希的 Release 二进制。本轮没有修改生产 schema、宏或读写代码。

**复现。** 在 iEDA 仓库根目录，五个 `*_BIN` 分别指向上表的 Release 可执行文件，`DUCKDB_ROOT` 指向 DuckDB 1.5.6 头文件和共享库，输出目录必须不存在：

```bash
g++-10 -O2 -std=c++17 -I"$DUCKDB_ROOT" src/database/edadb/test/net_identity/duck_sql.cpp \
  -L"$DUCKDB_ROOT" -Wl,-rpath,"$DUCKDB_ROOT" -lduckdb -o /tmp/filler-duck-sql
python3 scripts/edadb/performance/duckdb-filler/full_comparison.py \
  --native "$NATIVE_BIN" --sqlite-before "$SQLITE_OLD_BIN" --sqlite "$SQLITE_BIN" \
  --duckdb-before "$DUCKDB_OLD_BIN" --duckdb "$DUCKDB_BIN" --duck-sql /tmp/filler-duck-sql /tmp/filler-new-run
```

<a id="appender-v2"></a>

## 12. Appender v2：同批四路读写对比

写入实现、代码阅读顺序，以及 v1 与 v2 如何分别测量，见 [DuckDB 关系表 Appender 专题](duckdb-relational-appender.md)。

Sky130 GCD filler（726,155 B），cherry13，CPU 12；SQLite、DuckDB 使用配对里程碑 iEDA `d398f2cb9` / core `95e5083` 的发布二进制，DuckDB 为 **1 线程、PK/FK 关系表**。四条路径轮换先后，每条预热 1 轮、正式 5 轮。下表为完整 Tcl 命令中位数；耗时比 = 本行中位数 ÷ 同批原生文本中位数。写库含建表和提交，不含写前加载 DEF、命令返回后关库；文本写不额外加 fsync。

| 实现 | 读取 ms | 读／文本 | 写入 ms | 写／文本 |
|---|---:|---:|---:|---:|
| 原生 iEDA DEF | 74.861 | 1.00× | 8.520 | 1.00× |
| 已优化 SQLite（Lookup） | 145.051 | 1.94× | 392.290 | 46.04× |
| 已优化 SQLite（Ordered Scan） | 129.405 | 1.73× | 398.547 | 46.78× |
| DuckDB（Ordered Scan + Appender v2） | 255.623 | 3.41× | 928.524 | 108.98× |

SQLite 切换 Ordered 后完整读取少 **15.646 ms（10.8%）**。两组均使用同一 SQLite 二进制、独立新建数据库；写入实现相同，两行写入时间的差异不代表更换读法带来写入收益。DuckDB v2 在此输入上读写均未超过 SQLite。**本批未测 v2 的 40 线程**；第 11 节的 40 / 1 线程是旧版 Lookup、逐行写入、固定 CPU 2，并非 v2 的线程数对照。

**核验：** [逐轮原始微秒与导出指纹](../../../../../scripts/edadb/performance/duckdb-filler/results/appender-v2-fourway/samples.tsv) · [输入与二进制清单](../../../../../scripts/edadb/performance/duckdb-filler/results/appender-v2-fourway/manifest.json)。逐条对照计时日志，排除轮次 −1 后复算 20 组正式样本；含预热的 24 份导出 DEF 的 SHA-256 全部与原生结果相同。复核历史原始 TSV 后，第 3–4 节及第 11 节所列的 DuckDB 40 / 1 线程读写中位数无需更改。

### 两个里程碑放在一起看

同一 Sky130 filler，以下均为完整命令的五轮中位数（ms）。**横向看同一行**可比较同批读法；两个里程碑的列举是历史对照，不是同批单变量实验。

| 里程碑 / 后端 | Lookup 读 | Ordered 读 | 完整写入 |
|---|---:|---:|---:|
| Ordered Scan v1 · SQLite | 138.163 | 125.956 | 376.497 |
| Ordered Scan v1 · DuckDB（1 线程，逐行 INSERT） | 20,741.590 | 269.106 | 24,872.923 |
| Appender v2 · SQLite | 145.051 | 129.405 | 392.290 / 398.547（两种读模式各建一次库） |
| Appender v2 · DuckDB（1 线程，Appender） | 未测 | 255.623 | 928.524 |

- **v1 解决读。** 同库从 Lookup 换成 Ordered，SQLite 快 **1.10×**，DuckDB 快 **77.08×**；写入没有改。两者的 Ordered 读仍分别是同批文本耗时的 **1.67×、3.57×**。
- **v2 主要解决 DuckDB 写。** 两个里程碑记录的 DuckDB 写时间从 **24.873 s** 到 **0.929 s**，但不能把这个跨批差额都归给 v2：中间先有 Appender v1 替代逐行 INSERT，再有 v2 让多个根对象共用批次。单独比较后一步时，filler 写中位数为 **7.197 s → 0.892 s（8.07×）**，见[同批 Appender 对照](duckdb-relational-appender.md)。两个里程碑的 DuckDB Ordered 读为 **269.106 / 255.623 ms**，不据此推断单次取值的独立收益。

## TODO
duckdb 测试使用2.0版本的backend
write write datachunk

修改读 curosr：
- select stmt 加入 order by
- 需要检查order by读取的父object的边界
  - test + fetch; 检查缓存池中的内容，把 a1 值的 b tuples 都读完
  - select<T> op buffer 下一条tuple，确定是不是 ax已经读完
    - 嵌套N层的每个pkfk都需要比较，避免相同C 不同B的case
- 任意层次的嵌套需要每层都比较pk fk，每个tuple都要比较
  - 思考：pk fk 定义为bytes 拼成一个长的bytes？
