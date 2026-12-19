# ISPD 2019 test10：SQLite 与 DuckDB 关系表读取

## 读取

**同一份 1.81 GB 布线 DEF，cherry13 串行 5 轮。** 相对各自的 Ordered Scan 基线，SQLite 完整读取耗时降低 **28.89%**（1.41×），DuckDB 降低 **40.16%**（1.67×），两库都是 5/5 轮更快。与原生 DEF 相比，SQLite P12 仍多用 49.32 s，DuckDB P12 多用 38.82 s。

| 实现 | 完整读取（s） | 读 / DEF | 普通 Net（s） | 进程峰值 RSS（GiB） |
|---|---:|---:|---:|---:|
| 原生 iEDA DEF | **114.39** | 1.00× | — | 16.36 |
| SQLite 基线 | 231.52 | 2.02× | 205.66 | 16.42 |
| SQLite P8 | 179.41 | 1.56× | 153.48 | 16.93 |
| SQLite P12 | **163.71** | **1.43×** | 137.04 | 16.94 |
| DuckDB 基线（逐格 GetValue） | 257.16 | 2.24× | 228.99 | 19.68 |
| DuckDB P8 | 156.46 | 1.37× | 129.24 | 19.68 |
| DuckDB P12 | **153.43** | **1.34×** | 126.79 | 19.68 |

- **P12 是保留版，不是把所有编号相加。** 相对 P8，SQLite 再省 16.16 s（8.98%），DuckDB 再省 3.21 s（2.06%）。默认读取仍是 Lookup，这里只比较 Ordered。
- **主要收益在普通 Net**：基线到 P12，SQLite 整库省 66.95 s、Net 省 67.20 s；DuckDB 整库省 103.27 s、Net 省 101.87 s。Net 已包含在完整读中，其他阶段有波动，两个差值不能相加。
- **剩余差距**：SQLite 和 DuckDB 的 Net 恢复分别占完整读的 83.86%、82.60%。若其他阶段耗时不变，要追平同轮 DEF，Net 还需分别缩短约 36.0%、30.8%。这是目标，不是已测得的可优化空间。

### 各阶段独立效果

每格为 **节省秒数 / 耗时降幅（更快轮数）**。正数表示变快，负数表示变慢；— 表示该后端没有单独测这一步。对照是上一项保留的版本，不是统一对原始基线。

| 阶段 | 改动 | 对照 | SQLite | DuckDB |
|---|---|---|---:|---:|
| P0 | 扁平列按类型直接取值 | DuckDB 基线 | — | 36.53 / 14.27%（5/5） |
| P1 | 直接比较父键 | P0 | — | 36.85 / 16.80%（5/5） |
| P2 | 同一父组复用祖先键 | P1 | — | 11.76 / 6.52%（5/5） |
| P3 | 连续下标免哈希查重 | P2 | — | 7.15 / 4.25%（5/5） |
| P6 | Point 只按完整父键分组 | SQLite 基线 | 31.74 / 13.71%（5/5） | — |
| P7.1 | 直接比较父键 | P6 | 6.82 / 3.41%（5/5） | — |
| P7.2 | 同一父组复用祖先键 | P7.1 | 5.48 / 2.86%（5/5） | — |
| P7.3 | 用目标槽或位图查重 | SQLite P7.2 / DuckDB P3 | 5.95 / 3.20%（5/5） | −0.02 / −0.01%（2/5） |
| P8 | 普通 Point 向量交给 iDB，避免逐点复制 | P7.3 | 3.50 / 1.93%（5/5） | 4.17 / 2.60%（5/5） |
| P9 | 减少叶子表在父组内的 SQL 排序 | P8 | **12.92 / 7.20%（5/5）** | **−1.75 / −1.13%（0/5）** |
| P10 | 复用外键起始列号 | P9 | 0.11 / 0.06%（3/5） | 1.11 / 0.71%（5/5） |
| P12 | 复用金属层和过孔定义 | P10 | 2.67 / 1.60%（5/5） | 3.61 / 2.32%（5/5） |

**为什么两库都保留 P9？** 两库对 Point、InstancePin 引用、Via 引用统一按完整父键分组；Point 按 `_vec_idx` 放回，引用在组内按 `_order_sd` 恢复。SQLite 在 P6 已处理 Point，P9 又省了两类引用的临时排序。DuckDB 在 P9 同时调整三类，五轮都变慢。保留是为了让两库共用一套恢复规则，不是因为两库都加速。这里测的是 P8 → P9，不能据此推算 P12 撤掉 P9 会省多少。

[实际 SQL 与查询计划](results/relational-read/p9-p13/leaf-sql.tsv) · [26 条路径的顺序和 SQL 次数](results/relational-read/p9-p13/coverage.tsv) · [附录：未采用的实验方案](ispd19-test10-history.md#附录未采用的实验方案)

### 计时与校验

- cherry13，CPU 2，Release，SQLite 3.37.2、DuckDB 1.5.6（1 线程），开启阶段计时，关闭 core profiling。同一后端使用同一份快照，每轮轮换起点和方向，每次用新进程，不清系统缓存。
- 先加载合并 LEF，再计原生 `def_init` 或完整 `edadb_read`。Net 包含查询、Shadow 恢复和 iDB 挂接。校验导出不计入读取时间，RSS 覆盖整个进程。
- 耗时、RSS 取中位数。节省 = 对照 − 新版；降幅 = 1 − 新版 / 对照；加速比 = 对照 / 新版；读 / DEF = 该版 / 原生 DEF。差值与比例先同轮配对，再取中位数；不能直接用表中两个中位数相减或把各行降幅相加。
- 每轮原生 DEF 1 次、SQLite 11 次、DuckDB 15 次。**135/135 次**导出与原生参考逐字节一致，数据库读前读后 SHA-256 一致。第 4 轮 DuckDB P7.3 进程 CPU 利用率为 78%，样本保留。


### P12 读普通 Net：时间花在哪一步？

在 cherry13 上单独计时一次，两个后端的完整 DEF 导出均与原生结果逐字节一致。以下是**定位开销的单次诊断，不替换上面的五轮成绩**。本次完整读取为 SQLite 243.10 s、DuckDB 148.31 s，尤其 SQLite 明显偏离五轮中位数。括号为阶段耗时占本次普通 Net 总耗时的比例。

| 同一次读取中的阶段 | SQLite | DuckDB |
|---|---:|---:|
| 读取 8 张表、匹配父键、构造并暂存 Shadow | **188.03 s（88.69%）** | **100.07 s（81.75%）** |
| 按 `_order_sd` 排列 Net 根对象 | 0.09 s（0.04%） | 0.09 s（0.07%） |
| 创建 iDB 对象、挂接引用和布线、释放 Shadow | 23.87 s（11.26%） | 22.25 s（18.18%） |
| **普通 Net 合计** | **211.99 s** | **122.42 s** |

**如果只取字段呢？** 单独重放 [SQLite](results/relational-read/p15-p16/sqlite.sql) 和 [DuckDB](results/relational-read/p15-p16/duckdb.sql) 的 8 条 SELECT，各读取 9,264.77 万行、7.32 亿个值并计算摘要，不生成 Shadow。SQLite 逐行取列 **117.43 s**，DuckDB 逐块按列取值 **72.37 s**。这是独立对照：消费顺序、校验和缓存状态不同，不能相加，也不能把第一行减去重放时间当作纯 Shadow 耗时。表中 0.09 s 只指根对象排序，不含 SQL 内部排序。

**优先查 Segment 和 Point。** 再把 8 条 SQL 分别放入独立进程，各执行一次。最后一列只以这 8 次取值计时之和为分母，不是完整读取占比。

| 逐表取值 | Segment | Point | ViaRef | 其余 5 表 | 8 表合计 | Segment + Point 占比 |
|---|---:|---:|---:|---:|---:|---:|
| SQLite | 46.53 s | 44.04 s | 14.61 s | 9.03 s | 114.21 s | **79.30%** |
| DuckDB | 28.66 s | 30.89 s | 9.58 s | 3.38 s | 72.52 s | **82.13%** |

[分阶段计时](results/relational-read/p15-p16/split.tsv) · [取值重放](results/relational-read/p15-p16/fetch.tsv) · [逐表重放](results/relational-read/p15-p16/tables.tsv) · [复现方法](relational-read.md#p15p16net-分配与恢复时机)

### Segment 和 Point：为什么慢？

**先分清查询执行和客户端取值。** 在 cherry13 重放原来的两条 SQL（Segment 3,031.57 万行、Point 4,396.67 万行）。下表为两个独立进程的耗时之和，每种一次，不含开关库和对象恢复。两种查询投影相同。

| 两表合计 | 原 SQL：只推进结果 | 原 SQL：取全字段并校验 | 去掉 ORDER BY：只推进结果 | 去掉 ORDER BY：取全字段并校验 |
|---|---:|---:|---:|---:|
| SQLite | 45.45 s | **87.13 s** | 32.34 s | 72.91 s |
| DuckDB | 55.69 s | **58.25 s** | 7.16 s | 9.83 s |

- **SQLite**：Segment 用主键索引、Point 用父键索引，实际排序次数均为 0。去掉排序要求后改走表扫描，少用的 14.22 s 不是排序时间。有序读取中取值和摘要的差值为 41.68 s，不是单纯 API 时间。
- **DuckDB**：原计划含 `ORDER_BY`，去掉后只剩顺序扫描。取全字段少用 48.42 s，而原 SQL 只推进结果也要 55.69 s。主要差异在取值之前的查询执行和结果生成，不是客户端逐个读字段。
- **不能直接删 ORDER BY**：两库取全字段的无序摘要一致，但返回次序已变。[有序游标](../../core/include/edadb/DbChildReadTraversal.h#L100)只能向前匹配父组；`_vec_idx` 只能恢复组内位置。

**保持父组顺序再测。** 在 14,002 个 Net 的临时样本上，每项预热一轮、正式五轮，两表均返回原有字段。对照和候选使用同一副本，降幅按同轮配对。

| 只改变一项 | 对照 | 候选 | 耗时降幅 | 更快轮数 |
|---|---:|---:|---:|---:|
| SQLite：原索引 → 覆盖索引 | 1,310.78 ms | 1,113.23 ms | **15.01%** | 5/5 |
| DuckDB：网名排序 → 按网名字典序编号排序 | 718.71 ms | 511.91 ms | **28.81%** | 5/5 |

**为什么优先验证 DuckDB？** 两个方案都保留完整父组顺序，DuckDB 的查询仍返回网名，只把第一排序键换成预先生成的整数。Point 组内行序虽变，按 `_vec_idx` 恢复后，两个后端的 468,703 个父组、679,431 个点逐组核对一致。下一步先在完整快照上测编号生成、存储及整库读写代价。编号随网名集合变化，不能当作稳定主键。

**SQLite 先只测 Point。** 覆盖索引让引擎直接从索引取齐字段，无需再查表；Point 单表降 18.36%，Segment 降 11.89%。但在原索引之外再加两个覆盖索引，八张 Net 表的样本库从 89.64 增至 132.22 MiB（+47.51%）。应先验证只覆盖 Point 的读写和空间代价。

以上是查询诊断，并非完整 `edadb_read` 的加速比。两组均未计入建索引或生成编号的时间，未修改生产实现。

[全量记录](results/relational-read/net-scan/full.tsv) · [抽样诊断](results/relational-read/net-scan/sample.tsv) · [保序对照](results/relational-read/net-scan/layout.tsv) · [复现与计时边界](relational-read.md#segment-和-point-读取诊断)

### P15、P16：减少分配、提前恢复是否值得？

**两项均不并入生产，保留 P12。** 用 test10 的同一批 14,002 条普通 Net，各预热 1 轮、串行 5 轮。计时覆盖读库、构造 Shadow、恢复布线和释放布线 Shadow，不含 Pin 挂接。下表是**抽样时间**，括号为相对 P12 的同轮耗时降幅中位数和更快轮数。

| 单独改变一项 | SQLite | DuckDB |
|---|---:|---:|
| P12：每个 Segment 单独分配，排完 Net 再恢复布线 | 2,585.79 ms | 1,965.22 ms |
| P15：Segment Shadow 连续按值存储 | 2,589.75 ms（−0.15%，1/5） | 1,998.98 ms（−1.66%，0/5） |
| P16：读完一个 Net 就恢复布线并释放布线 Shadow | 2,582.37 ms（+0.33%，3/5） | 1,950.34 ms（+0.66%，5/5） |

- **P15**：少了 468,703 次单独分配，但扩容要搬动 136 字节的对象而非 8 字节的指针。两库累计申请量都增加 **99.36 MiB**，不是峰值增加了这么多。
- **P16**：提前释放只缩短暂存期，分配次数和累计申请量不变。进程峰值 RSS 中位数下降约 5 MiB，耗时降幅均不足 1%，不值得增加一套交付逻辑。

[逐轮耗时和 RSS](results/relational-read/p15-p16/geometry.tsv) · [独立分配计数](results/relational-read/p15-p16/allocations.tsv) · [实现与复算](relational-read.md#p15p16net-分配与恢复时机)

## 数据集与原生 iEDA 对照

[ISPD 2019 test10](https://www.ispd.cc/contests/19/) 是一个 **32 nm 四核设计**，包含 16 个存储块，使用 9 层金属布线。本次选用竞赛冠军 Dr. CU 提交的 `15.t10.def`，这是初始详细布线结果，不是未布线的竞赛输入，也不是已通过 DRC 签核的设计。

**与 [Superblue12](superblue12-layers.md) 的主要区别是普通信号网带有实际布线。** SB12 的 `floorplan.def` 没有普通网布线；test10 的 895,253 条普通网中，895,075 条带布线（99.98%），平均每条已布线网有约 34 个 Segment。因此本次能测到恢复和保存线段、坐标点、过孔引用的成本。

| 设计特征 | [实际文件统计](results/ispd19-test10-layers/def-counts.txt) |
|---|---|
| 输入文件 | [合并工艺与单元 LEF](https://www.ispd.cc/contests/19/benchmarks/ispd19_test10.tgz) 326.01 kB；[布线后 DEF](https://drive.google.com/file/d/1DJfvEa3clBh-fQxO2vasjzk-tljPyxIK/view?usp=sharing) 1.81 GB |
| 实例与引脚 | 899,404 个实例，3,221 个顶层引脚 |
| 普通网 | 30,315,719 个 Segment，含 4,047,247 个矩形（RECT）；12,617,530 个过孔引用 |
| 特殊网 | 2 条，合计 4,008 个 Segment |

### 一条网在关系库中如何存储？

一条普通 Net 可以有多条 Wire；每条 Wire 包含多个 Segment；每个 Segment 再关联 Point 和 ViaRef。以[首轮 SQLite 库的 41 张表](results/ispd19-test10-layers/sqlite-tables.tsv)为例，**普通网的布线子表占全库行数的 93.83%、字段值数的 94.50%**。

| 普通 Net 的布线子表 | 行数 | 每行列数 | 字段值数（含外键和 NULL） |
|---|---:|---:|---:|
| Wire | 895,075 | 5 | 4,475,375 |
| Segment | 30,315,719 | 12 | 363,788,628 |
| Point | 43,966,661 | 6 | 263,799,966 |
| ViaRef | 12,617,530 | 6 | 75,705,180 |
| VirtualPoint 下标 | 0 | 5 | 0 |
| **布线子表合计** | **87,794,985** | — | **707,769,149** |
| 全库（含上述子表） | 93,571,082 | — | 748,963,061 |

## 写入

本批只测读取，不重测 DB 写入。上一次[独立五轮写入](ispd19-test10-history.md#写入)：原生 DEF 25.86 s、SQLite 525.17 s、DuckDB Appender v2 749.70 s。原生 DEF 不另加 `fsync`，数据库计入新库初始化、建表和事务提交。不能将历史写入与本批读取拼成同轮读写结果。

## 复现与证据

- **交付回归（2026-12-19，core `f9a08f3`）**：复用本批 P12 二进制，两库各通过 [15/15 个 DEF 往返用例](verify_release.py)和[反序多矩形对象图检查](../ordered_paths/README.md)，26 条子表路径各执行一次 SELECT。DuckDB 注入重复键后 41 张表均为空，同进程重试并在新进程重读通过。本次复核未重跑计时。

- **样本**：[135 次整库读取](results/cherry13-serial/test10-p0-p13-01/samples.tsv) · [运行清单和 SHA-256](results/cherry13-serial/test10-p0-p13-01/manifest.json) · [脚本原始汇总](results/cherry13-serial/test10-p0-p13-01/summary.md)。清单中的 `6928960b4` / `95e5083` 是测试时的 HEAD，程序还包含当时的未提交改动；P12 对应[生产源码与二进制指纹](results/relational-read/p9-p13/checks.json)。
- **输入**：cherry13 的 `~/edadb-bench/test10-p0-p13-01/input/`：`tech.lef`、`15.t10.def`、`native.def`、`sqlite.db`（6.64 GB）、`duckdb.db`（3.49 GB）。快照来自前批第 4 轮的 [SQLite](results/cherry13-serial/cherry13-v3-01/samples.tsv#L102) 和 [DuckDB P3](results/cherry13-serial/cherry13-v3-01/samples.tsv#L100)。大文件不入库。
- **实现与复测**：[阶段改动和复现](relational-read.md#整库逐阶段复测) · [补编脚本](build_test10_reads.py) · [串行驱动及统计](run_test10_reads.py) · [Tcl 计时边界](physical_roundtrip.tcl) · [历史分层诊断](ispd19-test10-history.md#历史实验五机基线与独立诊断)。
