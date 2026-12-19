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
