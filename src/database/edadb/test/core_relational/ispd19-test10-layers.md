# ISPD 2019 test10：原生 DEF、SQLite 与 DuckDB 的整库读写

<a id="experiment-setup" name="experiment-setup"></a>

## 实验设置：历史多机与本次单机复测（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

[ISPD 2019 test10](https://www.ispd.cc/contests/19/) 是 32 nm 四核设计，含 16 个存储块、9 层布线金属。输入采用 Dr. CU 提交的初始详细布线结果 `15.t10.def`（**1.81 GB**），不是竞赛的未布线输入，也不代表已通过 DRC 签核。与 [Superblue12](superblue12-layers.md) 不同，**895,253 条普通网中有 895,075 条带布线（99.98%）**，每条已布线网平均约 34 个线段（Segment）。因此本次不仅测连接关系，还测布线几何数据的读写。

**复测目的**：用同批构建产物、同轮数据库，判断差距来自数据库取值、对象恢复还是 iEDA 后处理。历史五组来自不同主机，本次是同机五轮。两批都使用同一设计、PK/FK 关系表、Ordered Scan 读取和 DuckDB Appender v2 写入。

| 配置 | [历史五组](results/ispd19-test10-layers/paired/hosts.tsv) | [本次五轮](results/ispd19-test10-layers/clean-paired/experiment.txt) | 为什么这样设置 |
|:---|:---|:---|:---|
| 主机与轮次 | cherry05、09、10、11、12 各一轮 | cherry13，Xeon E5-2650 v3、ext4，[固定逻辑 CPU 2](run_sb12_paired.py#L38) 串行五轮 | 减少跨机、跨核差异；不代表独占 CPU |
| 版本与构建 | [历史基线](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/ispd19-test10-layers.md)，沿用 SB12 Release，core `95e5083` | iEDA `cad270f63d` / EDADB `073deb71e2`；GCC 10，[分后端全新编译](build_sb12_clean.sh) Release | 各诊断版复用本批对应后端的库和编译参数 |
| 并行度与缓存 | DuckDB 单线程，不主动清缓存 | DuckDB 1.5.6 单线程，不主动清缓存；[轮换两库先后顺序](run_sb12_paired.py#L33) | 不把数据库线程数差异当成后端差异 |
| 计时 | M1、M2 测正式读写，另跑多机诊断 | M1、M2 测正式读写；[M9](timing-methods.md#m9) 在同轮新库上做读取对照 | M3 分段和 M4 重放用于诊断，不把历史 M5–M8 的结果并入本次 |

[加载顺序](physical_roundtrip.tcl#L8)：每个进程先加载合并了工艺与单元的 `tech.lef`，无需再读 `cells.lef`。接着用 `def_init` 读取布线 DEF，或用 `edadb_read` 打开同轮新库。LEF 加载时间不计入读写。

<details>
<summary>输入来源与规模：为什么 test10 重点看普通网的布线？</summary>

| 设计特征 | [实际文件统计](results/ispd19-test10-layers/def-counts.txt) |
|---|---|
| 输入文件 | [合并工艺与单元 LEF](https://www.ispd.cc/contests/19/benchmarks/ispd19_test10.tgz) 326.01 kB；[布线后 DEF](https://drive.google.com/file/d/1DJfvEa3clBh-fQxO2vasjzk-tljPyxIK/view?usp=sharing) 1.81 GB |
| 实例与引脚 | 899,404 个实例，3,221 个顶层引脚 |
| 普通网 | 30,315,719 个 Segment，含 4,047,247 个矩形（RECT）；12,617,530 个过孔引用 |
| 特殊网 | 2 条，合计 4,008 个 Segment |

一条普通网（Net）可以有多条 Wire，每条 Wire 包含多个 Segment，Segment 再关联坐标点（Point）和过孔引用（ViaRef）。[历史 SQLite 库的 41 张表](results/ispd19-test10-layers/sqlite-tables.tsv)中，普通网布线子表占全库行数的 **93.83%**、字段数的 **94.50%**。这是数据规模，不是耗时占比。[三个设计的特征与来源](datasets.md)

| 普通 Net 的布线子表 | 行数 | 每行列数 | 字段值数（含外键和 NULL） |
|---|---:|---:|---:|
| Wire | 895,075 | 5 | 4,475,375 |
| Segment | 30,315,719 | 12 | 363,788,628 |
| Point | 43,966,661 | 6 | 263,799,966 |
| ViaRef | 12,617,530 | 6 | 75,705,180 |
| VirtualPoint 下标 | 0 | 5 | 0 |
| **布线子表合计** | **87,794,985** | — | **707,769,149** |
| 全库（含上述子表） | 93,571,082 | — | 748,963,061 |

</details>

| 完整命令，读 / 写（秒） | [历史五机中位数](results/ispd19-test10-layers/paired/stages.tsv) | [本次单机五轮中位数](results/ispd19-test10-layers/clean-paired/original.tsv) |
|:---|---:|---:|
| 原生 DEF | 111.356 / 28.419 | 113.874 / 30.209 |
| SQLite | 229.370 / 518.228 | 228.377 / 530.134 |
| DuckDB | 247.989 / 760.208 | 252.312 / 753.926 |

**两批导出的 DEF 哈希一致，读写排名相同。** 主机和构建条件同时变化，不能把时间差归因于某项优化。下文只分析本次单机五轮，不跨批配对。

<a id="sec-1" name="sec-1"></a>

## 1 数据集与原生 iEDA 对照（[M1](timing-methods.md#m1)）

**同一设计的完整读写。** 以同轮原生 DEF 的对应操作为分母，读／文本、写／文本越小越快。原生文本读取输入 DEF；两库读取同轮新库，读后导出的 DEF 只用于校验。

<a id="sec-1-2" name="sec-1-2"></a>

| 完整命令 | 读取（秒） | 读／文本 | 写入（秒） | 写／文本 | 输出大小（GB） |
|:---|---:|---:|---:|---:|---:|
| 原生 iEDA DEF | **113.874** | 1.00× | **30.209** | 1.00× | 1.61 |
| SQLite | 228.377 | 2.00× | 530.134 | 18.00× | 6.64 |
| DuckDB | 252.312 | 2.20× | 753.926 | 25.20× | 3.49 |

**原生 DEF 读写都最快。DuckDB 五轮读写都比 SQLite 慢，但差距出现在不同步骤。**

- **[读](#sec-2-1)**：DuckDB 多用 **24.274 s**，其中 **95.2%** 的差距在普通 Net。诊断版[只改实例引脚引用的三列取值](#sec-2-6-2)，完整读取耗时仅降低 **0.47%**。
- **[写](#sec-3-2)**：DuckDB 多用 **218.832 s**。两库各自最耗时的都是写 Net，但两库之间的差距以提交设计事务最大，占 **60.3%**。

[M1](timing-methods.md#m1) 在 [Tcl](physical_roundtrip.tcl#L1) 调用命令前后各取一次时间。[原始样本](results/ispd19-test10-layers/clean-paired/original.tsv)取 `native` 的 `def_init` / `def_save`，以及两库的 `edadb_read` / `edadb_write`。写库前导入 DEF、读库后导出校验、进程退出时关库均不计入。数据库写入计建表和事务提交，文本不额外 `fsync`，因此写入比不是同等持久性下的磁盘速度比。

**读表**：时间单位为秒，保留全部五轮，取中位数。差值、耗时比、占比均先逐轮计算再取中位数，不能用表中两个中位数直接相减或相除。差距占比 = 同轮该阶段耗时差 ÷ 同轮完整命令耗时差，均为 DuckDB − SQLite。

<details>
<summary>输出大小与进程峰值内存</summary>

输出按十进制 GB 保留两位小数。DuckDB 五轮为 3,492.56–3,493.87 MB，显示为 3.49 GB，不表示字节数完全相同。峰值 RSS 取自 `/usr/bin/time -v`，含准备与校验，不是命令单独增加的内存。

| 进程峰值 RSS（GiB） | 读 | 写 |
|:---|---:|---:|
| 原生 iEDA DEF | 16.36 | 与读同进程 |
| SQLite Ordered | 16.42 | 16.37 |
| DuckDB Ordered + Appender v2 | 19.68 | 20.86 |

</details>

<a id="sec-2" name="sec-2"></a>

## 2 读取：先定位时间花在哪，再验证怎样提速（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)、[M9](timing-methods.md#m9)）

[完整读取](../../../manager/builder/builder.cpp#L345)的顺序是：准备设计 → **adapter 开库、读表并恢复 iDB 对象** → iEDA 处理网络、总线并输出统计 → 返回。adapter 是 iEDA 与 EDADB 之间的转换代码；[`Session`](../../idb/edadb_stage_timing.h#L44) 计的是 [`createDbFromEdadb()`](../../../manager/builder/def_builder/def_read_edadb.cpp#L137) 整段，包含数据库调用，不是纯转换时间。

**先看原版，再看诊断。** [§2.1](#sec-2-1) 用 M2 拆开 M1 的整条命令。为解释耗时，[§2.2](#sec-2-2) 在诊断版 R5 中单独计后处理，[§2.3](#sec-2-3) 再用 M3 拆开对象恢复。接着按 M9 做三组对照：[R 找到差距出现在哪一步](#sec-2-4) → [D 单独测 SQL 和取值](#sec-2-5) → [N 只改引脚引用，再回到完整命令验证](#sec-2-6)。[§2.7](#sec-2-7) 核对诊断版与原版。

<a id="sec-2-1" name="sec-2-1"></a>

### 2.1 原版完整读取：Net 和 Instance 占多少（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

**完整读取 = adapter 内 + adapter 外。** [§1 原版的 `read_ns`](results/ispd19-test10-layers/clean-paired/original.tsv) 就是[分段表](results/ispd19-test10-layers/clean-paired/stages.tsv)中同轮、同后端 `mode=read` 的 `total_ns`。[M1](timing-methods.md#m1) 计整条命令，[M2](timing-methods.md#m2) 在同一进程里计 `Session` 和各类对象。以下两表都以该次完整读取为分母。

| 原版计时项 | 计时范围 | SQLite | DuckDB |
|:---|:---|---:|---:|
| 完整读取 | `edadb_read` 从调用到返回 | 228.377 | 252.312 |
| **adapter 内** | 开库、恢复 15 类对象及函数内其余操作 | **219.851（96.3%）** | **243.653（96.6%）** |
| adapter 外 | 完整读取减去 adapter 内耗时，含准备和后处理 | 8.520（3.7%） | 8.655（3.4%） |

**adapter 内做了什么？** M2 分别计初始化和 15 个读取函数。普通 Net 和 Instance 是其中两项，不能再加到 15 类合计上。

| adapter 内计时项 | 做了什么 | SQLite | DuckDB |
|:---|:---|---:|---:|
| 1. 初始化 | 打开已有库、配置连接并准备表映射，不建表 | &lt;0.001（&lt;0.1%） | 0.051（&lt;0.1%） |
| 2. 恢复 15 类对象 | [逐类调用读取函数](../../../manager/builder/def_builder/def_read_edadb.cpp#L207)，含以下三行 | 219.850（96.3%） | 243.602（96.5%） |
| 其中：普通 Net | 恢复网、连接已有引脚、重建布线及坐标点 | **202.368（88.7%）** | **224.732（89.3%）** |
| 其中：Instance | 按 LEF 单元定义创建实例，恢复属性 | 15.188（6.7%） | 16.440（6.4%） |
| 其中：其余 13 类 | 布局行、顶层引脚、特殊网等 | 2.032（0.9%） | 2.047（0.8%） |
| 3. 函数内其余 | `Session` 减去初始化和 15 类合计 | &lt;0.001 | &lt;0.001 |

**两库约九成读时间都用在普通 Net。** Net 和 Instance 合计占 15 类恢复时间的 **99.1%（SQLite）、99.2%（DuckDB）**。 DuckDB 比 SQLite 多用的 24.274 s 中，普通 Net 相差 **22.648 s**，Instance 相差 **1.304 s**，adapter 外仅相差 **0.134 s**。下面先核对后处理，再拆开普通 Net 的读取。

<a id="sec-2-5-3" name="sec-2-5-3"></a>
<a id="sec-2-2" name="sec-2-2"></a>

### 2.2 adapter 外的约 8.5 秒花在哪里（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)、[M9](timing-methods.md#m9-post)）

**R5 是完整执行读取流程的诊断版，不是第 5 轮。** §2.1 只能用 M1 减去 M2，得到 adapter 外的 8.520 s 和 8.655 s。要知道这段时间在做什么，M9 另起进程读取同轮的库，在 adapter 返回后给[三个函数分别计时](build_sb12_probe.py#L472)。两次运行的时间范围对应，但不能互相扣减。

**先看整条命令。** 在 [`commands.tsv`](results/ispd19-test10-layers/clean-paired/commands.tsv) 中选 `case=r5`。本节百分比以本后端 R5 完整读取为分母。

| R5 计时项 | 计时范围 | SQLite | DuckDB |
|:---|:---|---:|---:|
| 完整读取 | M1：`edadb_read` 从调用到返回，记为 `total_ns` | 233.478 | 253.330 |
| **adapter 内** | M2：`createDbFromEdadb()` 从进入到返回，记为 `command_ns` | **225.107（96.4%）** | **244.719（96.6%）** |
| **adapter 外** | 同一次运行的 `total_ns − command_ns` | **8.478（3.6%）** | **8.613（3.4%）** |

**adapter 内：从关系表恢复 iDB 对象。** 下表和 §2.1 的计时范围相同，但取自 R5。下一节只拆其中的 Net 和 Instance。

| R5 adapter 内 | 计时范围 | SQLite | DuckDB |
|:---|:---|---:|---:|
| 开库及初始化 | 设置 iDB 服务、开库及表映射（`init_ns`） | &lt;0.001 | 0.050 |
| 读取与对象恢复 | 15 类读取函数合计（`roots_ns`），含下面三行 | **225.106** | **244.668** |
| 其中：普通 Net | 整个 `readIdbNet()`，含引脚引用和布线 | 207.763 | 226.461 |
| 其中：Instance | 整个 `readIdbInstance()`，含创建实例并加入设计 | 15.214 | 16.152 |
| 其中：其余 13 类 | 15 类合计减去 Net 和 Instance | 2.041 | 2.055 |
| 函数内其余 | `command_ns − init_ns − roots_ns` | &lt;0.001 | &lt;0.001 |

**adapter 外：在已恢复的对象上做什么？** 前三行是 M9 在同一次 R5 中直接测得的时间，不另查数据库。

| R5 adapter 外 | 计时范围 | SQLite | DuckDB |
|:---|:---|---:|---:|
| [`buildNet()`](../../../manager/builder/buildNet.cpp#L44) | 检查引脚并计算网和引脚的坐标 | 7.285（3.1%） | 7.393（2.9%） |
| [`buildBus()`](../../../manager/builder/buildBus.cpp#L20) | 根据网名和引脚名组织总线 | 1.129（0.5%） | 1.152（0.5%） |
| [`log()`](../../../manager/builder/builder.cpp#L55) | 统计并输出设计信息 | 0.063（&lt;0.1%） | 0.067（&lt;0.1%） |
| **三步后处理合计** | 同轮先加三次直接计时 | **8.478（3.6%）** | **8.613（3.4%）** |
| 其余 | adapter 外减去三步合计，含前置准备与返回 | &lt;0.001 | &lt;0.001 |

**约 8.5 秒几乎全是后处理，其中约 86% 用在 `buildNet()`。** [文本读入](../../../manager/builder/builder.cpp#L126)和[数据库读入](../../../manager/builder/builder.cpp#L374)都执行这三步，不是数据库独有的代价。

<details>
<summary>如何逐轮核对？以 SQLite 第 1 轮为例</summary>

- [原版](results/ispd19-test10-layers/clean-paired/stages.tsv#L2)：完整命令 227.194307 s − adapter 内 218.674204 s ≈ **8.520103 s**。
- [R5](results/ispd19-test10-layers/clean-paired/commands.tsv#L14)：完整命令 233.477658 s − adapter 内 225.106607 s ≈ **8.371051 s**。后处理三步实测合计 8.370964 s，还剩约 87 µs。
- **另一种核对**：整库 R4 恢复完对象就返回，五轮中位数为 SQLite 222.199 s、DuckDB 245.768 s。逐轮算 R5 − R4 再取中位数，得到 **+11.938 s、+8.278 s**。这是两个进程的差，包含前面恢复对象的波动，不能代替三次直接计时。

</details>

<a id="sec-2-3" name="sec-2-3"></a>

### 2.3 对象恢复内部：取数、排序还是创建对象（[M3](timing-methods.md#m3)、[M9](timing-methods.md#m9-stops)）

**这里拆的是 [§2.2](#sec-2-2) 中 R5 的 Net 和 Instance 两行。** [M3](timing-methods.md#m3) 在创建游标前、读完、排完序和恢复完成时各读一次单调时钟。先读表并存入临时 C++ 对象（Shadow），再按 `_order_sd` 恢复根对象顺序，最后用 `fromShadow()` 创建并关联 iDB 对象。

[单类样本](results/ispd19-test10-layers/clean-paired/families.tsv)选 `case=r5`，`window_ns = load_ns + sort_ns + restore_ns`。例如 SQLite 的 Net 整个函数为 207.763 s，三段合计 207.761 s，后者不含三段外的准备和清理。百分比以本行三段合计为分母。

| 后端与对象 | 三段合计 | 读取并保存 Shadow | 排序 | 恢复 iDB 对象 |
|:---|---:|---:|---:|---:|
| SQLite · Net | 207.761 | **182.691（87.9%）** | 0.094（&lt;0.1%） | 24.990（12.0%） |
| DuckDB · Net | 226.458 | **197.552（87.2%）** | 0.091（&lt;0.1%） | 28.806（12.7%） |
| SQLite · Instance | 15.211 | 3.005（19.8%） | 0.096（0.6%） | **12.101（79.6%）** |
| DuckDB · Instance | 16.149 | 2.803（17.4%） | 0.099（0.6%） | **13.246（82.0%）** |

**Net 主要耗在取数和暂存，Instance 主要耗在创建 iDB 对象。** Net 根对象排序不到 0.1%，不代表数据库执行 `ORDER BY` 也只占这么多。后者包含在第一段。

<a id="sec-2-5-2" name="sec-2-5-2"></a>
<a id="sec-2-4" name="sec-2-4"></a>

### 2.4 在 iEDA 中逐步恢复对象：差距从哪一步出现（[M9](timing-methods.md#m9-stops) · R 组）

**§2.3 已知 Net 的第一段最慢，但还不知道差距是遍历时就有，还是取字段时才出现。** [M9 的 R 组](timing-methods.md#m9-stops)在源码副本里用 `if constexpr` 选择停止点。每版都遍历目标类的全部记录，计[该类开始读取到停止点的 `window_ns`](results/ispd19-test10-layers/clean-paired/families.tsv)。括号为同轮相邻版本之差（秒），各行不能相加。

| 单类停止点 | Net · SQLite | Net · DuckDB | Instance · SQLite | Instance · DuckDB |
|:---|---:|---:|---:|---:|
| R0 遍历、计数；Net 还匹配父子键 | 136.744 | 125.130 | 1.839 | 0.711 |
| R1 取全部映射字段，填好 Shadow 后逐个释放 | **177.239（+39.398）** | **195.909（+71.148）** | 2.891（+1.065） | 2.633（+1.922） |
| R2 保留全部 Shadow，不再逐个释放 | 181.036（+4.008） | 193.399（-3.071） | 3.012（+0.135） | 2.797（+0.174） |
| R3 按原顺序排序 | 180.145（-0.878） | 193.720（+1.891） | 3.103（+0.092） | 2.892（+0.098） |
| R4 恢复 iDB 对象并释放 Shadow | 204.955（+25.853） | 227.559（+33.425） | 15.145（+12.028） | 16.086（+13.226） |

**普通 Net 在 R0 是 DuckDB 更快，到 R1 变为 SQLite 更快。** test10 的 R0 仍要按网名匹配 Wire，继续按父键匹配 Segment、Point 和 ViaRef。R1 再取全部映射字段，构造并释放子列表，DuckDB 增加 **71.148 s**，SQLite 增加 **39.398 s**。这不是纯取值时间，下一节用独立程序只测查询和取值。

R2 同时改变了对象保留方式和释放时机。R3 − R2 是不同进程的差，SQLite 出现负数不代表排序节省时间；排序本身看 [§2.3 的直接计时](#sec-2-3)。R4 在这里仅计单类，[§2.2](#sec-2-2) 的整库 R4 计同一进程的完整命令。

<a id="sec-2-5-1" name="sec-2-5-1"></a>
<a id="sec-2-5" name="sec-2-5"></a>

### 2.5 不建对象，单独测 SQL 查询和取值（[M4](timing-methods.md#m4)、[M9](timing-methods.md#m9-db) · D 组）

**[M4](timing-methods.md#m4) 定义计时范围，[M9 的 D 组](timing-methods.md#m9-db) 改变每行结果取到哪一步。** [独立 C++ 程序](sb12_db_read.cpp#L278)开库后开始计时，逐条重放同后端诊断版的 36 条 SELECT（[SQLite](results/ispd19-test10-layers/clean-paired/sql/1-sqlite.sql) · [DuckDB](results/ispd19-test10-layers/clean-paired/sql/1-duckdb.sql)），全部处理完后停表。取[整组 `read_s`](results/ispd19-test10-layers/clean-paired/db.tsv)，不匹配父子记录，不生成 Shadow。括号为同轮相邻版本之差（秒），`vector` 与 D4 比。

| 独立程序停止点 | SQLite | DuckDB |
|:---|---:|---:|
| D0 `prepare`：只准备语句，不执行 | 0.001 | 0.015 |
| D1 `cursor`：取完行或结果块，只数行 | 82.060（+82.058） | 52.719（+52.704） |
| D2 `nulls`：逐格判空 | 99.890（+17.839） | 92.995（+40.516） |
| D3 `borrowed`：取值，借用文本 | 118.909（+18.901） | 98.535（+6.078） |
| D4 `scalar`：逐格取值，文本复制为 `std::string` | 120.204（+1.295） | 122.179（+24.025） |
| 另测 `vector`：按块逐列取全部字段 | — | 54.694（-67.810） |

**DuckDB 取完结果更快，逐格取值后优势消失。** 从 D1 到 D4，DuckDB 增加 **69.676 s**，SQLite 增加 **38.058 s**。DuckDB 在 D2 就逐格构造 `Value` 判空，D4 还要复制文本。这与 §2.4 中 Net 的变化方向一致，但 R 组交织推进父子游标，D 组逐条读完，**不能用 R − D 计算 ORM 独占时间**。

**哪些查询最耗时？** 下表取[同轮单条 SQL 耗时](results/ispd19-test10-layers/clean-paired/sql.tsv)，已包含在上表对应列中。列向量版也保留相同的 SQL 和排序要求。

| 普通 Net 子表（查询号） | 返回行数 | SQLite D4 | DuckDB D4 | DuckDB vector |
|:---|---:|---:|---:|---:|
| 实例引脚引用（31） | 3,954,278 | 5.118 | 4.901 | 1.873 |
| Wire（32） | 895,075 | 1.476 | 0.866 | 0.300 |
| **Segment（33）** | 30,315,719 | **32.060** | **50.974** | **21.483** |
| ViaRef（34） | 12,617,530 | 19.484 | 15.377 | 6.941 |
| **Point（36）** | 43,966,661 | **57.763** | **46.429** | **22.985** |

**Segment 与 Point 两条查询合计占 D4 的 74.7%（SQLite）和 79.9%（DuckDB）。** 相比之下，实例引脚引用只占 DuckDB D4 的 **4.0%**。这些比例的分母是独立 SQL 重放，不是 `edadb_read`。

<details>
<summary>取一个字段平均增加多少时间？是否计入摘要校验？</summary>

36 条查询共返回 **93,571,096 行、748,963,075 个字段**（含 NULL）。部分根表为恢复交付顺序另查一次，所以比[物理表行数](results/ispd19-test10-layers/sqlite-tables.tsv)多 14 行。同轮取完字段的时间减去 D1，再除以结果字段数，最后取五轮中位数。

| 方式 | 只数行（秒） | 取完字段（秒） | 同轮增量（秒） | 增量（ns/值） |
|:---|---:|---:|---:|---:|
| SQLite 逐格 | 82.060 | 120.204 | 38.058 | 50.81 |
| DuckDB 逐格 | 52.719 | 122.179 | 69.676 | 93.03 |
| DuckDB 逐列 | 52.719 | 54.694 | 1.976 | 2.64 |

这是判空、取值、转换等操作的平均增量，不是单次接口延迟。性能版不算字段摘要；[校验版](results/ispd19-test10-layers/clean-paired/db-verify.tsv)另跑 D3、D4 和向量版。含摘要的 D4 为 SQLite 121.755 s（+1.562 s）、DuckDB 123.995 s（+1.816 s），不计入上表。

</details>

<a id="sec-2-6" name="sec-2-6"></a>

### 2.6 回到普通网：只改实例引脚引用（[M9](timing-methods.md#m9-pins) · N 组）

**独立 SQL 里取列更快，回到 iEDA 还能快多少？** 沿用 [SB12 的 N 组](superblue12-layers.md#sec-2-6)，只改 **3,954,278 条实例引脚引用**的处理。例如 `U1/A` 表示网络连接实例 `U1` 的引脚 `A`，存的是引用，不是新建一个 Pin。与 SB12 不同，test10 还要读大量布线；N 组不改这些记录。

<a id="sec-2-6-1" name="sec-2-6-1"></a>

#### 2.6.1 读出引用与保存引用分别要多久（[M9](timing-methods.md#m9-pins)）

**N2 就是 §2.4 的 Net R2。** [`family=Net` 的 `load_ns`](results/ispd19-test10-layers/clean-paired/families.tsv) 计所有普通网的读取与暂存，停在排序之前。括号为同轮相邻版本的耗时差（秒）。

| 处理匹配到的每条引用 | SQLite | DuckDB |
|:---|---:|---:|
| N0 匹配网名后只计数 | 180.059 | 190.609 |
| N1 取顺序号、实例名和引脚名，填临时引用后释放 | 180.430（+0.371） | 200.825（+5.170） |
| N2 解码并保留在网的引用列表中 | 181.036（+1.358） | 193.399（-6.786） |

从只计数到保留引用，直接按轮算 **N2 − N0**，SQLite 为 **+0.455 s**，DuckDB 为 **+2.290 s**。不能把相邻两步的中位数相加，也不能把 DuckDB 的负差值解读为列表插入本身节省了时间。

<a id="sec-2-6-2" name="sec-2-6-2"></a>

#### 2.6.2 验证：列向量直读能让完整命令快多少（[M1](timing-methods.md#m1)、[M4](timing-methods.md#m4)、[M9](timing-methods.md#m9-vector)）

第一行用 §2.5 的 M4 计整组 SQL（`db.tsv` 的 `read_s`）；第二行用 M1 计完整 `edadb_read`（`commands.tsv` 的 `total_ns`）。**各行只比较本行的两个版本**，前者不恢复对象，后者要恢复所有对象并做后处理。

| DuckDB 对照 | 逐格取值 | 列向量取值 | 同轮变化（秒） | 降幅 | 更快轮数 |
|:---|---:|---:|---:|---:|---:|
| [独立 SQL](results/ispd19-test10-layers/clean-paired/db.tsv)：全部字段，D4 → vector | 122.179 | 54.694 | -67.810 | 55.48% | 5/5 |
| [完整 iEDA](results/ispd19-test10-layers/clean-paired/commands.tsv)：仅引脚引用三列，R5 → vector | **253.330** | **251.463** | **-1.187** | **0.47%** | **4/5** |

**完整读取只降低 0.47%，不是 55.48%。** 两行各以同轮逐格版为分母。iEDA 只把[第 31 条查询](results/ispd19-test10-layers/clean-paired/sql/1-duckdb.sql#L31)的顺序号、实例名和引脚名改为 `FlatVector` 直读，没有改占时最多的 Segment 和 Point。完整命令的差值范围为 -3.807 至 +2.800 s，尚不能确认稳定提速；也没有测过将全部布线列改为向量读取后的整库表现。

<a id="sec-2-8" name="sec-2-8"></a>
<a id="sec-2-7" name="sec-2-7"></a>

### 2.7 核验：诊断版与原版能否对照（[M1](timing-methods.md#m1)、[M9](timing-methods.md#m9-check)）

**三版都计完整的 `edadb_read`，分别启动 iEDA。** [原版](results/ispd19-test10-layers/clean-paired/original.tsv)是 §2.1 的正式成绩。[`baseline` 和 R5](results/ispd19-test10-layers/clean-paired/commands.tsv) 分别是按诊断流程重编和重链接的无探针版，以及增加分段计时、行数统计和 SQL 记录的完整诊断版。

| 后端 | 原版 | baseline | R5 | R5 − 原版 | 差值范围（秒） |
|:---|---:|---:|---:|---:|---:|
| SQLite | 228.377 | 230.418 | 233.478 | +6.283 | +1.460 至 +15.839 |
| DuckDB | 252.312 | 254.829 | 253.330 | -2.919 | -4.563 至 +2.286 |

SQLite 的 R5 五轮都比原版慢，DuckDB 则有快有慢。**诊断版适合在同一版本内定位时间，不替代原版成绩。** 差值还包含重编、重链接与进程间波动，不是探针本身的计时成本。

<details>
<summary>展开查看五轮完整读取及配对差值（秒）</summary>

| 后端 / 轮次 | 原版 | baseline | R5 | baseline − 原版 | R5 − baseline | R5 − 原版 |
|:---|---:|---:|---:|---:|---:|---:|
| sqlite / 1 | 227.194 | 226.938 | 233.478 | -0.256 | 6.540 | 6.283 |
| sqlite / 2 | 228.038 | 232.280 | 229.497 | 4.242 | -2.782 | 1.460 |
| sqlite / 3 | 230.978 | 229.029 | 242.468 | -1.950 | 13.440 | 11.490 |
| sqlite / 4 | 228.377 | 232.305 | 244.216 | 3.928 | 11.911 | 15.839 |
| sqlite / 5 | 229.106 | 230.418 | 231.478 | 1.311 | 1.060 | 2.371 |
| **sqlite 中位数** | **228.377** | **230.418** | **233.478** | **1.311** | **6.540** | **6.283** |
| duckdb / 1 | 258.639 | 249.146 | 254.076 | -9.493 | 4.929 | -4.563 |
| duckdb / 2 | 252.312 | 254.829 | 249.393 | 2.517 | -5.436 | -2.919 |
| duckdb / 3 | 250.338 | 255.322 | 248.663 | 4.984 | -6.659 | -1.675 |
| duckdb / 4 | 251.044 | 256.664 | 253.330 | 5.620 | -3.334 | 2.286 |
| duckdb / 5 | 259.532 | 253.184 | 256.396 | -6.348 | 3.212 | -3.136 |
| **duckdb 中位数** | **252.312** | **254.829** | **253.330** | **2.517** | **-3.334** | **-2.919** |

[完整读样本](results/ispd19-test10-layers/clean-paired/commands.tsv) · [每步差值、范围和变慢轮数](results/ispd19-test10-layers/clean-paired/summary.tsv)

</details>

<a id="sec-3" name="sec-3"></a>

## 3 写入：区分最耗时的步骤和差距最大的步骤（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

`edadb_write` 先打开新库、建表并提交，再开始设计事务，写完 15 类对象后统一提交。建表提交与设计数据提交是两次不同的操作。

<a id="sec-3-1" name="sec-3-1"></a>

### 3.1 原版完整写入：时间花在哪里（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

**总时间来自 [§1](#sec-1) 的 `edadb_write`。** 同轮、同一后端，M1 的[原版 `write_ns`](results/ispd19-test10-layers/clean-paired/original.tsv) 与[分段表](results/ispd19-test10-layers/clean-paired/stages.tsv)中 `mode=write` 的 `total_ns` 相同。其下的阶段由 M2 在同一进程计时。括号以完整写入为分母，“其中”三行包含在 15 类合计中。

| 写入阶段 | SQLite | DuckDB |
|:---|---:|---:|
| 完整写入 | 530.134 | 753.926 |
| 开库及初始化 | &lt;0.001（&lt;0.1%） | 0.059（&lt;0.1%） |
| 建表事务（含建表提交） | 0.094（&lt;0.1%） | 0.057（&lt;0.1%） |
| 开始设计事务 `BEGIN` | &lt;0.001（&lt;0.1%） | &lt;0.001（&lt;0.1%） |
| 写入 15 类对象 | **508.430（95.1%）** | **596.306（79.1%）** |
| 其中：普通 Net | **504.206（94.3%）** | **592.887（78.6%）** |
| 其中：Instance | 4.222（0.8%） | 3.254（0.4%） |
| 其中：其余 13 类 | 0.076（&lt;0.1%） | 0.113（&lt;0.1%） |
| 提交设计事务 `COMMIT` | 25.445（4.9%） | **157.497（20.9%）** |
| 其余（adapter 内外合计） | &lt;0.001 | &lt;0.001 |

**两库最耗时的都是写普通 Net。** 这一步包括从 iDB 取出网、引脚引用和布线数据并写入各张关系表，不是单次 `INSERT` 或 Appender `Flush` 的耗时。

<a id="sec-3-2" name="sec-3-2"></a>

### 3.2 DuckDB 比 SQLite 多花的时间在哪里（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

**这里分析 [§3.1](#sec-3-1) 中两库的时间差，不是某一步占自身写入的比例。** 对[同轮数据](results/ispd19-test10-layers/clean-paired/stages.tsv)算 DuckDB − SQLite。每一项的占比 = 该阶段的 M2 耗时差 ÷ 同轮 M1 完整写入耗时差，再取五轮中位数。

| 同轮 DuckDB − SQLite | 差值中位数（秒） | 差值范围（秒） | 占完整写入差额 | DuckDB 更慢的轮数 |
|:---|---:|---:|---:|---:|
| 完整写入 | +218.832 | +181.099 至 +237.283 | 100% | 5/5 |
| 写入 15 类对象 | +86.754 | +48.656 至 +107.074 | 39.6% | 5/5 |
| 其中：普通 Net | +87.579 | +49.685 至 +107.958 | 40.0% | 5/5 |
| 提交设计事务 | **+132.059** | **+130.194 至 +132.452** | **60.3%** | **5/5** |

**提交差距最大，而且五轮都在 130–133 s 之间。** 对象写入差距主要来自 Net；DuckDB 写 Instance 反而快 0.968 s，抵消了一部分。M2 只量到提交调用的起止时间，不能把差距直接归因于磁盘同步、编码或索引维护。

<a id="sec-4" name="sec-4"></a>

## 4 结果核验与复算（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)、[M3](timing-methods.md#m3)、[M4](timing-methods.md#m4)、[M9](timing-methods.md#m9)）

- **同轮同库**：两库每轮新建，读取前后[数据库指纹](results/ispd19-test10-layers/clean-paired/databases.tsv)一致。完整读后导出的 DEF 与原生写回一致，不直接与输入 DEF 比字节。
- **查询与计数**：同后端诊断版逐条核对 SELECT 文本和顺序。Instance 提前停止时核对前 12 条，其余核对 36 条。原版和 `baseline` 不打印 SQL。每次 Net 诊断另核对[五类布线子记录数](results/ispd19-test10-layers/clean-paired/commands.tsv)。
- **计时范围**：正式成绩只用 M1/M2。M9 中沿用 M3 分段与 M4 独立重放；R/N 性能版不算字段摘要。不混入历史 M5 块内取值、M6 采样、M7 逐调用计时或 M8 系统调用跟踪。

从仓库根目录核对归档指纹并复算配对结果：

```bash
bench=src/database/edadb/test/core_relational
data=$bench/results/ispd19-test10-layers/clean-paired
(cd "$data" && sha256sum -c inputs.sha256)
M9_DESIGN=test10 python3 -B "$bench/summarize_sb12_stops.py" "$data" | diff -u "$data/summary.tsv" -
```

[数据提取和重跑命令](test10-reproduce.md) · [编译](build_sb12_clean.sh) · [运行与校验](run_sb12_clean.sh)。重跑使用新目录；输出 DEF 比对后删除，每轮数据库核对指纹后删除，不覆盖已有结果。
