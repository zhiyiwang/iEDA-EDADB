# Superblue12：原生 DEF、SQLite 与 DuckDB 的整库读写

<a id="experiment-setup" name="experiment-setup"></a>

## 实验设置：历史五轮与本次复测（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

[Superblue12](datasets.md) 是布局阶段的设计。输入 DEF **155.14 MB**，含 **1,287,037 个实例、1,293,413 条普通网、4,767,082 条实例引脚引用**。普通网有连接关系，但没有布线，因此本次主要考察对象和连接的恢复，不代表布线密集型设计。

**复测目的**：让原版和消融版使用同一批编译产物、同一轮数据库，区分程序改动和测试条件造成的差异。两批都在 [cherry13](results/sb12-layers/paired/experiment.txt) 上用相同的 LEF/DEF 串行跑五轮，不主动清缓存。每轮先加载 `tech.lef`、`cells.lef`，加载时间不计入读写。

| 配置 | [历史五轮](superblue12.md#superblue12-本批实验配置) | [本次复测](run_sb12_clean.sh) | 这样设置的原因 |
|:---|:---|:---|:---|
| iEDA / EDADB | `d398f2cb9` 加 DEF 写出修复 / `95e5083` | `cad270f63d` / `073deb71e2` | 固定源码，便于复现。两个 core 提交只差 `AGENTS.md`，读写算法没变。 |
| Release 构建 | 复用原有静态库，重编 DEF writer 后重链接 | [分后端新建构建目录，禁用编译缓存](build_sb12_clean.sh#L19)，从头编译 | 避免混入旧库；各诊断版复用本批对应后端的库和编译参数。 |
| 链接时优化（LTO） | `-flto=8`，指定 8 个并行任务 | [沿用项目默认](../../../../../CMakeLists.txt#L73) `-flto=auto`，自动选择并行度 | 复现默认构建，不手动指定并行度。这里的 8 不是数据库运行线程数。 |
| 运行时 CPU | 脚本未指定 | [`taskset -c 2`](run_sb12_paired.py#L38) 固定逻辑 CPU 2 | 让各版本在同一逻辑 CPU 上运行，减少跨核迁移；不代表独占该核。 |
| DuckDB 线程 | 1 | [`EDADB_BENCH_DUCKDB_THREADS=1`](physical_roundtrip.sh#L21) | 保持单线程，避免把并行度差异算成后端差异。 |
| 正式计时 | M1 计完整命令，数据库另开 M2 分段 | 同样设置 [`EDADB_STAGE_TIMING=1`](physical_roundtrip.sh#L21)；两批均未开 M6/M7 | 保持计时边界一致，不把采样线程或逐次读钟的开销计入正式成绩。 |

**两批耗时为什么不同？** 全新构建可能改变生成的机器码，绑核改变了进程的调度条件。两项同时变化，没有逐项对照，不能确定各自贡献。原生 DEF 读取也缩短了 **20.7%**，SQLite 和 DuckDB 分别缩短 **20.0%**、**28.1%**。这不是 M6/M7 带来的差异，也不能当作 EDADB 的优化收益。

| 完整命令，读 / 写（秒） | [历史五轮](superblue12-five-rounds-20261210.tsv) | [本次五轮](results/sb12-layers/paired/original.tsv) |
|:---|---:|---:|
| 原生 DEF | 41.591 / 5.851 | 32.975 / 3.976 |
| SQLite | 48.511 / 43.913 | 38.830 / 35.390 |
| DuckDB | 59.448 / 52.506 | 42.738 / 42.554 |

两批导出的 DEF 哈希一致。上表各取五轮中位数，降幅 =（历史中位数 − 本次中位数）÷ 历史中位数，不跨批配对。**下文只分析本次复测。**

<a id="sec-1" name="sec-1"></a>

## 1 同一设计的完整读写（[M1](timing-methods.md#m1)）

两库都用主外键关系表（PK/FK），按有序游标（Ordered Scan）读取，DuckDB 用 Appender v2 批写。耗时比以同轮原生 DEF 的对应操作为分母，越小越快。

| 完整命令 | 读取 | 读／文本 | 写入 | 写／文本 | 输出文件 MB（范围） |
|:---|---:|---:|---:|---:|---:|
| 原生 iEDA DEF | 32.975 | 1.00× | 3.976 | 1.00× | 149.48 |
| SQLite | 38.830 | 1.18× | 35.390 | 8.27× | 450.85 |
| DuckDB | 42.738 | 1.29× | 42.554 | 10.65× | 330.58–331.36 |

[M1 原始样本](results/sb12-layers/paired/original.tsv)计的是 Tcl 命令从调用到返回。文本用 `def_init` / `def_save`，不额外 `fsync`；数据库用 `edadb_read` / `edadb_write`，写入包含新建表和事务提交。不计进程退出、读后导出或重读校验。**写入耗时比反映实际命令，不是同等持久性下的磁盘速度比。**

**三种方式中，原生 DEF 读写都最快。** 对比两个数据库，DuckDB 五轮都比 SQLite 慢，但读和写的差距出现在不同阶段：

- **[读](#sec-2-1)**：DuckDB 多用 **3.894 s**，其中 **88.0%** 的差距出在普通网（Net）和实例（Instance）的读取与恢复。[只改引脚引用的三列取值](#sec-2-6-2)，DuckDB 诊断版的完整读取耗时降低 **6.74%**。
- **[写](#sec-3-2)**：DuckDB 多用 **8.425 s**，其中 **89.5%** 的差距出在数据事务提交。两库各自最耗时的步骤却都是写 Net。

**读表**：时间单位为秒，取五轮中位数，不删轮。先在同一轮求差、求比或计算占比，再取中位数；不能直接用表中两个中位数相减或相除。上面的差距占比 = 同轮该部分耗时差 ÷ 同轮完整命令耗时差（均为 DuckDB − SQLite）。

<a id="sec-2" name="sec-2"></a>

## 2 读取：先定位时间花在哪，再验证怎样提速（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)、[M9](timing-methods.md#m9)）

**adapter 是 iEDA 中负责把 EDADB 的表记录还原成 iDB 对象的代码。** [`Session`](../../idb/edadb_stage_timing.h#L44) 是这段代码的计时器，不是数据库连接。它在进入 [`createDbFromEdadb()`](../../../manager/builder/def_builder/def_read_edadb.cpp#L137) 时启动，在函数返回时停止。其间调用 EDADB 和数据库的时间也算在内，**不能把这段时间当成纯 C++ 转换开销，或纯 SQL 耗时**。

[完整读取](../../../manager/builder/builder.cpp#L345)的顺序是：iEDA 准备设计 → **adapter 开库、读取并恢复对象** → iEDA 处理网络、总线并输出统计 → 返回。只有 §2.1 拆分原版时间。§2.2 用诊断版解释 adapter 外的时间，§2.3–2.6 再分析对象恢复和取值，§2.7 核对诊断版与原版。

<a id="sec-2-1" name="sec-2-1"></a>

### 2.1 原版完整读取：Net 和 Instance 占多少（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

**完整读取 = adapter 内 + adapter 外。** 同一后端、同一轮，[§1 原版的 `read_ns`](results/sb12-layers/paired/original.tsv) 就是[分段表的 `total_ns`](results/sb12-layers/paired/stages.tsv)。括号以原版完整读取为分母。

| 原版计时项 | 测了什么 | SQLite（秒） | DuckDB（秒） |
|:---|:---|---:|---:|
| 完整读取 | [Tcl 调用 `edadb_read` 到返回](physical_roundtrip.tcl#L23)，不含先前加载 LEF 和之后导出 DEF | 38.830 | 42.738 |
| **adapter 内** | 初始化、恢复 15 类对象及函数内其余操作，见下表 | **24.116（62.1%）** | **27.726（64.8%）** |
| **adapter 外** | 完整读取减去 adapter 内耗时，含 iEDA 的准备、后处理和返回 | **14.744（37.9%）** | **15.100（35.2%）** |

**adapter 内部做了什么？** 第 2 项是 15 个读取函数的耗时之和，下面的三行是它的明细，不重复加总。

| adapter 内计时项 | 测了什么 | SQLite（秒） | DuckDB（秒） |
|:---|:---|---:|---:|
| 1. 开库及初始化 | 设置 iDB 服务，[打开已有库、配置连接、初始化主键和表映射](../../idb/edadb_idb_init.cpp#L120)，不建表 | &lt;0.001（&lt;0.1%） | 0.041（0.1%） |
| 2. 恢复 15 类对象 | [逐类调用读取函数](../../../manager/builder/def_builder/def_read_edadb.cpp#L207)，含数据库查询、取字段和组装 iDB 对象 | **24.116（62.1%）** | **27.685（64.8%）** |
| 其中：普通 Net | [创建网络](../../../manager/builder/def_builder/def_read_edadb.cpp#L873)，按实例名和引脚名找到[已有引脚并连接到网](../../idb/shadow/shadow_idb_net.h#L460) | 15.603（40.2%） | 17.675（41.3%） |
| 其中：Instance | [创建实例](../../../manager/builder/def_builder/def_read_edadb.cpp#L638)，[查找 LEF 单元定义并恢复实例属性](../../idb/shadow/shadow_idb_instance.h#L70) | 8.138（20.9%） | 9.582（22.5%） |
| 其中：其余 13 类 | 设计、布局行、顶层引脚、特殊网等其余读取函数的耗时之和 | 0.364（0.9%） | 0.427（1.0%） |
| 3. 函数内其余 | `Session` 减去第 1、2 项，含读取模式检查等未单独计时的操作 | &lt;0.001（&lt;0.1%） | &lt;0.001（&lt;0.1%） |

两库的 Net 和 Instance 合计都占 **15 类对象恢复时间的约 98.5%**。DuckDB 分别多用 **2.075 s** 和 **1.444 s**，见 [§2.3](#sec-2-3)。adapter 外相差 **0.383 s**，原版没有进一步分段。

<a id="sec-2-5-3" name="sec-2-5-3"></a>
<a id="sec-2-2" name="sec-2-2"></a>

### 2.2 adapter 外的约 15 秒花在哪里（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)、[M9](timing-methods.md#m9-post)）

**R5 是完整执行读取流程的诊断版，不是第 5 轮。** 它另起进程读取同轮的库，在 adapter 返回后给 [`buildNet()`、`buildBus()`、`log()` 分别计时](build_sb12_probe.py#L472)。用它解释 §2.1 的 adapter 外时间（SQLite 14.744 s、DuckDB 15.100 s），不把两版耗时相加。

**先看完整命令。** [R5 样本](results/sb12-layers/paired/commands.tsv)中，`total_ns` 是完整读取，`command_ns` 是 `Session` 计得的函数耗时。本节表中括号内的百分比以本后端 R5 完整读取为分母。

| R5 计时项 | 测了什么 | SQLite（秒） | DuckDB（秒） |
|:---|:---|---:|---:|
| 完整读取 | 从调用 `edadb_read` 到返回，含诊断计时和记录开销 | 39.122 | 42.845 |
| **adapter 内** | 与 §2.1 相同，从进入 `createDbFromEdadb()` 到恢复对象并返回 | **24.144（62.1%）** | **27.735（64.9%）** |
| **adapter 外** | 同次运行的完整读取减去 adapter 内耗时 | **14.785（37.9%）** | **15.028（35.1%）** |

**adapter 内：从数据库记录恢复成 iDB 对象。** 以普通网为例：① 读出网和引脚引用，存入临时 C++ 对象（Shadow）；② 按保存的顺序号排序；③ 创建网，关联已有引脚。[§2.3](#sec-2-3) 分别测这三步。

| R5 adapter 内 | 计时范围 | SQLite（秒） | DuckDB（秒） |
|:---|:---|---:|---:|
| 开库及初始化 | 设置 iDB 服务、打开库和准备表映射（`init_ns`） | &lt;0.001 | 0.041 |
| 读取与对象恢复 | 15 类读取函数合计（`roots_ns`），含下面三项 | **24.144** | **27.694** |
| 其中：普通 Net | 整个 `readIdbNet()`，含加载和关联引脚引用 | 15.636 | 17.599 |
| 其中：Instance | 整个 `readIdbInstance()`，含创建实例并加入设计 | 8.152 | 9.606 |
| 其中：其余 13 类 | 15 类合计减去 Net 和 Instance | 0.365 | 0.422 |
| 函数内其余 | `command_ns − init_ns − roots_ns` | &lt;0.001 | &lt;0.001 |

**adapter 外：iEDA 在已恢复的对象上做什么？** 前三行是对函数调用的直接计时。最后一行是差额，不是另一个后处理函数。

| R5 adapter 外 | 计时范围 | SQLite（秒） | DuckDB（秒） |
|:---|:---|---:|---:|
| [`buildNet()`](../../../manager/builder/buildNet.cpp#L44) | 检查网的引脚，计算网的平均坐标，为实例引脚选择网格坐标；不再查库 | 13.999（35.9%） | 14.268（33.3%） |
| [`buildBus()`](../../../manager/builder/buildBus.cpp#L20) | 解析网名和引脚名中的位号，按位组织总线 | 0.752（1.9%） | 0.737（1.7%） |
| [`log()`](../../../manager/builder/builder.cpp#L55) | 统计并输出实例、引脚、网等设计信息 | 0.029（0.1%） | 0.029（0.1%） |
| **三步后处理合计** | 同一轮的三个函数耗时相加 | **14.785（37.9%）** | **15.028（35.1%）** |
| 其余 | adapter 外减去三步合计，含调用前准备、计时结果输出和返回等 | &lt;0.001 | &lt;0.001 |

**R5 中，三步后处理占 adapter 外时间的 99.99% 以上，约 95% 用在 `buildNet()`。** 其余时间的中位数仅为 SQLite 0.060 ms、DuckDB 0.061 ms。[原生 DEF](../../../manager/builder/builder.cpp#L126) 和 [数据库读入](../../../manager/builder/builder.cpp#L374)都会执行这三步，不能把这约 15 s 算作数据库独有的开销。

<details>
<summary>如何逐轮核对？以 SQLite 第 1 轮为例</summary>

- [原版 §2.1](results/sb12-layers/paired/stages.tsv#L2)：完整命令 38.860449 s − adapter 内 24.116072 s ≈ **14.744377 s**。只知道这部分在 adapter 外。
- [诊断版 R5](results/sb12-layers/paired/commands.tsv#L14)：完整命令 38.845104 s − adapter 内 24.046434 s ≈ **14.798670 s**。三步实测合计 **14.798605 s**，还剩约 65 µs。两次运行的范围对应，耗时不必相等。
- **另一种验证**：R4 恢复完 15 类对象就返回，完整命令中位数为 SQLite 24.216 s、DuckDB 27.824 s。逐轮算 R5 − R4，再取中位数为 **14.859 s、15.001 s**。它比较两个进程，不能替代 R5 内三步的直接计时。

</details>

<a id="sec-2-3" name="sec-2-3"></a>

### 2.3 对象恢复内部：取数、排序还是创建对象（[M3](timing-methods.md#m3)、[M9](timing-methods.md#m9-stops)）

**这里拆的是 §2.2 中 R5 的 Net 和 Instance 两行。** [单类样本](results/sb12-layers/paired/families.tsv)的 `window_ns` = 读入并暂存字段（Shadow）+ 按 `_order_sd` 排序 + 用 `fromShadow()` 创建并关联 iDB 对象。例如 SQLite 的 `readIdbNet()` 整个函数耗时为 15.636 s，下面三段合计为 15.631 s，后者不含三段外的准备和清理。

| 后端与对象 | 该类三段合计 | 读取并保存 Shadow | 按原顺序排序 | 恢复 iDB 对象 |
|:---|---:|---:|---:|---:|
| SQLite · Net | 15.631 | **8.750（56.3%）** | 0.097（0.6%） | 6.721（43.1%） |
| DuckDB · Net | 17.594 | **10.468（59.6%）** | 0.099（0.6%） | 7.037（39.9%） |
| SQLite · Instance | 8.146 | 2.821（34.6%） | 0.087（1.1%） | **5.237（64.3%）** |
| DuckDB · Instance | 9.601 | 3.756（38.8%） | 0.083（0.9%） | **5.789（60.3%）** |

括号以**本行三段合计**为分母。Net 用时最多的是取数和暂存，Instance 则是创建和恢复 iDB 对象。根对象排序最多占 **1.1%**，不包括 SQL 内部排序或单条网内部的引脚排序。

<a id="sec-2-5-2" name="sec-2-5-2"></a>
<a id="sec-2-4" name="sec-2-4"></a>

### 2.4 在 iEDA 中逐步恢复对象：差距从哪一步出现（[M9](timing-methods.md#m9-stops) · R 组）

**计时从开始读取目标类到指定停止点**（[单类样本 `window_ns`](results/sb12-layers/paired/families.tsv)）。在源码副本中用 `if constexpr` 控制停止点，各版都遍历该类的全部记录。括号为同轮相邻版本的耗时差（秒），各行不能相加。

| 单类停止点 | Net · SQLite | Net · DuckDB | Instance · SQLite | Instance · DuckDB |
|:---|---:|---:|---:|---:|
| R0 遍历、计数；Net 还匹配父子键 | 6.282 | 4.694 | 1.210 | 0.722 |
| R1 读全部映射字段，填好 Shadow 后逐个释放 | **8.202（+1.931）** | **9.996（+5.244）** | 2.636（+1.423） | 3.495（+2.773） |
| R2 保留全部 Shadow，不再逐个释放 | 8.805（+0.603） | 10.383（+0.482） | 2.834（+0.200） | 3.737（+0.181） |
| R3 按原顺序排序 | 8.921（+0.116） | 10.628（+0.214） | 2.939（+0.109） | 3.827（+0.140） |
| R4 恢复 iDB 对象并释放 Shadow | 15.683（+6.690） | 17.645（+6.951） | 8.162（+5.240） | 9.657（+5.828） |

**DuckDB 在 R0 遍历更快，到 R1 反而更慢。** 以 Net 为例，从匹配计数到填充并释放 Shadow，DuckDB 增加 **5.244 s**，SQLite 增加 **1.931 s**。这一步还包含子列表的构造与释放，因此接下来把取字段单独测一次。

R4 做完了 §2.3 的三步，但来自另一次运行。这里计单类，§2.2 的 R4 取同一进程的整条命令。R2 与 R1 还改变了释放时机，差值不是一次 `vector` 插入的成本。

<a id="sec-2-5-1" name="sec-2-5-1"></a>
<a id="sec-2-5" name="sec-2-5"></a>

### 2.5 不建对象，单独测 SQL 查询和取值（[M4](timing-methods.md#m4)、[M9](timing-methods.md#m9-db) · D 组）

**计时范围是独立 C++ 程序处理整组查询的全过程**（[性能版 `db.tsv` 的 `read_s`](results/sb12-layers/paired/db.tsv)）。逐条重放同后端诊断版的 34 条 SELECT（[SQLite](results/sb12-layers/paired/sql/1-sqlite.sql) · [DuckDB](results/sb12-layers/paired/sql/1-duckdb.sql)），不计开库，不匹配父子记录，也不生成 Shadow。括号为同轮相邻版本的耗时差（秒）；`vector` 与 D4 比。

| 独立程序停止点 | SQLite | DuckDB |
|:---|---:|---:|
| D0 prepare：只准备语句 | 0.001 | 0.014 |
| D1 cursor：取完行或结果块，只数行 | 5.731（+5.729） | 3.173（+3.159） |
| D2 nulls：逐格判空 | 6.992（+1.224） | 6.486（+3.306） |
| D3 borrowed：取值，借用文本 | 8.650（+1.675） | 7.110（+0.645） |
| D4 scalar：取值，文本复制为 std::string | 8.903（+0.226） | 10.536（+3.390） |
| 另测 vector：按块逐列取全部字段 | — | 3.385（-7.168） |

**DuckDB 取完结果更快，但逐格取值后反而更慢。** D1 到 D4，SQLite 多用 **3.120 s**，DuckDB 多用 **7.366 s**。DuckDB 在 D2 就要逐格构造 `Value` 判空，D4 还要把文本复制成 `std::string`。这能说明取值方式值得优化，不能把 R 减去 D 当成 ORM 耗时。

[性能版](results/sb12-layers/paired/db.tsv)不算字段摘要，D1 起核对[每条 SQL 的行数](results/sb12-layers/paired/sql.tsv)。另跑[校验版](results/sb12-layers/paired/db-verify.tsv)核对 D3、D4 和向量版的字段摘要；带摘要的 D4 为 SQLite 8.945 s（+0.055 s）、DuckDB 10.672 s（+0.171 s），不计入上表。

<details>
<summary>取一个字段平均增加多少时间？</summary>

与上表的相邻版本不同，这里统一减去同轮 D1（只数行），除以 56,551,710 个结果字段（含 NULL），再取五轮中位数。

| 方式 | 只数行（s） | 取完字段（s） | 同轮增量（s） | 增量（ns/值） |
|:---|---:|---:|---:|---:|
| SQLite 逐格 `scalar` | 5.731 | 8.903 | 3.120 | 55.18 |
| DuckDB 逐格 `scalar` | 3.173 | 10.536 | 7.366 | 130.26 |
| DuckDB 逐列 `vector` | 3.173 | 3.385 | 0.208 | 3.67 |

这是判空、取值、转换和计数等操作的平均增量，不是单次接口调用的延迟。

</details>

<a id="sec-2-6" name="sec-2-6"></a>

### 2.6 回到普通网：只改实例引脚引用（[M9](timing-methods.md#m9-pins) · N 组）

SB12 普通网没有 Wire，最大的子集合是 **476.71 万条实例引脚引用**。例如 `U1/A` 表示这条网连接实例 `U1` 的引脚 `A`，记录的是引用，不是再创建一个 Pin。

<a id="sec-2-6-1" name="sec-2-6-1"></a>

#### 2.6.1 读出引用与保存引用分别要多久（[M9](timing-methods.md#m9-pins)）

**本表以 §2.4 的 Net R2 为完整版本（N2）。** [单类样本](results/sb12-layers/paired/families.tsv)中取 `family=Net` 的 `load_ns`，计全部普通网的读取和暂存，不含排序和恢复。仅改变匹配网名后怎样处理实例引脚引用。括号为同轮相邻版本的耗时差（秒）。

| Net 读取阶段，不含排序和恢复 | SQLite | DuckDB |
|:---|---:|---:|
| N0 按网名匹配，只计数 | 7.131 | 6.491 |
| N1 取顺序号、实例名和引脚名，填临时引用后释放 | 8.299（+1.171） | 10.045（+3.511） |
| N2 解码并保留在列表，即 Net R2 | 8.805（+0.597） | 10.383（+0.338） |

DuckDB 从计数到取出三列、构造并释放临时引用增加 **3.511 s**，改为保留列表只再增加 **0.338 s**。因此先验证取值方式。

<a id="sec-2-6-2" name="sec-2-6-2"></a>

#### 2.6.2 验证：列向量直读能让完整命令快多少（[M1](timing-methods.md#m1)、[M9](timing-methods.md#m9-vector)）

第一行取 [§2.5 独立程序的 `read_s`](results/sb12-layers/paired/db.tsv)，第二行取 [§2.2 完整命令的 `total_ns`](results/sb12-layers/paired/commands.tsv)。每行只比较本行的两种取值方式。

| DuckDB 对照 | 逐格取值 | 列向量取值 | 耗时变化 | 降幅 |
|:---|---:|---:|---:|---:|
| 独立 SQL：全部字段，D4 → vector | 10.536 | 3.385 | -7.168 | 68.03% |
| 完整 iEDA：仅引脚引用三列，R5 → vector | **42.845** | **39.997** | **-2.890** | **6.74%** |

**完整读取五轮都更快，配对降幅为 6.74%，不是 68.03%。** 独立程序对所有列改用向量接口；iEDA 只改引脚引用的三列，仍按行组装对象、复制字符串并做后处理。两行各用本行逐格版为分母。三列直读是诊断实现，不替换 §1 的原版成绩。

<a id="sec-2-7" name="sec-2-7"></a>

### 2.7 核验：诊断版与原版能否对照（[M1](timing-methods.md#m1)、[M9](timing-methods.md#m9)）

**三列都计完整的 `edadb_read`，每列单独启动 iEDA。** [原版 `read_ns`](results/sb12-layers/paired/original.tsv) 就是 §2.1 的总时间。[另两版取 `total_ns`](results/sb12-layers/paired/commands.tsv)：`baseline` 按消融版的方式重编和重链接，不加停止点；§2.2 的 R5 增加分段计时、行数统计和 SQL 记录。

| 后端 | 原版 | baseline | R5 | R5 − 原版 | 差值范围（秒） |
|:---|---:|---:|---:|---:|---:|
| SQLite | 38.830 | 38.911 | 39.122 | +0.035 | -0.237 至 +0.335 |
| DuckDB | 42.738 | 43.123 | 42.845 | -0.109 | -0.546 至 +1.140 |

两库的差值都有正有负。诊断版用来定位耗时，不据此断言探针没有开销，也不用不同进程的分段拼出原版总时间。

<details>
<summary>展开查看五轮完整读取及配对差值（秒）</summary>

| 后端 / 轮次 | 原版 | baseline | R5 | baseline − 原版 | R5 − baseline | R5 − 原版 |
|:---|---:|---:|---:|---:|---:|---:|
| sqlite / 1 | 38.860 | 38.824 | 38.845 | -0.036 | 0.021 | -0.015 |
| sqlite / 2 | 38.830 | 38.911 | 38.865 | 0.081 | -0.046 | 0.035 |
| sqlite / 3 | 38.803 | 38.844 | 39.138 | 0.041 | 0.294 | 0.335 |
| sqlite / 4 | 39.385 | 39.030 | 39.147 | -0.355 | 0.117 | -0.237 |
| sqlite / 5 | 38.823 | 39.092 | 39.122 | 0.269 | 0.030 | 0.299 |
| **sqlite 中位数** | **38.830** | **38.911** | **39.122** | **0.041** | **0.030** | **0.035** |
| duckdb / 1 | 42.654 | 43.205 | 42.545 | 0.552 | -0.661 | -0.109 |
| duckdb / 2 | 43.055 | 42.652 | 42.845 | -0.403 | 0.193 | -0.209 |
| duckdb / 3 | 42.738 | 43.123 | 43.877 | 0.385 | 0.754 | 1.140 |
| duckdb / 4 | 43.278 | 42.896 | 42.732 | -0.383 | -0.163 | -0.546 |
| duckdb / 5 | 42.629 | 43.239 | 42.887 | 0.610 | -0.352 | 0.258 |
| **duckdb 中位数** | **42.738** | **43.123** | **42.845** | **0.385** | **-0.163** | **-0.109** |

[完整读样本](results/sb12-layers/paired/commands.tsv) · [每步差值、范围和变慢轮数](results/sb12-layers/paired/summary.tsv)

</details>

<a id="sec-3" name="sec-3"></a>

## 3 写入：区分最耗时的步骤和差距最大的步骤（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

`edadb_write` 先开新库、建表并提交，再开启设计事务，写完 15 类对象后统一提交。建表和设计数据是两次不同的提交。

<a id="sec-3-1" name="sec-3-1"></a>

### 3.1 原版完整写入：时间花在哪里（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

**总时间是 §1 的 `edadb_write`。** 同一后端、同一轮，[原版 M1 的 `write_ns`](results/sb12-layers/paired/original.tsv) 就是 [分段表中 `mode=write` 的 `total_ns`](results/sb12-layers/paired/stages.tsv)。括号以完整写入为分母。“其中”三行已包含在 15 类合计中。

| `edadb_write` | SQLite | DuckDB |
|:---|---:|---:|
| 完整写入 | 35.390 | 42.554 |
| 开库及初始化 | &lt;0.001（&lt;0.1%） | 0.064（0.1%） |
| 建表事务（含建表提交） | 0.102（0.3%） | 0.049（0.1%） |
| 开始设计事务 `BEGIN` | &lt;0.001（&lt;0.1%） | &lt;0.001（&lt;0.1%） |
| 写入 15 类对象 | **29.892（86.8%）** | **30.535（71.5%）** |
| 其中：普通 Net | 24.170（70.4%） | 25.231（59.1%） |
| 其中：Instance | 5.110（14.8%） | 4.823（11.3%） |
| 其中：其余 13 类 | 0.481（1.4%） | 0.505（1.2%） |
| 提交设计事务 `COMMIT` | **4.628（12.9%）** | **11.993（28.2%）** |
| 其余（adapter 内外合计） | &lt;0.001（&lt;0.1%） | &lt;0.001（&lt;0.1%） |

**两库最耗时的都是写 Net。** SQLite 占完整写入的 **70.4%**，DuckDB 占 **59.1%**。这里包括网及其引脚引用从 iDB 到关系表的整个写入过程，不是单次 SQL 或 Appender 刷新的时间。

<a id="sec-3-2" name="sec-3-2"></a>

### 3.2 DuckDB 为什么比 SQLite 写得慢（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)）

**这里分析的是 §3.1 两库的写入时间差，不是各阶段占完整写入的比例。** 对[同轮数据](results/sb12-layers/paired/stages.tsv)分别计算完整写入、写对象和提交的耗时差。提交对总差距的贡献 = 同轮提交耗时差 ÷ 同轮完整写入耗时差。

| 同轮 DuckDB − SQLite | 差值中位数 | 差值范围（秒） | DuckDB 更慢的轮数 |
|:---|---:|---:|---:|
| 完整写入 | +8.425 | +5.099 至 +9.779 | 5/5 |
| 写入 15 类对象 | +0.854 | -1.042 至 +1.609 | 3/5 |
| 提交设计事务 | +7.365 | +6.988 至 +8.165 | 5/5 |

**主要差距在 `COMMIT`**：五轮都更慢，提交差额占完整写入差额的 **89.5%**。写入对象本身则有两轮 DuckDB 更快。M2 只量到提交调用的开始和结束，不能据此把差额归因于磁盘同步、编码或索引维护。

<a id="sec-4" name="sec-4"></a>

## 4 结果核验与复算（[M1](timing-methods.md#m1)、[M2](timing-methods.md#m2)、[M3](timing-methods.md#m3)、[M4](timing-methods.md#m4)、[M9](timing-methods.md#m9)）

- **同轮同库**：每轮新建库，原版、独立 SQL 重放和消融版读取对应后端的同一份库。[数据库哈希](results/sb12-layers/paired/databases.tsv)读前读后一致；完整读后导出的 DEF 与原生写回一致。
- **SQL 一致性**：按后端核对诊断版 SELECT 的文本、顺序和数量。Instance 提前停止时核对前 13 条，其余核对 34 条。原版与 `baseline` 不打印 SQL。R/N 性能版不计算字段摘要。
- **本批范围**：M1、M2 给出正式成绩；M9 对照中沿用 M3 的分段和 M4 的重放程序。未把历史 M5 块内取值、M6 采样、M7 逐次计时或 M8 系统调用跟踪混入本批。

从仓库根目录核对归档指纹并复算配对结果：

```bash
bench=src/database/edadb/test/core_relational
data=$bench/results/sb12-layers/paired
(cd "$data" && sha256sum -c inputs.sha256)
python3 -B "$bench/summarize_sb12_stops.py" "$data" | diff -u "$data/summary.tsv" -
```

## TODO: 20261221 读写问答

### 1. 为什么 SQLite 和 DuckDB 读取时的“iEDA 其余工作”耗时不同？

**两库执行相同的函数，但不是在同一进程、同一块内存上执行。** [§2.1](#sec-2-1) 的“iEDA 其余工作”是完整读取减去 adapter 耗时，不是直接计时的某一个函数。按同轮 DuckDB − SQLite 计算：

| 比较范围 | 五轮差值中位数 | 五轮差值范围 |
|:---|---:|---:|
| [原版：adapter 外](results/sb12-layers/paired/stages.tsv) | +0.383 s | −0.108 至 +0.418 s |
| [R5：直接计时的三步后处理](results/sb12-layers/paired/commands.tsv) | +0.236 s | −0.064 至 +0.451 s |
| 其中：`buildNet()` | +0.269 s | −0.037 至 +0.467 s |

R5 的差异主要出在 [`buildNet()`](../../../manager/builder/buildNet.cpp#L44)。它遍历已恢复的网和引脚、计算坐标，**不再查询数据库**。对象的内存位置、缓存命中和调度都可能影响耗时，但本批未测这些因素。五轮中有一轮方向相反，不能把差值解释成固定的 DuckDB 开销，也不能用 R5 的差值拆算原版。

### 2. DuckDB 逐格取值为什么慢？能否跳过 ToUnifiedFormat 直接读 DataChunk？

数据已取回，不代表已经变成 iDB 所需的 C++ 类型。**差别在于每个值都走通用转换，还是每列准备一次、随后按下标读取。**

| 取值方式 | 每个结果块中做什么 | SB12 五轮实测 |
|:---|:---|:---|
| [Scalar：逐格取值](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L176) | 每格调用 `chunk->GetValue(col, row)`，生成 `duckdb::Value`，再判空、取出或转换为目标类型 | [独立 SQL 重放](#sec-2-5) 10.536 s |
| [统一向量视图](sb12_db_read.cpp#L94) | 每列调用一次 `ToUnifiedFormat()`，用 `sel` 找到实际下标，检查 `validity` 后从类型数组取值 | 同一组 SQL 3.385 s，配对降幅 **68.03%** |
| [直接访问平坦列](build_sb12_probe.py#L334) | 确认列是 `FLAT_VECTOR` 且类型匹配，判空后用 `FlatVector::GetData<T>(column)[row]` 取值 | [整库 R5 只改引脚引用三列](#sec-2-6-2)，42.845 → 39.997 s，配对降幅 **6.74%** |

**`ToUnifiedFormat()` 需要复制整列吗？** 对本例的平坦标量列，通常只建立数据指针、下标映射和有效位视图；常量列可复用同一值，部分非平坦列需要展开。不能对任意列都按物理下标 `row` 直读。见 [DuckDB 向量格式](https://duckdb.org/docs/1.5/internals/vector)和 [v1.5.6 实现](https://github.com/duckdb/duckdb/blob/v1.5.6/src/common/types/vector.cpp#L1140-L1173)。

**另批 [DuckDB 取数对照](sb12_streaming/README.md)**：固定 34 条查询和字符串复制方式，直接读平坦列比统一视图慢 0.94%，五轮都没有提速。改为流式获取结果后耗时降低 10.20%，但在同一连接上打开子查询会中断尚未读完的父查询。这是独立 SQL 重放，不替换 §2.5 的五轮数据。

### 3. DuckDB 读取 VARCHAR 列时，返回的是字符串还是指针？

**列数据是 `duckdb::string_t` 数组，不是 `std::string` 数组，也不是 `char**`。** 每个元素保存字节长度；不超过 12 字节的内容直接放在元素内，更长的内容通过指针引用缓冲区。见 [DuckDB 字符串布局](https://duckdb.org/docs/1.5/internals/vector#string-vectors)。

- **只在当前块内比较**：判空后可用 `std::string_view(value.GetData(), value.GetSize())` 借用字节，不依赖末尾有 `\0`。底层缓冲区释放或复用后不能再用这个视图。
- **保存到 Shadow**：[当前三列直读版](build_sb12_probe.py#L349)调用 [`GetString()`](https://github.com/duckdb/duckdb/blob/v1.5.6/src/include/duckdb/common/types/string_type.hpp#L109-L111) 复制出拥有自身数据的字符串。网名、实例名等可能要跨块保留，所以列直读不等于字符串零复制。

[独立流式重放](sb12_streaming/README.md)中，只在当前块内借用字符串，耗时从 3.923 s 降至 3.632 s（六轮配对降幅 **7.39%**）。这个实验不保留字符串，不代表完整 `edadb_read` 也能节省 7.39%。

### 4. DuckDB 的 Flush 为什么慢？内存和磁盘布局是否相同？

#### 从内存批次到数据库文件

1. **凑批**：[EDADB](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L59) 为每张表建立 Appender。同一个批次内所有表累计 2,048 行，或这组对象写完时，按父表在前、子表在后的顺序调用 `Flush()`。
2. **写入当前事务**：DuckDB v1.5.6 将非空批次作为[内部 INSERT 的数据源](https://github.com/duckdb/duckdb/blob/v1.5.6/src/main/appender.cpp#L545-L580)，执行[约束检查](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/data_table.cpp#L918-L936)、[维护索引并追加到行组](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/local_storage.cpp#L421-L437)。小批次多，就要反复准备和执行 INSERT；放大批次仍须检查相同的行。**本实验的 Flush 不提交事务，也不等于一次 `fsync`。**
3. **持久化**：大批数据可能在提交前就写入数据库文件。提交时 DuckDB 可以写预写日志（WAL），也可能直接执行检查点（checkpoint）。[两条路径](https://duckdb.org/2024/10/30/analytics-optimized-concurrent-transactions)不能仅靠 `Flush` 次数判断。

**内存和磁盘布局不同。** DataChunk 是执行时的一批列向量；[数据库文件](https://duckdb.org/2022/10/28/lightweight-compression)按行组、列段、数据块组织，并可逐段压缩。字符串指针也只在当前进程有效。不能直接把 DataChunk 的内存原样写成可重开的数据库文件。

#### SB12 的证据能说明什么？

- **本批五轮**：[§3.2](#sec-3-2) 中，设计事务提交占两库完整写入差额的 **89.5%**。本批未单独计时 Flush、日志写入或同步等待，不能断定慢在压缩或磁盘。
- **历史单轮诊断，仅用于定位**：[6,723 次非空 Flush](results/sb12-layers/diagnostic.tsv#L110) 合计 27.533 s，其中[实例引脚引用表](results/sb12-layers/diagnostic.tsv#L133)占 18.622 s（67.6%）。[整个写进程](results/sb12-layers/diagnostic.tsv#L135)只有 5 次文件同步，合计 3.810 s。两者计时范围不同，不能相减求 CPU 时间。
- **[历史三轮阈值对照](superblue12-flush-rows.tsv)**：把批次从 2,048 行放大到 32,768 行，非空 Flush 从 6,723 次降到 441 次，完整写入中位数从 53.62 s 降到 47.28 s（降低 11.8%）。减少调用有收益，但次数和耗时不成比例。该试验用的是可调阈值的诊断版，本版没有读取 `EDADB_DUCKDB_FLUSH_ROWS`。

### 5. 哪些参数影响写入和持久化？

**本批写文件库，先[提交建表事务](../../idb/edadb_idb_init.cpp#L160)，再[提交整份设计](../../../manager/builder/def_builder/def_write_edadb.cpp#L140)。** 两次提交都计入 `edadb_write`，进程退出时关库不计入。下表区分程序显式设置与空库核对值，后者不是五轮运行时采集的参数快照。

| 配置 | 值与来源 | 控制什么 |
|:---|:---|:---|
| EDADB 刷新阈值 | 本版显式事务用 `STANDARD_VECTOR_SIZE`，即 2,048 行 | 决定何时调用 Appender，不是 WAL 或磁盘同步阈值 |
| DuckDB 线程 | [程序设置并核实](../../idb/edadb_idb_init.cpp#L26) `threads=1` | 控制执行线程数，不改变提交的持久性要求 |
| DuckDB `checkpoint_threshold` | 空库 16 MiB；`wal_autocheckpoint` 是别名 | 自动检查点的 WAL 大小阈值，不是每写 16 MiB 数据就同步一次 |
| DuckDB `auto_checkpoint_skip_wal_threshold` | 空库 100,000 字节 | [允许自动检查点时](https://github.com/duckdb/duckdb/blob/v1.5.6/src/transaction/duck_transaction_manager.cpp#L315-L327)，估算日志量达到阈值可跳过本次 WAL 写入，改由检查点保证持久化 |
| SQLite 参照 | [程序显式打开外键](../../core/include/edadb/backend/sqlite/DbManager4Sqlite.h#L111)；空库 `journal_mode=delete`、`synchronous=2`（FULL） | 分别控制约束、回滚日志和文件同步策略 |

在 cherry13 上用[实验记录所列的库](results/sb12-layers/paired/experiment.txt#L64)新建空文件库核对，DuckDB v1.5.6 的动态库哈希与记录一致。复核时分别在两个后端执行：

```sql
-- DuckDB：在空库复现脚本设置后查询
SET threads = 1;
SELECT name, value FROM duckdb_settings()
WHERE name IN ('threads', 'checkpoint_threshold', 'wal_autocheckpoint',
               'auto_checkpoint_skip_wal_threshold');

-- SQLite
PRAGMA journal_mode;
PRAGMA synchronous;
```

调整 [DuckDB 检查点参数](https://duckdb.org/docs/1.5/configuration/overview)可能把部分工作移到关库时。比较持久化代价时应同时记录提交、关库和重开结果，不能只看提交返回得多快。[SQLite 同步参数说明](https://www.sqlite.org/pragma.html#pragma_synchronous)
