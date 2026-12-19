# ISPD 2019 test10：历史测量与分层诊断

回到[当前主报告及数据集](ispd19-test10-layers.md)。下面的附录与主报告来自同一批五轮整库读取；其后的早期单次、抽样和五机实验仅供追溯，不跨批次计算收益。

## 附录：未采用的实验方案

仅保留[原始样本](results/cherry13-serial/test10-p0-p13-01/samples.tsv)、[逐步耗时](results/cherry13-serial/test10-p0-p13-01/summary.md)和复现用差异。这些方案均未进入生产代码，也没有叠加到 P12。降幅为同轮 `1 − 候选 / 对照` 的中位数，正值更快，括号内为更快的轮数。

| 单独试验 | 对照 | SQLite | DuckDB |
|---|---|---:|---:|
| [P4 缓存列类型](results/relational-read/steps/p4.diff) | P3 | — | −1.65%（1/5） |
| [P5 预留两个指针位置并尾插](results/relational-read/steps/p5.diff) | P3 | — | 0.57%（5/5） |
| [P5b 仅尾插](results/relational-read/steps/p5b.diff) | P3 | — | −0.49%（1/5） |
| [P11 空组提前返回](results/relational-read/p9-p13/p11.diff) | P9 | 0.12%（3/5） | 1.21%（5/5） |
| [P13 延迟创建暂存映射](results/relational-read/p9-p13/p13.diff) | P9 | 0.41%（4/5） | 1.45%（4/5） |

P4、P5b 多数轮次变慢。P5 的收益不足 1%，还需假定常见集合容量。P11、P13 在 DuckDB 上有小幅收益，但 SQLite 均不足 0.5%，也没有在 P12 上验证增量。暂不为此增加通用遍历分支或状态。

## P8 与保留版本的整库对照

ISPD19 test10（1.81 GB 布线 DEF），cherry13 串行、Ordered Scan。新版在 P8 上保留 **P9 减少组内排序、P10 复用外键列号、P12 复用层和过孔定义**。每个后端同库各测 **1 对**，只比较完整 `edadb_read`，不含加载 LEF 和校验导出。加速比 = P8 耗时 ÷ 新版耗时。

| 后端及原始样本 | P8 | 新版 | 节省 | 耗时降低 | 加速比 | 进程峰值 RSS（GiB） |
|---|---:|---:|---:|---:|---:|---:|
| [SQLite](results/relational-read/p9-p13/full-sqlite.tsv) | 248.34 s | **217.58 s** | 30.76 s | **12.39%** | **1.14×** | 16.93 → 16.94 |
| [DuckDB](results/relational-read/p9-p13/full-duckdb.tsv) | 201.83 s | **189.20 s** | 12.63 s | **6.26%** | **1.07×** | 19.68 → 19.68 |

**时间主要省在普通 Net 恢复。** SQLite 的 Net 耗时从 217.28 降至 186.51 s，几乎解释全部节省时间；DuckDB 从 171.26 降至 158.98 s，解释了 97.3%。两库峰值 RSS 变化均不到 10 MiB。差值和比值按未取整的原始时间计算。

**[早期五轮抽样](#p9-p13-分步读取对照)不是五轮整库测试。** P9 对 SQLite 的 Net Shadow 读取耗时降低 11.08%；P10 使 SQLite、DuckDB 分别降低 1.08%、2.08%。P12 的 40.58% 仅指布线对象组装。完整读取以[主报告](ispd19-test10-layers.md#读取)为准。

[整库校验](#早期整库校验) · [P6–P8 对照](#p6-p8-整库读取预实验) · [截至 P3 的五轮读写基线](#完整设计对照cherry13-五轮) · [双设计汇总](results/cherry13-serial/cherry13-v3-01/summary.md) · [历史诊断](#历史实验五机基线与独立诊断) · [复现](#复现)

## 完整设计对照：cherry13 五轮

每个版本独立写新库，再用新进程读取**自己写出的文件**。数据库均用 PK/FK 和 Ordered Scan；三版 DuckDB 均用 Appender v2 写入。读／文本、写／文本分别除以同轮原生 `def_init`、`def_save` 耗时，越小越好。

| 实现 | 完整读 | 读／文本 | 完整写 | 写／文本 | 输出文件 | 读／写进程峰值 RSS |
|---|---:|---:|---:|---:|---:|---:|
| **原生 iEDA DEF 文本** | **114.51 s** | 1.00× | **25.86 s** | 1.00× | 1.61 GB | 同一进程 16.36 GiB |
| SQLite Ordered | 232.70 s | 2.03× | 525.17 s | 20.02× | 6.64 GB | 16.42 / 16.37 GiB |
| DuckDB 优化前：逐格 GetValue | 258.41 s | 2.25× | 751.10 s | 29.07× | 3.49 GB | 19.68 / 20.86 GiB |
| DuckDB P0：列向量直读 | 213.89 s | 1.87× | 752.12 s | 30.04× | 3.49 GB | 19.68 / 20.73 GiB |
| **DuckDB P0–P3：直读 + 父键与下标优化** | **156.68 s** | **1.37×** | 749.70 s | 29.11× | 3.49 GB | 19.68 / 20.73 GiB |

### 计时与校验

- **配置**：[cherry13](results/relational-p0/hosts.tsv)，Xeon E5-2650 v3，约 126 GiB 内存，本地 ext4。Release，CPU 2，DuckDB 1.5.6 单线程，阶段计时开启，core profiling 关闭。五轮串行、轮换数据库顺序，不清系统缓存。首轮原生 DEF 与另一 CPU 插槽上的低优先级编译、回归有时间重叠，保留该轮。
- **版本**：iEDA `6928960b4`，core `95e5083` 及其 P0、P0–P3 读改动。两版优化不在基线 SHA 内，按[本批程序与输入指纹](results/cherry13-serial/cherry13-v3-01/manifest.json)和[分步版本表](results/relational-read/versions.tsv)区分。不含 Nested 或 Parquet。
- **边界**：[Tcl](physical_roundtrip.tcl#L8) 先加载 LEF。完整读含开库、对象恢复和 iDB 后处理，不计校验导出。完整写含初始化、建表、对象写入和提交，不计准备 iDB 的 DEF 导入或进程退出关库。原生 DEF 不额外调用 `fsync`；对照的是命令耗时，不是等持久性吞吐量。RSS 覆盖整个进程。
- **统计**：[test10 的 60 条记录](results/cherry13-serial/cherry13-v3-01/samples.tsv#L62)全部通过校验。原生 DEF 重读和各数据库重开导出均与原生首次导出逐字节一致。时间、差值和比值先逐轮计算再各取中位数；括号为该阶段占同轮同版完整读或写的比例。各项中位数不能直接相加或相除。

## 读取

### 各版读自己的库：时间花在哪里？

| 阶段 | SQLite | DuckDB GetValue | DuckDB P0 | DuckDB P0–P3 |
|---|---:|---:|---:|---:|
| 初始化 | 0.42 ms | 50.76 ms | 50.31 ms | 50.68 ms |
| **恢复 15 类 iDB 对象** | **224.23 s（96.36%）** | **249.66 s（96.62%）** | **205.19 s（95.92%）** | **147.80 s（94.41%）** |
| 其中：普通 Net 含布线 | 207.01 s（88.96%） | 230.98 s（89.45%） | 188.37 s（88.08%） | **130.97 s（83.69%）** |
| 其中：Instance | 15.25 s（6.53%） | 16.25 s（6.35%） | 14.73 s（6.87%） | 14.82 s（9.46%） |
| 其余工作，含 iDB 后处理 | 8.48 s（3.64%） | 8.70 s（3.37%） | 8.74 s（4.05%） | 8.70 s（5.56%） |
| **完整读比同轮原生 DEF 多用** | **118.16 s** | **141.70 s** | **99.35 s** | **42.17 s** |

**相对 SQLite，DuckDB 优化前多用 10.92% 的时间，优化后少用 32.67%，五轮均更快。** 末行是同轮 `edadb_read − def_init` 的中位数，不是一个可累加的阶段。

#### 比文本多做了什么？能解释这 42.17 s 吗？

[原生 DEF](../../../manager/builder/def_builder/def_read.cpp#L1010) 解析文本后通过回调创建 iDB 对象。[EDADB](../../../manager/builder/def_builder/def_read_edadb.cpp#L851) 不再解析 DEF，改为开库、按序扫描多表、取列、按父键匹配子行、按下标恢复 Shadow，再由 `fromShadow` 创建并挂接 iDB 对象。两条路径都要构造 iDB，并执行 [`buildNet`、`buildBus` 等后处理](../../../manager/builder/builder.cpp#L345)。**42.17 s 是换掉文本解析路径后的净差额，不是 SQL 或 Shadow 的独占耗时。**

以[第 4 轮](results/cherry13-serial/cherry13-v3-01/samples.tsv#L98) DuckDB P0–P3 为例，单位为秒：

```text
完整读 = 初始化 + 普通 Net + 其余 14 类 + 其他工作
       = 0.051 + 130.966 + 16.833 + 8.832 = 156.682
净差额 = 156.682 − 114.509（原生 DEF）= 42.173
```

这是[计时对账](summarize_sb12_layers.py#L26)：“其他工作”由总时间扣除已计时阶段得到。五轮中，若其他部分不变，只优化普通 Net，要追平文本需将其耗时再降低 **32.2%**（逐轮净差额 ÷ 本轮 Net 耗时）。本批原生 DEF 没有单测 Net，不能把 130.97 s 全算作额外开销。

### 三版读同一份库：优化本身带来多少收益？

每轮三版 DuckDB 都读同一个 `baseline.db`，按文件摘要配对。**这里的 157.43 s 与上表的 156.68 s 是不同次读取**，前者用于隔离读取实现的差异，后者用于系统间对比。加速比 = 同轮旧版时间 ÷ 新版时间。

| 同库对照 | 完整读，旧 → 新 | 加速比 | 耗时降低 | 新版更快 |
|---|---:|---:|---:|---:|
| GetValue → P0 | 258.41 → 212.48 s | 1.214× | 17.61% | 5/5 |
| P0 → P0–P3 | 212.48 → 157.43 s | 1.360× | 26.46% | 5/5 |
| **GetValue → P0–P3** | **258.41 → 157.43 s** | **1.646×** | **39.24%** | **5/5** |

- **[P0](relational-p0.md)**：类型匹配的扁平列直接判空、取值，避免逐格构造 `duckdb::Value`；仍按行恢复对象。完整读少用 **45.76 s**，其中普通 Net 少用 **44.05 s**。
- **[P1–P3](relational-read.md)**：直接比较父键，同一组复用祖先键，连续 vector 下标不建哈希查重表。三项合计比 P0 少用 **56.64 s**，其中普通 Net 少用 **56.51 s**。本轮未分测这三项各自的整库收益。
- **累计**：同库完整读少用 **100.76 s**，普通 Net 恢复少用 **98.84 s**。逐轮计算，Net 占节省时间的 **98.56%**。这是对象族计时差，不是某个函数的独占时间。

**交叉验证：只用普通 Net 的变化估算整库差额。** 假设其他阶段不变，每轮用 `GetValue 完整读 − 原生 DEF 完整读 − 同库普通 Net 节省时间`，再与 P0–P3 读自己库的实测差额比较。五轮估算中位数为 **45.06 s**，实测为 **42.17 s**，逐轮高估 **0.11–2.88 s**。说明普通 Net 的变化能解释大部分提速，但要拆清剩余差额，还需同轮分别计时原生 Net 解析与构造、EDADB 查询与 Shadow 恢复、最终 iDB 挂接。

## P6-P8 整库读取预实验

**同一后端从本轮基线到 P8：SQLite 完整读取 333.06 → 251.01 s，少用 82.05 s（24.64%）；DuckDB 207.98 → 202.13 s，少用 5.85 s（2.81%）。** 这是单次整库预实验，不替换前面的五轮正式结果。

### 每一步改了什么，读快了多少？

按后端分别从上往下读，每行累积上一步的改动。括号是相对**同后端、同列上一步**的耗时变化，负数表示更快。P6、P7 的抽样对照均为 5/5 轮更快；整库只有单次对照，不能把抽样和整库降幅相加。

| 后端 / 阶段 | 本步改动 | 抽样 Net Shadow（ms） | 整库读（s） | 其中普通 Net（s） | 峰值 RSS（GiB） |
|---|---|---:|---:|---:|---:|
| SQLite 基线 | 原 Ordered，Point 组内按下标排序 | 3,851.23 | 333.06 | 302.18 | 16.42 |
| SQLite + [P6](results/relational-read/p6-p8/sqlite-plan.tsv) | 只按完整父键分组，Point 按下标放回 | 3,198.92（−16.90%） | 300.08（−9.90%） | 268.43 | 16.42 |
| SQLite + P7 | 直接比较父键、复用祖先键、按位置查重 | **2,655.42（−16.99%）** | 257.38（−14.23%） | 225.40 | 16.42 |
| SQLite + [P8](../../idb/shadow/shadow_idb_net.h#L170) | 将普通 Point 向量交给 iDB，省去逐点复制 | 不含此步 | **251.01（−2.47%）** | 218.56 | 16.94 |
| DuckDB 基线 | P0–P3，已有列向量直读和父键优化 | 1,809.97 | 207.98 | 177.83 | 19.67 |
| DuckDB + P7.3 | 只改用共用下标检查，不改 SQL 和父键比较 | **1,762.14（−2.63%）** | 208.31（+0.16%） | 177.90 | 19.69 |
| DuckDB + [P8](../../idb/shadow/shadow_idb_net.h#L170) | 同样由 iDB 接管普通 Point 向量 | 不含此步 | **202.13（−2.97%）** | 171.18 | 19.68 |

- **SQLite 的主要收益在 P6、P7**，整库分别少用 32.98、42.70 s。P6 只去掉普通 Net 的 Point 组内排序：Net、Wire、Segment 父键不变，仍执行 8 条 Net 查询，但 Point 查询不再建临时 B 树。从基线到 P8，普通 Net 少用 83.61 s，其他阶段合计多用 1.56 s。
- **DuckDB 的下标优化没有体现为整库提速**：抽样快 2.63%，整库反而多用 0.33 s。本批 P6、P7.1、P7.2 只改 SQLite，不计入 DuckDB 收益。
- **P8 是 iEDA adapter 的优化**：Ordered 读完一次性 Shadow 后，若目标 Segment 为空且没有虚拟点，就交换 Point 指针向量，由 iDB 释放。含虚拟点仍走原有创建接口。SQLite、DuckDB 分别少用 6.37、6.18 s；SQLite 峰值 RSS 增加约 0.51 GiB（3.1%），DuckDB 基本不变。是否稳定要靠多轮复测。

### P7 拆开看：每个改动省了什么？

以下是 **SQLite 同一组普通 Net 的五轮配对**。三个子步骤没有分别跑整库；主表的 −14.23% 是三项合用的整库变化，不能分摊给某一项。

| EDADB 步骤 | 原来 → 现在 | 抽样耗时（ms） | 较上一步 | 更快轮数 |
|---|---|---:|---:|---:|
| [P7.1 比较父键](../../core/include/edadb/backend/sqlite/DbStatement4Sqlite.h#L53) | 每次构造临时键 → 直接比较本行数字或带长度的文本 | 3,198.92 → 2,971.04 | −6.54% | 5/5 |
| [P7.2 复用祖先键](../../core/include/edadb/backend/sqlite/DbTableOpSelect4Sqlite.h#L632) | 每行重新取祖先键 → 每组复制一次父路径，每行仍核对归属，只补本行主键 | 2,971.04 → 2,814.18 | −5.39% | 5/5 |
| [P7.3 下标查重](../../core/include/edadb/DbChildReadTraversal.h#L42) | 哈希表 → 非空对象指针检查目标槽；值和可空指针仅在乱序时启用位图 | 2,814.18 → 2,655.42 | −5.53% | 5/5 |

从 SQLite 基线直接对比到 P7，抽样耗时下降 **31.08%**。位图记录的是“位置已写入”，不是“值非空”；[普通 Point 用例](results/relational-read/p6-p8/positions.tsv)允许完整乱序，拒绝重复和缺位。

### 数据和计时口径

cherry13，CPU 2，Release，Ordered，DuckDB 1 线程。[版本与分步代码](relational-read.md#如何复测)。未改 schema、写入或事务，未重测写入。

- [抽样](results/relational-read/p6-p8/net.tsv)：两库选同样的 14,002 条网、468,703 个 Segment、679,431 个 Point。只读到恢复并释放 Shadow，不含 P8。剔除预热后取五轮中位数，变化为同轮 `新 / 旧 − 1` 的中位数，不直接用表中两个中位数相除。
- [整库](results/relational-read/p6-p8/full.tsv)：复用 test10 第 4 轮 SQLite 和 DuckDB P3 的关库快照，同一后端始终读同一份库。只计 `edadb_read`，不含加载 LEF 和校验导出；普通 Net 已包含在整库时间内。峰值 RSS 覆盖整个进程。
- **保留全部 10 次记录**。SQLite 最初三次（原版、P6、P7）为 419.46、597.68、309.09 s，首次与构建及文件复制重叠；三次进程 CPU 利用率为 82%、66%、84%，文件系统输入计数明显偏高。主表这三项采用同库复测的 `sqlite-clean`、`sqlite-p6-repeat`、`sqlite-p7-repeat`，其余各跑一次。表内进程 CPU 利用率 97%–99%，未扣除 I/O 时间。

[校验记录](results/relational-read/p6-p8/checks.json)：10 次均与原生导出逐字节一致；SQLite、DuckDB 定向 CTest 分别 13/13、7/7，各 15/15 个 DEF 往返、26 条反序路径的对象图检查及 DuckDB 回滚重试均通过。[按版本复测](relational-read.md#如何复测)。

## P9-P13 分步读取对照

**保留 P9、P10、P12。** P9 主要降低 SQLite 的组内排序成本，P10 在两个后端都小幅获益。P12 降低的是 iEDA 从布线 Shadow 创建对象的成本，不是数据库取值时间。P11、P13 仅保留实验差异和样本。

### 每一项单独测，能省多少？

cherry13，CPU 2，Release，Ordered，DuckDB 1 线程。沿用 P6–P8 的[同一组 14,002 条普通 Net](results/relational-read/p6-p8/tables.tsv)。**每格为旧 → 新耗时中位数（ms）、配对耗时变化、较快轮数**。预热 1 轮，正式 5 轮，轮换次序；变化取同轮 `新 / 旧 − 1` 的中位数，负数更快。各项对照独立，不相加。

| EDADB：读取、恢复并释放 Net Shadow | 对照 | [SQLite](results/relational-read/p9-p13/sqlite.tsv) | [DuckDB](results/relational-read/p9-p13/duckdb.tsv) | 取舍 |
|---|---|---:|---:|---|
| [P9](results/relational-read/p9-p13/p9.diff) 只按完整父键分组 | P8 → P9 | 2,658.27 → 2,360.64（**−11.08%**，5/5） | 1,778.83 → 1,767.44（−0.64%，4/5） | 保留 |
| [P10](results/relational-read/p9-p13/p10.diff) 首行计算外键列号 | P9 → P9 + P10 | 2,360.64 → 2,336.82（**−1.08%**，5/5） | 1,767.44 → 1,726.95（**−2.08%**，5/5） | 保留 |
| [P11](results/relational-read/p9-p13/p11.diff) 子游标已结束且目标为空时提前返回 | P9 → P9 + P11 | 2,360.64 → 2,372.35（+0.58%，1/5） | 1,767.44 → 1,767.66（−0.03%，3/5） | 撤回 |
| [P13](results/relational-read/p9-p13/p13.diff) 首次使用才创建 Shadow 暂存映射 | P9 → P9 + P13 | 2,360.64 → 2,343.50（−0.82%，4/5） | 1,767.44 → 1,754.41（−0.77%，5/5） | 撤回 |

- **P9**：[实际 SQL 和 SQLite 查询计划](results/relational-read/p9-p13/leaf-sql.tsv)中普通 Net 仍为 8 条 SELECT。两库的 InstancePin、Via 引用不再由 SQL 组内排序；[core 交付 Shadow 前](../../core/include/edadb/DbChildReadTraversal.h#L131)，只对乱序组按 `_order_sd` 排列。SQLite 两条查询不再使用组内临时 B 树。DuckDB 还去掉了 Point 的组内排序（SQLite 在 P6 已做）。完整父键分组及 adapter 原有排序仍保留。
- **P10**：[缓存 FK 的起始列号](../../core/include/edadb/DbChildReadTraversal.h#L100)，下次扫描重算。不同 Net 可出现相同的局部键，所以每行仍检查完整父键。
- **不保留的两项**：P11 仅在整条子游标已结束时生效，不是每个空组都能省事。P13 两库抽样均少于 1%。后续整库对照见[附录](#附录未采用的实验方案)。

| iEDA adapter：只测布线对象恢复 | 对照 | [耗时（ms）](results/relational-read/p9-p13/restore.tsv) | 配对变化 | 更快 |
|---|---|---:|---:|---:|
| [P12](results/relational-read/p9-p13/p12.diff) 复用层和过孔定义 | 每次按名查找 → 同名只查一次 | 341.63 → 202.73 | **−40.58%** | 5/5 |

[单独测 P12](sample_wire_restore.cpp) 时先从 SQLite 样本读完 Shadow、关闭数据库，再对同一批 14,001 条 Wire、468,703 个 Segment、679,431 个 Point 和 195,517 个 Via 引用计时。不计读库、建 Net 或挂接 Pin。[缓存](../../idb/shadow/shadow_idb_net.h#L33)只在[一次普通 Net 的 Ordered 读取](../../../manager/builder/def_builder/def_read_edadb.cpp#L873)内有效，只复用定义指针，放置的 Via 仍独立创建。计时后逐个核对层、Via 定义及对象身份。**两库共用这段 adapter，不是两次独立的后端加速。**

### 早期整库校验

[整库对照](#p8-与保留版本的整库对照)使用与 P6–P8 相同的快照和 P8 程序，重新计时。DuckDB 先 P8 后新版，SQLite 顺序相反。Net 计时包含数据库读取、Shadow 恢复和 iDB 挂接，不能把整库收益单独归给 P12。

4 次读前、读后数据库摘要不变，重开导出的 DEF 均与原生 iEDA 逐字节一致。[复现与程序版本](relational-read.md#p9-p13-复测)。

[回归记录](results/relational-read/p9-p13/checks.json)：定向 CTest 为 SQLite 15/15、DuckDB 7/7；每库 15/15 个 DEF 往返通过。DuckDB 失败回滚后 41 张表均为空，重试通过。[26 条反序路径](results/relational-read/p9-p13/coverage.tsv)均通过对象图和 SQL 检查，子表仍各扫描一次。

## 写入

沿用 cherry13 五轮基线。**三版 DuckDB 的写入代码相同**，完整写中位数为 749.70–752.12 s。下表用 P0–P3 版本与 SQLite 比较。P6–P13 未改写入，也未重测写入。

| 阶段 | SQLite | DuckDB Appender v2 |
|---|---:|---:|
| 初始化 | 0.24 ms | 64.09 ms |
| 建表、约束及建表事务提交 | 97.31 ms | 49.38 ms |
| 开始设计事务 | 0.012 ms | 0.174 ms |
| **写入 15 类对象，含尾批刷新** | **500.80 s（95.35%）** | **595.23 s（79.48%）** |
| 其中：普通 Net 含布线 | 496.39 s（94.50%） | 591.81 s（79.03%） |
| 其中：Instance | 4.18 s（0.81%） | 3.30 s（0.44%） |
| **提交设计事务** | **24.27 s（4.63%）** | **153.33 s（20.50%）** |
| **完整写** | **525.17 s** | **749.70 s** |

**DuckDB 写入比 SQLite 多用 226.19 s（43.07%）**。逐轮比较，写入对象多用 **97.12 s**，提交设计事务多用 **129.03 s**。提交占两库写差额的 **57.04%**，但只占 DuckDB 自身完整写的 **20.50%**。本批未单独计时编码、索引维护与磁盘同步，不能把提交差额全算作其中任何一项。

## 历史实验：五机基线与独立诊断

以下保留 `milestone/ieda-ispd19-test10-results-v1` 的分层证据。**该里程碑的 DuckDB 完整读使用 GetValue**，列向量直读只用于独立诊断。后续[五机 P0 同库实验](relational-p0.md#ispd19-test10布线-def181-gb)为 253.20 → 213.19 s（降低 15.8%）。各批独立，不与 cherry13 五轮合并统计。

### 五机完整设计与原生 DEF 对照

**五台机器各跑一组完整对照，五组均为原生 DEF 最快、SQLite 其次、DuckDB 第三。** 表内为[五组中位数](results/ispd19-test10-layers/paired/stages.tsv)。读／文本、写／文本分别以同机原生 `def_init`、`def_save` 为分母，越小越快。

| 实现 | 完整读 | 读／文本 | 完整写 | 写／文本 | 输出文件 | 读／写进程峰值 RSS |
|---|---:|---:|---:|---:|---:|---:|
| **原生 iEDA DEF 文本** | **111.36 s** | 1.00× | **28.42 s** | 1.00× | 1.61 GB | 同一进程 16.36 GiB |
| SQLite PK/FK，Ordered | 229.37 s | 2.05× | 518.23 s | 17.95× | 6.64 GB | 16.42 / 16.37 GiB |
| DuckDB PK/FK，Ordered + Appender v2，1 线程 | 247.99 s | 2.23× | 760.21 s | 26.36× | 3.49 GB | 19.68 / 20.86 GiB |

按同机比值，DuckDB 比 SQLite **读慢 8.43%、写慢 46.88%**。读差距主要在普通 Net 恢复；写差距分布在对象写入和事务提交。五组文本写入范围 24.55–33.45 s，耗时比受分母波动影响。

### 五机计时方法

- **配置**：[cherry05、09、10、11、12](results/ispd19-test10-layers/paired/hosts.tsv)，Xeon E5-2650 v3，约 126 GiB 内存，本地 ext4。沿用 [SB12 Release](superblue12.md) 和 core `95e5083`，不改 PK/FK、事务或同步配置。各机先跑原生 DEF，09、11 先测 DuckDB，其余先测 SQLite，每机串行。不是在同一台机器重复五次。
- **边界**：[Tcl](physical_roundtrip.tcl#L1) 记录完整命令，[C++ 计时器](../../idb/edadb_stage_timing.h#L15)记录阶段耗时。LEF 预先加载。写新库后用新进程重读，不清系统缓存。RSS 覆盖整个进程，包含准备和校验。
- **统计**：阶段占比 = 阶段耗时 ÷ 同次同后端完整读或写耗时。时间、差值、比值、占比各自逐机计算再取中位数，因此中位数不能直接相加或相除。独立探针不计入主对照，cherry13 的[前期单轮](results/ispd19-test10-layers/round1.tsv)和本次分发数据时的复核也不并入。
- **校验**：[30 个进程均正常退出](results/ispd19-test10-layers/paired/checks.tsv)。每台的原生导出、原生重读导出、SQLite 和 DuckDB 重开导出均逐字节一致，20 份 DEF 的 SHA-256 相同。[竞赛原件与原生输出](results/ispd19-test10-layers/def-counts.txt)排版不同，实例、网络和布线计数一致。

### 优化前的读取

原生 `def_init` 读取布线 DEF 用时 **111.36 s**。数据库在新进程中执行 `edadb_read`，包括 iEDA 后处理，不计验证用的 DEF 导出。

| 执行顺序 | SQLite Ordered | DuckDB Ordered，1 线程 |
|---|---:|---:|
| 1. 开库、配置、注册表映射 | 0.35 ms（<0.01%） | 48.53 ms（0.02%） |
| **2. 查询、填充 Shadow、恢复 15 类 iDB 对象** | **221.04 s（96.37%）** | **239.59 s（96.58%）** |
| 3. iEDA 其余工作，含 buildNet、buildBus、log | 8.33 s（3.63%） | 8.45 s（3.40%） |
| **完整读** | **229.37 s（100%）** | **247.99 s（100%）** |

#### 第 2 步：哪些对象恢复最慢？

| 读取对象（含子表） | SQLite | DuckDB |
|---|---:|---:|
| **普通 Net** | **203.72 s（88.87%）** | **221.73 s（89.40%）** |
| Instance | 15.01 s（6.58%） | 15.92 s（6.41%） |
| 其余 13 类合计 | 1.98 s（0.86%） | 2.01 s（0.81%） |

**读性能分析：差距集中在普通 Net，而不是开库。**

- **对比文本**：SQLite、DuckDB 分别多用 **117.35 s、136.63 s**。若只改普通 Net，要追平文本，Net 恢复耗时分别需降低 **57.6%、61.6%**（读差额 ÷ 本库 Net 耗时）。
- **两库对比**：DuckDB 多用 **19.28 s**，其中[普通 Net 恢复](../../../manager/builder/def_builder/def_read_edadb.cpp#L851)多用 **18.04 s（占差额 93.54%）**。这个时间包含查询、取值、父子匹配和 iDB 对象组装。

#### 第 2 步：先恢复 Shadow，还是挂接到 iDB 更耗时？

在 cherry04、07、08 上，使用[同一对数据库快照](results/ispd19-test10-layers/paired/db.sha256)，[分别计时](build_sb12_probe.py#L47)普通 Net 的三个阶段。括号以[各机同后端完整读](results/ispd19-test10-layers/paired/idb-read.tsv)为分母，再取中位数，不与主对照相加。

| 普通 Net 的恢复顺序 | SQLite | DuckDB |
|---|---:|---:|
| **查询、取值、匹配父子键、填充 Shadow** | **179.24 s（78.19%）** | **193.96 s（78.04%）** |
| 在 adapter 中按原顺序排列 Net 根对象 | 0.09 s（0.04%） | 0.09 s（0.04%） |
| 从 Shadow 创建 iDB 对象、挂接引脚和布线 | 24.41 s（10.65%） | 28.11 s（11.19%） |
| 本组完整读，含其余对象和后处理 | 229.24 s | 248.54 s |

**根对象排序不是瓶颈。** 三组同机差值中位数：DuckDB 完整读多 20.75 s，其中普通 Net 填充 Shadow 多 15.49 s，组装多 3.69 s。这里的根排序不含数据库的 `ORDER BY`。

[额外样本](results/ispd19-test10-layers/paired/read-checks.tsv)：cherry06 两次读取的 GNU time 文件系统输入计数均超过 140 万，另三台为 8–120。该机 SQLite / DuckDB 读为 584.60 / 303.35 s，DEF 校验通过，但[后续顺序读文件](results/ispd19-test10-layers/paired/cherry06-db-read.tsv)仍有物理读盘，缓存条件不同，单列保留，不计入上述三组。

#### 第 2 步：查询、取值与组装分别花多久？

cherry14 上[独立诊断](results/ispd19-test10-layers/paired/diagnostic.tsv)，SQLite、DuckDB 完整读分别为 **260.26 s、257.36 s**。覆盖全部对象，不与上表相加。[探针](build_sb12_probe.py#L84)直接计时 DuckDB 的 `Execute`、`Fetch`，其余按采样比例估计。探针有额外开销，不用这组数据判断两库快慢。

| 读取操作 | SQLite | DuckDB |
|---|---:|---:|
| 执行并取回结果（SQLite `step`；DuckDB `Execute + Fetch`） | **97.30 s（37.39%）** | 54.37 s（21.13%） |
| 取列接口，DuckDB 还包含父键比较 | 27.28 s（10.48%） | **99.62 s（38.71%）** |
| EDADB core 遍历等 | 79.02 s（30.36%） | 43.81 s（17.02%） |
| iEDA adapter 排序、组装等 | 47.54 s（18.27%） | 50.01 s（19.43%） |

**为什么只执行 36 条 SELECT，读取仍然很慢？**

- **查询少，行数没少。** Point、Segment 各查一次，但合计有 7,428 万行，占全库行数的 **79.39%**。DuckDB 的 36 次 `Execute` 共 50.37 s，其中这两条查询用 **41.17 s（81.74%）**；取回所有结果块另用 4.00 s。
- **拿到结果块，还没得到 iDB 对象。** DuckDB 仍要[逐格取值、判空、转换类型和比较父键](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L148)，因此不能把取列项全算作 `GetValue`。两库的探针覆盖范围不同，以下用相同字段和摘要单独验证取值成本。

#### 只测数据库读取，不生成 Shadow

在同三台机器上，分别重放 [SQLite](results/ispd19-test10-layers/paired/sqlite.sql) 和 [DuckDB](results/ispd19-test10-layers/paired/duckdb.sql) 的 36 条查询。每行是一个独立实验，不相加。括号内为[本项时间](results/ispd19-test10-layers/paired/db-read.tsv) ÷ 同机同后端的完整诊断读，逐机计算后取中位数。读取进程的 `read_bytes` 均为 0，反映热缓存，不是物理磁盘带宽。

| [读取到哪一步停止](sb12_db_read.cpp#L117) | SQLite | DuckDB |
|---|---:|---:|
| 仅将数据库文件顺序读入缓冲区，不执行 SQL | 1.07 s（0.47%） | 0.65 s（0.26%） |
| 执行查询，取完所有行或结果块，不取字段（`step` / `Fetch`） | 84.03 s（37.00%） | 51.81 s（20.87%） |
| **按行**取出、校验全部字段（`sqlite3_column_*` / `GetValue`） | **124.695 s（54.54%）** | **121.31 s（48.81%）** |
| **按列**读取每个结果块的类型化数组并校验 | 未测 | **55.57 s（22.36%）** |

**DuckDB 在纯查询取值时并不比 SQLite 慢，恢复完整对象时才落后。** 以同机「取值校验 − 只取行或块」除以字段数，SQLite 按行、DuckDB 按行、DuckDB 按列分别增加 **54.3、93.1、5.2 ns/值**。DuckDB 取完结果块较快，但逐格取值抵消了大部分优势。按列取值的同机加速比中位数为 **2.19×**（各机按行时间 ÷ 按列时间）；这里不做父子匹配和对象组装。

**SQLite 排序。** 在同一快照用 SQLite 3.37.2 [检查查询计划](results/ispd19-test10-layers/paired/sqlite-plan.tsv)：Segment 按主键索引扫描；Point、ViaRef 用父键索引后，仍需临时 B 树完成组内排序。未单独计时排序。

**DuckDB 执行 SQL。** cherry15 用 1 线程[重放实际 36 条 SELECT](results/ispd19-test10-layers/paired/queries.tsv)，返回 93,571,096 行、748,963,075 个值。比写入多 14 行：额外取 12 个 Via 和 2 个 SpecialNet 的名字以恢复交付顺序。[逐条查询延迟](results/ispd19-test10-layers/paired/operators.tsv)去重后合计 **50.78 s**；其中 Segment 19.68 s、Point 21.66 s，两者占 **81.40%**。这是独立重放，不计入整库读的阶段加总。

#### DuckDB：换遍历顺序，还是换取值接口？

在 cherry15 对[同一批 DataChunk](sb12_chunk/check.cpp#L138)轮换四种读法，只计字段提取与校验，不计 SQL、Fetch、Shadow 和 iDB 组装。[三轮](results/ispd19-test10-layers/paired/chunk-read.txt)每轮 45,707 个结果块，均为平坦向量，四种读法的字段摘要一致。

| 取值接口 | 遍历顺序 | 取值中位数 | 每值均摊 | 相对逐行标量加速 |
|---|---|---:|---:|---:|
| 逐格 `GetValue` | 逐行 | 72.03 s | 96.17 ns | 1.00× |
| 逐格 `GetValue` | 逐列 | 65.55 s | 87.51 ns | 1.10× |
| 直接读取列向量 | 逐行 | 7.07 s | 9.44 ns | 10.19× |
| 直接读取列向量 | 逐列 | **3.92 s** | **5.23 ns** | **18.41×** |

**主要差别来自取值接口。** 保持逐行遍历，仅将逐格构造 `Value` 换为按列取得类型化数组、按行检查有效位，取值校验就快了 10.19×。只换循环顺序仍调用 `GetValue`，仅快 1.10×。加速比逐轮计算后取中位数，**不是完整 `edadb_read` 的加速比**。

### 五机写入与独立探针

原生 `def_save` 写出 DEF 用时 **28.42 s**，没有追加显式 `fsync`。数据库 `edadb_write` 从[开新库、建表](../../idb/edadb_idb_init.cpp#L143)计至[提交设计事务](../../../manager/builder/def_builder/def_write_edadb.cpp#L140)并返回。不计准备 iDB 的 DEF 导入和进程退出时关库。两者比较的是命令耗时，不是同等持久性下的磁盘吞吐量。

| 执行顺序 | SQLite | DuckDB Appender v2，1 线程 |
|---|---:|---:|
| 1. 开库与配置 | 0.20 ms（<0.01%） | 69.77 ms（0.01%） |
| 2. 建表、创建约束并提交 | 89.46 ms（0.02%） | 66.82 ms（0.01%） |
| 3. 开始设计事务 | 0.012 ms（<0.01%） | 0.176 ms（<0.01%） |
| **4. 15 类对象转换、写入和尾批刷新** | **494.13 s（95.50%）** | **590.74 s（77.99%）** |
| **5. 提交设计事务** | **23.31 s（4.48%）** | **167.52 s（22.00%）** |
| **完整写** | **518.23 s（100%）** | **760.21 s（100%）** |

**写性能分析：相对文本，主要慢在写对象；两库之间，提交贡献了更大的差额。**

- **对比文本**：只看第 4 步，不计开库、建表和最终提交，SQLite、DuckDB 仍分别是完整 `def_save` 的 **17.21×、20.98×**。仅缩短提交时间无法追平文本。
- **两库对比**：五台均为 DuckDB 较慢。逐机相减再取中位数，完整写多 **239.09 s**，其中对象写入多 **96.61 s（占差额 41.89%）**、提交多 **143.33 s（58.10%）**。DuckDB 的文件更小，但写入并不更快。

#### 第 4 步：哪些对象写入最慢？

| 写入对象（含子表） | SQLite | DuckDB |
|---|---:|---:|
| **普通 Net** | **489.99 s（94.70%）** | **587.40 s（77.55%）** |
| Instance | 4.12 s（0.79%） | 3.25 s（0.43%） |
| 其余 13 类合计 | 75.83 ms（0.01%） | 113.70 ms（0.02%） |

DuckDB 写普通 Net 多用 **97.41 s**，写 Instance 反而少用 **0.85 s**。第 4 步的差距主要来自布线网络，不是所有对象都更慢。

#### 第 4 步：从 iDB 对象到数据库，时间花在哪里？

[cherry14 独立诊断](results/ispd19-test10-layers/paired/diagnostic.tsv)完整写：SQLite **650.32 s**，DuckDB **900.80 s**。按操作拆分第 4 步，不与按对象计时相加。非空 `Flush` 直接计时，其余按采样比例估计。

| 写入操作 | SQLite | DuckDB |
|---|---:|---:|
| iEDA adapter 生成 Shadow 等 | 24.43 s（3.76%） | 25.29 s（2.81%） |
| EDADB core 遍历、组织父子键等 | 26.57 s（4.09%） | 21.91 s（2.43%） |
| 绑定字段 / 追加字段及行首尾操作 | 44.51 s（6.84%） | 50.70 s（5.63%） |
| **SQLite 逐行 step / DuckDB 非空 Flush** | **509.07 s（78.28%）** | **611.17 s（67.85%）** |
| 清理绑定、重置与释放语句 | 16.88 s（2.60%） | — |

两库均写入 93,571,082 行、748,963,061 个值。字段传入分摊 **59.4 / 67.7 ns 每值**（SQLite / DuckDB）。SQLite 执行 93,571,082 次 `step`，均摊 **5.44 µs/行**；DuckDB 非空刷新 272,102 次，均摊 **6.53 µs/行**。调用次数减少并不代表插入、维护索引与检查约束的工作消失。

**为什么 Appender 已批写，仍有 27 万次非空刷新？** [Appender v2](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L59) 的 2,048 行是同组所有表的合计，不是每表各攒 2,048 行。达到阈值或整组结束时，EDADB 按父表到子表的顺序逐表调用 `Flush`，一次触发可能产生多次非空刷新。它把行交给 DuckDB，不是提交事务。

| 普通网相关表 | 非空刷新次数 | 平均行数／次 | 刷新总耗时 | 分摊耗时／行 |
|---|---:|---:|---:|---:|
| Net 根表 | 45,171 | 20 | 39.28 s | 43.88 µs |
| Wire | 45,180 | 20 | 36.89 s | 41.21 µs |
| Segment | 45,238 | 670 | 193.92 s | 6.40 µs |
| Point | 45,238 | 972 | 204.46 s | 4.65 µs |
| ViaRef | 45,217 | 279 | 88.18 s | 6.99 µs |

按相同 PK/FK 映射的[各表行数](results/ispd19-test10-layers/sqlite-tables.tsv)和 [DuckDB 非空刷新计时](results/ispd19-test10-layers/paired/diagnostic.tsv)计算。**Point 和 Segment 占非空刷新耗时的 65.18%；Net 和 Wire 平均每次只写约 20 行，每行分摊开销更高。** 各表的列和约束不同，不能据此推算增大批次的收益。45,071 次空刷新合计仅 11.83 ms。

#### 第 5 步：提交时间都花在磁盘同步上吗？

**DuckDB 不是。** 同次诊断中，非空刷新与设计 `COMMIT` 共占完整写的 **88.60%**。其中提交用时 **186.95 s（20.75%）**，全写进程 5 次 `fsync` 合计 22.05 s，即使全部发生在提交期间，也最多解释提交耗时的 **11.80%**。SQLite 提交 28.73 s，全进程同步 28.92 s，二者计时范围不同。没有单独测量编码和索引维护，不能确定其各自占比。

## 复现

### cherry13 五轮

- 运行目录：`~/edadb-bench/cherry13-v3-01/test10/`。输入为 `tech.lef`、`15.t10.def`；按 [samples.tsv](results/cherry13-serial/cherry13-v3-01/samples.tsv#L62) 的 `round/attempt/` 找到当轮 `native.def`、`sqlite.db`、`baseline.db`、`p0.db`、`p3.db` 及日志。
- [串行脚本](run_cherry13_serial.py#L115)每轮执行原生读写和重读、四版新库写入及重开、P0 和 P0–P3 额外读基线库。按[重新准备说明](cherry13-serial.md#4-时间预算与重新准备)选新目录，不要覆盖原批次。
- 复算时筛选 `dataset=test10`。系统对照取 `engine=file_origin`；同库对照取 `mode=read` 且 `file_origin=baseline`。阶段按[解析脚本](summarize_sb12_layers.py#L26)计算，`Net_ns`、`Instance_ns` 已包含在 `roots_ns` 中。

### 历史五机实验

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
