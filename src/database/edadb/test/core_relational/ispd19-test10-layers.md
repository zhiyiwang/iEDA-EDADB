# ISPD 2019 test10：PK/FK 读写分阶段计时

**基线**：`milestone/ieda-ispd19-test10-results-v1`。沿用 Superblue12 v3 的 iEDA 生产代码和 EDADB `95e5083`；向量取值仅用于独立诊断，未用于完整读。

## 1 数据集与原生 iEDA 对照

**结论：** test10 有 99.98% 的普通网带布线，可测量 SB12 布局数据未覆盖的普通网布线读写成本。

[ISPD 2019 test10](https://www.ispd.cc/contests/19/) 是一个 **32 nm 四核设计**，包含 16 个存储块，使用 9 层金属布线。本次选用竞赛冠军 Dr. CU 提交的 `15.t10.def`，这是初始详细布线结果，不是未布线的竞赛输入，也不是已通过 DRC 签核的设计。[与 SB12 对照：设计阶段、布线覆盖率和嵌套深度](datasets.md)

与 [Superblue12](superblue12-layers.md) 不同，test10 的 895,253 条普通网中，895,075 条带布线，平均每条已布线网有约 34 个 Segment。

| 设计特征 | [实际文件统计](results/ispd19-test10-layers/def-counts.txt) |
|---|---|
| 输入文件 | [合并工艺与单元 LEF](https://www.ispd.cc/contests/19/benchmarks/ispd19_test10.tgz) 326.01 kB；[布线后 DEF](https://drive.google.com/file/d/1DJfvEa3clBh-fQxO2vasjzk-tljPyxIK/view?usp=sharing) 1.81 GB |
| 实例与引脚 | 899,404 个实例，3,221 个顶层引脚 |
| 普通网 | 30,315,719 个 Segment，含 4,047,247 个矩形（RECT）；12,617,530 个过孔引用 |
| 特殊网 | 2 条，合计 4,008 个 Segment |

### 1.1 一条网在关系库中如何存储？

**结论：** 普通网的布线子表占 SQLite 全库行数的 93.83%、字段值数的 94.50%。

一条普通 Net 可以有多条 Wire；每条 Wire 包含多个 Segment；每个 Segment 再关联 Point 和 ViaRef。下表统计[首轮 SQLite 库的 41 张表](results/ispd19-test10-layers/sqlite-tables.tsv)。

| 普通 Net 的布线子表 | 行数 | 每行列数 | 字段值数（含外键和 NULL） |
|---|---:|---:|---:|
| Wire | 895,075 | 5 | 4,475,375 |
| Segment | 30,315,719 | 12 | 363,788,628 |
| Point | 43,966,661 | 6 | 263,799,966 |
| ViaRef | 12,617,530 | 6 | 75,705,180 |
| VirtualPoint 下标 | 0 | 5 | 0 |
| **布线子表合计** | **87,794,985** | — | **707,769,149** |
| 全库（含上述子表） | 93,571,082 | — | 748,963,061 |

<a id="sec-1-2" name="sec-1-2"></a>

### 1.2 完整设计与原生 DEF 对照

**结论：** 五台机器的完整读写排名一致：原生 DEF 最快，SQLite 其次，DuckDB 最慢。

表内为[完整命令 M1](timing-methods.md#m1) 的[五组中位数](results/ispd19-test10-layers/paired/stages.tsv)。读／文本、写／文本分别以同机原生 `def_init`、`def_save` 为分母，越小越快。

| 实现 | 完整读 | 读／文本 | 完整写 | 写／文本 | 输出文件 | 读／写进程峰值 RSS |
|---|---:|---:|---:|---:|---:|---:|
| **原生 iEDA DEF 文本** | **111.36 s** | 1.00× | **28.42 s** | 1.00× | 1.61 GB | 同一进程 16.36 GiB |
| SQLite PK/FK，Ordered | 229.37 s | 2.05× | 518.23 s | 17.95× | 6.64 GB | 16.42 / 16.37 GiB |
| DuckDB PK/FK，Ordered + Appender v2，1 线程 | 247.99 s | 2.23× | 760.21 s | 26.36× | 3.49 GB | 19.68 / 20.86 GiB |

按同机比值，DuckDB 比 SQLite **读慢 8.43%、写慢 46.88%**。读差距主要在普通 Net 恢复；写差距分布在对象写入和事务提交。五组文本写入范围 24.55–33.45 s，耗时比受分母波动影响。

### 1.3 计时方法

**结论：** 五台机器导出的 20 份 DEF 逐字节一致。

沿用[统一计时方法 M1–M8](timing-methods.md)。以下是 test10 的运行配置与统计口径，示例文档中的 SB12 耗时不参与计算。

- **配置**：[cherry05、09、10、11、12](results/ispd19-test10-layers/paired/hosts.tsv)，Xeon E5-2650 v3，约 126 GiB 内存，本地 ext4。沿用 [SB12 Release](superblue12.md#superblue12-本批实验配置) 和 core `95e5083`，不改 PK/FK、事务或同步配置。各机先跑原生 DEF，09、11 先测 DuckDB，其余先测 SQLite，每机串行。不是在同一台机器重复五次。
- **边界**：[M1](timing-methods.md#m1) 用 Tcl 计完整命令，[M2](timing-methods.md#m2) 用 C++ 计各阶段。LEF 预先加载。写新库后用新进程重读，不清系统缓存。RSS 覆盖整个进程，包含准备和校验。
- **统计**：阶段占比 = 阶段耗时 ÷ 同次同后端完整读或写耗时。时间、差值、比值、占比各自逐机计算再取中位数，因此中位数不能直接相加或相除。独立探针不计入主对照，cherry13 的[前期单轮](results/ispd19-test10-layers/round1.tsv)和本次分发数据时的复核也不并入。
- **校验**：[30 个进程均正常退出](results/ispd19-test10-layers/paired/checks.tsv)。每台对比原生导出、原生重读导出、SQLite 和 DuckDB 重开导出的 SHA-256。[竞赛原件与原生输出](results/ispd19-test10-layers/def-counts.txt)排版不同，实例、网络和布线计数一致。

<a id="sec-2" name="sec-2"></a>

## 2 读取

**结论：** 查询和恢复 15 类对象占两库完整读取时间的 96% 以上。

原生 `def_init` 读取布线 DEF 用时 **111.36 s**。数据库在新进程中执行 `edadb_read`，包括 iEDA 后处理，不计验证用的 DEF 导出。

| 读取阶段 [M2](timing-methods.md#m2) | SQLite Ordered | DuckDB Ordered，1 线程 |
|---|---:|---:|
| 1. 开库、配置、注册表映射 | 0.35 ms（<0.01%） | 48.53 ms（0.02%） |
| **2. 查询、填充 Shadow、恢复 15 类 iDB 对象** | **221.04 s（96.37%）** | **239.59 s（96.58%）** |
| 3. iEDA 其余工作，含 buildNet、buildBus、log | 8.33 s（3.63%） | 8.45 s（3.40%） |
| **完整读** [M1](timing-methods.md#m1) | **229.37 s（100%）** | **247.99 s（100%）** |

<a id="sec-2-1" name="sec-2-1"></a>

### 2.1 按对象拆分读取时间

**结论：** 普通 Net 恢复占 DuckDB 与 SQLite 完整读取耗时差额的 93.54%。

| 读取对象（含子表） [M2](timing-methods.md#m2) | SQLite | DuckDB |
|---|---:|---:|
| **普通 Net** | **203.72 s（88.87%）** | **221.73 s（89.40%）** |
| Instance | 15.01 s（6.58%） | 15.92 s（6.41%） |
| 其余 13 类合计 | 1.98 s（0.86%） | 2.01 s（0.81%） |

- **对比文本**：SQLite、DuckDB 分别多用 **117.35 s、136.63 s**。若只改普通 Net，要追平文本，Net 恢复耗时分别需降低 **57.6%、61.6%**（读差额 ÷ 本库 Net 耗时）。
- **两库对比**：DuckDB 多用 **19.28 s**，其中[普通 Net 恢复](../../../manager/builder/def_builder/def_read_edadb.cpp#L851)多用 **18.04 s（占差额 93.54%）**。这个时间包含查询、取值、父子匹配和 iDB 对象组装。

<a id="sec-2-2" name="sec-2-2"></a>

### 2.2 普通 Net 恢复

**结论：** 读取并填充普通 Net 的 Shadow 占两库完整读取时间的约 78%，而根对象排序只占 0.04%。

在 cherry04、07、08 上，使用[同一对数据库快照](results/ispd19-test10-layers/paired/db.sha256)，按 [M3](timing-methods.md#m3) 分别计时普通 Net 的三个阶段。括号以[各机同后端完整读](results/ispd19-test10-layers/paired/idb-read.tsv)为分母，再取中位数，不与主对照相加。

| 普通 Net 的恢复顺序 | SQLite | DuckDB |
|---|---:|---:|
| **查询、取值、匹配父子键、填充 Shadow** | **179.24 s（78.19%）** | **193.96 s（78.04%）** |
| 在 adapter 中按原顺序排列 Net 根对象 | 0.09 s（0.04%） | 0.09 s（0.04%） |
| 从 Shadow 创建 iDB 对象、挂接引脚和布线 | 24.41 s（10.65%） | 28.11 s（11.19%） |
| 本组完整读，含其余对象和后处理 | 229.24 s | 248.54 s |

三组同机差值中位数：DuckDB 完整读多 20.75 s，其中普通 Net 填充 Shadow 多 15.49 s，组装多 3.69 s。这里的根排序不含数据库的 `ORDER BY`。

[额外样本](results/ispd19-test10-layers/paired/read-checks.tsv)：cherry06 两次读取的 GNU time 文件系统输入计数均超过 140 万，另三台为 8–120。该机 SQLite / DuckDB 读为 584.60 / 303.35 s，DEF 校验通过，但[后续顺序读文件](results/ispd19-test10-layers/paired/cherry06-db-read.tsv)仍有物理读盘，缓存条件不同，单列保留，不计入上述三组。

<a id="sec-2-3" name="sec-2-3"></a>

### 2.3 读取操作拆分

**结论：** 单次诊断中，SQLite 读操作里最耗时的是 `step`，DuckDB 则是取列和父键比较。

cherry14 上[独立诊断](results/ispd19-test10-layers/paired/diagnostic.tsv)，SQLite、DuckDB 完整读分别为 **260.26 s、257.36 s**。覆盖全部对象，不与上表相加。DuckDB 的 `Execute`、`Fetch` 逐次计时 [M7](timing-methods.md#m7)，其余按采样比例估计 [M6](timing-methods.md#m6)。探针有额外开销，不用这组数据判断两库快慢。

| 读取操作 | SQLite | DuckDB |
|---|---:|---:|
| 执行并取回结果（SQLite `step`；DuckDB `Execute + Fetch`） | **97.30 s（37.39%）** | 54.37 s（21.13%） |
| 取列 `Column`，DuckDB 还包含父键比较 | [27.28 s](results/ispd19-test10-layers/paired/diagnostic.tsv#L142)（10.48%） | **[99.62 s](results/ispd19-test10-layers/paired/diagnostic.tsv#L20)（38.71%）** |
| EDADB core 遍历等 | 79.02 s（30.36%） | 43.81 s（17.02%） |
| iEDA adapter 排序、组装等 | 47.54 s（18.27%） | 50.01 s（19.43%） |

- **查询少，行数没少。** Point、Segment 各查一次，但合计有 7,428 万行，占全库行数的 **79.39%**。DuckDB 的 36 次 `Execute` 共 50.37 s，其中这两条查询用 **41.17 s（81.74%）**；取回所有结果块另用 4.00 s。
- **拿到结果块，还没得到 iDB 对象。** DuckDB 仍要[逐格取值、判空、转换类型和比较父键](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L148)，因此不能把取列项全算作 `GetValue`。两库的探针覆盖范围不同，以下用相同字段和摘要单独验证取值成本。

<a id="sec-2-4" name="sec-2-4"></a>

### 2.4 不生成 Shadow 的数据库读取

**结论：** 独立重放 SQL 时，DuckDB 按行取值略快于 SQLite，按列取值相对自身按行取值的加速比为 2.19×。

在 cherry04、07、08 上，按 [M4](timing-methods.md#m4) 分别重放 [SQLite](results/ispd19-test10-layers/paired/sqlite.sql) 和 [DuckDB](results/ispd19-test10-layers/paired/duckdb.sql) 的 36 条查询。每行是一个独立实验，不相加。括号内为[本项时间](results/ispd19-test10-layers/paired/db-read.tsv) ÷ [同机同后端的完整诊断读](results/ispd19-test10-layers/paired/idb-read.tsv)，逐机计算后取中位数。读取进程的 `read_bytes` 均为 0，反映热缓存，不是物理磁盘带宽。

| [读取到哪一步停止](sb12_db_read.cpp#L278) | [SQLite](sb12_db_read.cpp#L171) | [DuckDB](sb12_db_read.cpp#L142) |
|---|---:|---:|
| 仅将数据库文件顺序读入缓冲区，不执行 SQL | 1.07 s（0.47%） | 0.65 s（0.26%） |
| 执行查询，取完所有行或结果块，不取字段（`step` / `Fetch`） | 84.03 s（37.00%） | 51.81 s（20.87%） |
| **按行**取出、校验全部字段（`sqlite3_column_*` / `GetValue`） | **124.695 s（54.54%）** | **121.31 s（48.81%）** |
| **按列**读取每个结果块的类型化数组并校验 | 未测 | **55.57 s（22.36%）** |

以同机「取值校验 − 只取行或块」除以字段数，SQLite 按行、DuckDB 按行、DuckDB 按列分别增加 **54.3、93.1、5.2 ns/值**。DuckDB 取完结果块较快，但逐格取值抵消了大部分优势。加速比按各机 DuckDB 按行时间 ÷ 按列时间取中位数，不含父子匹配和对象组装。

**SQLite 排序。** 在同一快照用 SQLite 3.37.2 [检查查询计划](results/ispd19-test10-layers/paired/sqlite-plan.tsv)：Segment 按主键索引扫描；Point、ViaRef 用父键索引后，仍需临时 B 树完成组内排序。未单独计时排序。

**DuckDB 执行 SQL。** cherry15 用 1 线程[重放实际 36 条 SELECT](results/ispd19-test10-layers/paired/queries.tsv)，返回 93,571,096 行、748,963,075 个值。比写入多 14 行：额外取 12 个 Via 和 2 个 SpecialNet 的名字以恢复交付顺序。[逐条查询延迟](results/ispd19-test10-layers/paired/operators.tsv)去重后合计 **50.78 s**；其中 Segment 19.68 s、Point 21.66 s，两者占 **81.40%**。这是独立重放，不计入整库读的阶段加总。

<a id="sec-2-5" name="sec-2-5"></a>

### 2.5 DuckDB 块内取值对照

**结论：** DuckDB 块内取值时，保持逐行遍历、改用列向量的加速比为 10.19×，只改遍历顺序为 1.10×。

在 cherry15 按 [M5](timing-methods.md#m5) 对[同一批 DataChunk](sb12_chunk/check.cpp#L197) 轮换四种读法，只计字段提取与校验，不计 SQL、Fetch、Shadow 和 iDB 组装。[三轮](results/ispd19-test10-layers/paired/chunk-read.txt)每轮 45,707 个结果块，均为平坦向量，四种读法的字段摘要一致。

| 取值接口 | 遍历顺序 | 取值中位数 | 每值均摊 | 相对逐行标量加速 |
|---|---|---:|---:|---:|
| 逐格 `GetValue` | 逐行 | 72.03 s | 96.17 ns | 1.00× |
| 逐格 `GetValue` | 逐列 | 65.55 s | 87.51 ns | 1.10× |
| 直接读取列向量 | 逐行 | 7.07 s | 9.44 ns | 10.19× |
| 直接读取列向量 | 逐列 | **3.92 s** | **5.23 ns** | **18.41×** |

加速比逐轮计算后取中位数，**不是完整 `edadb_read` 的加速比**。

<a id="sec-3" name="sec-3"></a>

## 3 写入

**结论：** 两库最耗时的阶段都是写对象，但提交占 DuckDB 与 SQLite 完整写入耗时差额的 58.10%。

原生 `def_save` 写出 DEF 用时 **28.42 s**，没有追加显式 `fsync`。数据库 `edadb_write` 从[开新库、建表](../../idb/edadb_idb_init.cpp#L143)计至[提交设计事务](../../../manager/builder/def_builder/def_write_edadb.cpp#L140)并返回。不计准备 iDB 的 DEF 导入和进程退出时关库。两者比较的是命令耗时，不是同等持久性下的磁盘吞吐量。

| 写入阶段 [M2](timing-methods.md#m2) | SQLite | DuckDB Appender v2，1 线程 |
|---|---:|---:|
| 1. 开库与配置 | 0.20 ms（<0.01%） | 69.77 ms（0.01%） |
| 2. 建表、创建约束并提交 | 89.46 ms（0.02%） | 66.82 ms（0.01%） |
| 3. 开始设计事务 | 0.012 ms（<0.01%） | 0.176 ms（<0.01%） |
| **4. 15 类对象转换、写入和尾批刷新** | **494.13 s（95.50%）** | **590.74 s（77.99%）** |
| **5. 提交设计事务** | **23.31 s（4.48%）** | **167.52 s（22.00%）** |
| **完整写** [M1](timing-methods.md#m1) | **518.23 s（100%）** | **760.21 s（100%）** |

- **对比文本**：只看第 4 步，不计开库、建表和最终提交，SQLite、DuckDB 仍分别是完整 `def_save` 的 **17.21×、20.98×**。仅缩短提交时间无法追平文本。
- **两库对比**：五台均为 DuckDB 较慢。逐机相减再取中位数，完整写多 **239.09 s**，其中对象写入多 **96.61 s（占差额 41.89%）**、提交多 **143.33 s（58.10%）**。DuckDB 的文件更小，但写入并不更快。

<a id="sec-3-1" name="sec-3-1"></a>

### 3.1 按对象拆分写入时间

**结论：** DuckDB 比 SQLite 写普通 Net 多用 97.41 s，写 Instance 反而少用 0.85 s。

| 写入对象（含子表） [M2](timing-methods.md#m2) | SQLite | DuckDB |
|---|---:|---:|
| **普通 Net** | **489.99 s（94.70%）** | **587.40 s（77.55%）** |
| Instance | 4.12 s（0.79%） | 3.25 s（0.43%） |
| 其余 13 类合计 | 75.83 ms（0.01%） | 113.70 ms（0.02%） |

<a id="sec-3-2" name="sec-3-2"></a>

### 3.2 写入操作拆分

**结论：** 单次诊断中，SQLite 的 `step` 占完整写入时间的 78.28%，DuckDB 的非空 `Flush` 占 67.85%。

[cherry14 独立诊断](results/ispd19-test10-layers/paired/diagnostic.tsv)完整写：SQLite **650.32 s**，DuckDB **900.80 s**。按操作拆分第 4 步，不与按对象计时相加。非空 `Flush` 直接计时 [M7](timing-methods.md#m7)，其余按采样比例估计 [M6](timing-methods.md#m6)。

| 写入操作 | SQLite | DuckDB |
|---|---:|---:|
| iEDA adapter 生成 Shadow 等 | 24.43 s（3.76%） | 25.29 s（2.81%） |
| EDADB core 遍历、组织父子键等 | 26.57 s（4.09%） | 21.91 s（2.43%） |
| 绑定字段 / 追加字段及行首尾操作 | 44.51 s（6.84%） | 50.70 s（5.63%） |
| **SQLite 逐行 step / DuckDB 非空 Flush** | **509.07 s（78.28%）** | **611.17 s（67.85%）** |
| 清理绑定、重置与释放语句 | 16.88 s（2.60%） | — |

两库均写入 93,571,082 行、748,963,061 个值。字段传入分摊 **59.4 / 67.7 ns 每值**（SQLite / DuckDB）。SQLite 执行 93,571,082 次 `step`，均摊 **5.44 µs/行**；DuckDB 非空刷新 272,102 次，均摊 **6.53 µs/行**。调用次数减少并不代表插入、维护索引与检查约束的工作消失。

**为什么 Appender 已批写，仍有 27 万次非空刷新？** [Appender v2](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L81) 的 2,048 行是同组所有表的合计，不是每表各攒 2,048 行。达到阈值或整组结束时，EDADB 按父表到子表的顺序[逐表调用 `Flush`](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L59)，一次触发可能产生多次非空刷新。它把行交给 DuckDB，不是提交事务。

| 普通网相关表 | 非空刷新次数 | 平均行数／次 | 刷新总耗时 | 分摊耗时／行 |
|---|---:|---:|---:|---:|
| Net 根表 | 45,171 | 20 | 39.28 s | 43.88 µs |
| Wire | 45,180 | 20 | 36.89 s | 41.21 µs |
| Segment | 45,238 | 670 | 193.92 s | 6.40 µs |
| Point | 45,238 | 972 | 204.46 s | 4.65 µs |
| ViaRef | 45,217 | 279 | 88.18 s | 6.99 µs |

按相同 PK/FK 映射的[各表行数](results/ispd19-test10-layers/sqlite-tables.tsv)和 [DuckDB 非空刷新计时](results/ispd19-test10-layers/paired/diagnostic.tsv)计算。**Point 和 Segment 占非空刷新耗时的 65.18%；Net 和 Wire 平均每次只写约 20 行，每行分摊开销更高。** 各表的列和约束不同，不能据此推算增大批次的收益。45,071 次空刷新合计仅 11.83 ms。

<a id="sec-3-3" name="sec-3-3"></a>

### 3.3 提交与文件同步

**结论：** 即使把整个写进程的同步时间都算在提交内，也只能解释 DuckDB 提交耗时的 11.80%。

在 cherry14 的单次诊断中，非空刷新与设计 `COMMIT` 共占完整写的 **88.60%**。其中提交用时 **186.95 s（20.75%）**，按 [M8](timing-methods.md#m8) 跟踪[整个写进程的 5 次同步](results/ispd19-test10-layers/paired/diagnostic.tsv#L123)合计 22.05 s。SQLite 提交 28.73 s，[全进程同步](results/ispd19-test10-layers/paired/diagnostic.tsv#L175) 28.92 s，二者计时范围不同。没有单独测量编码和索引维护，不能确定其各自占比。

## 4 复现

- 五台正式节点的临时目录均为 `/tmp/test10-pairs.HMlOXEU8-fleet`。输入在 `input/`；原生输出 `input/1/native.def`，数据库 `input/1/sqlite.db`、`input/1/duckdb.db`，重开导出 `input/1/{sqlite,duckdb}.def`。归档不含大文件，见[运行文件指纹](results/ispd19-test10-layers/paired/manifest.sha256)。
- [Tcl](physical_roundtrip.tcl#L8) 通过 `tech_lef_init` 一次加载合并 LEF，读到 18 层和 71 个单元 master，不再单独加载 `cells.lef`。iEDA 提示未处理 `LEF58_CORNERSPACING`；本实验验证设计读写，不验证工艺规则完整性。
- 使用参赛输出 `test10/def/15.t10.def`，不要用输入包中没有普通网布线的 `ispd19_test10.input.def`。

**只复算归档**（无需数据库）：从仓库根用 Python 3.10+ 运行：

```bash
bench=src/database/edadb/test/core_relational
python3 "$bench/report_test10_layers.py" "$bench/results/ispd19-test10-layers/paired"
```

**重跑一台机器的一组对照**：下例使用 cherry13 的原包和二进制路径；换机需先复制同版本文件，确认 `libduckdb.so` 可加载，并为每个进程启动时预留至少 32 GiB 可用磁盘。五台各用新目录，cherry09、11 将数据库执行顺序反转：

```bash
set -euo pipefail
bench=src/database/edadb/test/core_relational
src="$HOME/cs/arch/eda/data/corpus-20261203/raw/10_references/20_benchmarks/lef-def/ispd-2019-initial-detailed-routing"
node="$(mktemp -d /tmp/ispd19-test10.XXXXXXXX)/$(hostname -s)"
run="$node/input"
mkdir -p "$run"
hostname -s > "$node/machine.txt"
tar -xOzf "$src/ispd19_test10/ispd19_test10.tgz" ispd19_test10/ispd19_test10.input.lef > "$run/tech.lef"
tar -xOzf "$src/top-team-routed-outputs/test10/test10.tgz" test10/def/15.t10.def > "$run/15.t10.def"
export SQLITE_BIN=/tmp/sb12-perf-20261210/sqlite/iEDA DUCKDB_BIN=/tmp/sb12-perf-20261210/duckdb/iEDA
case "$(hostname -s)" in
  cherry09|cherry11) export TEST10_DUCKDB_FIRST=1 ;;
  *) export TEST10_DUCKDB_FIRST=0 ;;
esac
status=0
python3 -u "$bench/run_test10_layers.py" "$run" --last 1 2>&1 | tee "$node/test.log" || status=$?
echo "$status" > "$node/test.exit"
test "$status" -eq 0
echo "$node"
cat "$run/summary.md"
```

**合并五台结果**：将每台 `$node` 下的 `machine.txt`、`test.{log,exit}`、`input/{inputs.sha256,stages.tsv}` 和 `input/1/*.{log,time}` 按原层级收集到 `$raw/<主机名>/`。不需要复制 DEF 或数据库。[合并脚本](merge_test10_layers.py)核对主机、输入与二进制指纹、执行顺序、退出状态、计时和 DEF 校验记录。轮次是同机配对编号，不是单机重复五次。

```bash
bench=src/database/edadb/test/core_relational
raw=/path/to/collected
out=$(mktemp -d)/paired
python3 "$bench/merge_test10_layers.py" "$out" "$raw"/cherry{05,09,10,11,12}
python3 "$bench/report_test10_layers.py" "$out"
```

完整归档还使用独立诊断目录，在合并命令末尾追加 `--split "$raw"/cherry{04,07,08} --probe "$raw/cherry14" --replay "$raw/cherry15"`。分别对应三组读拆分与取值、单组接口采样、SQL 与 DataChunk 重放，不计入主表。
