# Sky130 GCD filler：原生 DEF、SQLite、DuckDB 读写对比

**双机单设计规模实验的最终结果见[第 24 节](#single-design-capacity)。** [第 15 节](#macro)是 Sky130 原始设计的整库四路对照，全部 DEF 类一起运行；[第 14 节](#phases)解释初始化、数据处理与持久化的边界。各节只在同批计算加速比。

[里程碑构建与正确性复验](../../test/all_nested/results/core-verification.md#milestone-freeze-final-source-including-single-fetch)单列，不是新的一批性能测试。第 15 节的时间仍属于其 manifest 中的二进制；SQLite 列是当批优化过的 PK/FK 对照，不是本次重新编译后的计时。

## 1. 怎样测

- 同一份 `iPL_filler_result.def`：726,155 字节，2,604 个 Component、677 个普通 Net。cherry13，Release，固定逻辑 CPU 2，热缓存。各路线串行轮换，预热 1 轮，取 5 轮正式计时的中位数。
- 读：原生 iEDA 解析 DEF，数据库恢复完整 iDB。写：从已加载的 iDB 输出 DEF 或写入新库，数据库时间包含建表、插入和提交。LEF 加载、写前 DEF 解析和读后校验均不计时。
- 含预热的 48 份数据库恢复导出均与原生 DEF 导出逐字节相同。[原始时间](../../../../../scripts/edadb/performance/duckdb-filler/results/full-comparison/samples.tsv) · [二进制与输入哈希](../../../../../scripts/edadb/performance/duckdb-filler/results/full-comparison/manifest.json) · [版本与复现命令](duckdb-filler-results.md#full-comparison)

## 2. 同批结果

读、写耗时分别除以同批原生 DEF 的读、写时间；倍数越小越好。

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

¹ 同一后端每轮只写一次，Lookup 和 Ordered 读同一份库，共用写入结果。补索引只在写好的副本上测读。40 线程是引擎设置，不代表使用了 40 个 CPU。

## 3. 读取结果

- **DuckDB：** Lookup 为每个父对象查询子记录；Ordered 让全部 15 个 DEF root（含普通 Net）使用有序游标，按表路径连续取子记录，adapter 仍按所需顺序组装对象。同库切换快 **77.08×**，而仅补父键索引未变快。[按类诊断](duckdb-filler-results.md#original-schema-rerun)显示主要收益来自普通 Net。
- **SQLite：** 父键索引等改动已让 Lookup 比未优化版快 **137.14×**；在已优化库上切换 Ordered 再快 **1.10×**。两个后端各 5 对样本均是 Ordered 更快，但都没快过原生 DEF。

## 4. 写入结果

- **SQLite：** 合并建表事务和 design 写事务等改动后，写入从 **1,895.904** 降至 **376.497 ms（5.04×）**。这是整体收益，不是单项事务优化的独立收益。
- **DuckDB：** 初版与当前版都逐行写入；固定 1 线程，完整写入分别为 **24.83 秒、24.87 秒**，未见改善。Ordered 是读策略，不能用它的读加速比推算写入收益。

下一轮：[DEF 全量读写的固定成本与 Net 恢复分层](def-throughput-results.md)（独立批次，不替换本表）。

嵌套快照：[普通 Net 首次保存与整库命令对照](nested-first-write.md)；区分批写关系基线、嵌套两次提交与单次提交。

前期原型：[仅将 Instance 换为 DuckDB Appender](instance-appender-results.md)。该对照的两边都使用普通 Net 嵌套快照，写入配对加速 2.56×；不能与下面的纯关系批写叠加。

## 5. 全部关系表改用 EDADB Appender

本轮只换 **DuckDB core 的写入方式**：每次写入独立的新文件，使用相同的 41 张 PK/FK 表，保留建表与 design 事务、完整提交、原生产 adapter 和 Ordered reader。普通 Net 也写原关系表，无嵌套表。iEDA 基点 `071d1e7fd`，EDADB 基点 `03b43ee` 加工作区修改；[候选二进制及源码身份](../../test/core_relational/results/20261130-7e35b3c1/build/build.json)。

同一 Sky130 filler（726,155 字节）；四路在 cherry13 同一逻辑核轮换串行，DuckDB 一线程。以下是完整命令耗时，预热 1 轮不计，正式 5 轮取中位数；读与写分别除以同批原始 iEDA 的读与写，不混入第 2 节的旧样本。[原始 TSV](../../test/core_relational/results/20261130-7e35b3c1/formal/samples.tsv) · [配对比值及二进制指纹](../../test/core_relational/results/20261130-7e35b3c1/formal/manifest.json)

| 实现 | 完整读取 ms | 读／文本 | 完整写入 ms | 写／文本 |
| --- | ---: | ---: | ---: | ---: |
| 原始 iEDA，DEF 文本 | 72.459 | 1.00× | 8.539 | 1.00× |
| EDADB + SQLite，关系表、Ordered 读 | 126.603 | 1.75× | 450.903 | 52.81× |
| EDADB + DuckDB，关系表、Ordered 读、旧逐行写 | 270.189 | 3.73× | 25,050.681 | 2,933.68× |
| EDADB + DuckDB，相同关系表及读取、core Appender 写 | 271.407 | 3.75× | **7,313.538** | 856.49× |

- **写入**：DuckDB 旧版耗时 ÷ 同轮新版耗时，中位 **3.414×**（5/5 更快，范围 3.389–3.455×），耗时降低 **70.71%**。新版仍用同批 SQLite 的 **16.22 倍**时间，未超过 SQLite 或原生 DEF。原生 DEF writer 不显式 fsync；此表比产品命令，不主张它们有相同的掉电保证。
- **读取**：DuckDB 配对旧／新中位 **0.998×**，两轮略快、三轮略慢。Appender 没有修改 reader，没有测得稳定读收益。

- **为何能省工作**：独立引擎探针加逐表计数显示，同样 34,358 行，旧版执行 34,358 次单行预编译 INSERT，新版是 **0 次单行预编译 INSERT、6,962 次非空 Appender flush**（平均 4.94 行/批）。flush 不是事务提交，也没有取消约束检查。不能合并所有调用：例如 2,604 个 Instance 由原 writer 逐根同步插入，每次成功返回前该根必须已可见。[实测次数](../../test/core_relational/results/append-calls.json)
- **是否写对**：逐表双向 `EXCEPT ALL` 无差异，列、约束、索引一致；真实重复键导致失败，独立重开后 41 表均为零行。15/15 个 DEF fixture（含 routed）写后重开导出与直接 iDB 导出**逐字节一致**，未用顺序规范化。[内容及失败审计](../../test/core_relational/results/20261130-7e35b3c1/check/manifest.json) · [逐例证据](../../test/core_relational/results/20261130-7e35b3c1/cases/cases.tsv) · [复现命令](../../test/core_relational/README.md)
- **core 验收**：[四配置 CTest](../../core/md/experiments/relational-appender-20261130/ctest.md) 196/196；[单独的 ASan/UBSan/LSan](../../core/md/experiments/relational-appender-20261130/sanitizer.txt) 3/3。这里只报告关系后端；不将单个设计的耗时推广成所有 EDA 设计的上限。

## 6. 普通 Net 嵌套：与同一 DuckDB 程序的关系表对比

两边都用 core Appender 写、Ordered 读；唯一切换的是普通 Net 的布局。关系版把根和后代放在 8 张表；嵌套版把 7 条子路径放进同一 Net 行的 `LIST/STRUCT`。Pin/Via 引用仍按标识恢复，不复制被引用的 iDB 对象。其余 root、adapter 读写调用、建表和 design 事务不变。根 PK 仍由数据库强制；嵌套子元素的局部键由 EDADB writer 校验，不等价于对任意外部 SQL 强制子表 PK/FK。[实现入口与边界](../../core/md/duckdb-relational-cpp-api-plan.md) · [复现步骤](../../test/core_nested/README.md)

固定单核、DuckDB 一线程，各路线轮换串行，计完整读与首次写入新库，读后 DEF 对照不计时。两个 Sky130 GCD 输入：filler 为 726,155 B，routed 为 616,168 B；**两者都不是放大生成的数据**。下文的“加速”是同一设计、同一轮关系版耗时除以嵌套版耗时，而不是从两个批次挑最好样本。

| 实现 | filler 完整读 ms | filler 完整写 ms | routed 完整读 ms | routed 完整写 ms |
| --- | ---: | ---: | ---: | ---: |
| 原生 iEDA DEF 文本 | 75.05 | 8.55 | 63.65 | 7.63 |
| SQLite 关系表，Ordered 读 | 126.34 | 392.34 | 114.73 | 372.84 |
| DuckDB 全关系表，Ordered 读、Appender 写 | 268.74 | 7,281.11 | 251.32 | 5,892.57 |
| DuckDB 仅普通 Net 嵌套，Ordered 读、Appender 写 | **171.73** | **4,906.23** | **153.01** | **3,512.83** |

每格为正式 6 轮中位数，另有 1 轮预热。**读：** 相对同程序关系版，filler 配对加速 **1.57×**、routed **1.63×**。**写：** 分别加速 **1.48×、1.67×**（耗时降低约 33%、40%）。四组都是 6/6 更快。**仍未超过 SQLite**：嵌套读用时是 SQLite 的 1.36×、1.33×，写是 12.52×、9.41×；也未超过原生 DEF。不能将普通 Net 的收益推广到任意 root。[原始时间与峰值 RSS](../../test/core_nested/results/samples.tsv) · [配对统计](../../test/core_nested/results/summary.json)

**为什么能变快？** filler 独立探针记录的 Net 读取由 8 次 SELECT 变为 1 次。写同一对象图，整库物理行从 34,358 降到 4,928，非空 Appender flush 从 6,962 降到 3,523；两边均未逐行执行预编译 INSERT。根和后代一起追加，不再为它们重复存父键、逐表写入和读取。文件从 16,527,360 B 降至 11,808,768 B。flush 是把缓冲交给引擎，不是一次事务提交。[原始计数与 SQL](../../test/core_nested/results/counts.json)

**省在哪里，下一步做什么？** 另开进程测 filler 的 3 对阶段时间（ms，中位数；不与正式样本相减）。**读**：Net 查询、恢复及组装由 **129.95 → 34.88**，Instance 为 **39.94 → 39.74**。**写**：Net 转换及写入由 **3,310.23 → 1,164.62**，design 提交由 **486.42 → 264.53**；未改布局的 Instance 仍为 **3,125.37 → 3,136.93**。因此不应直接把所有类嵌套化：下一项先单测 2,604 个 Instance 在同一事务内逐根 flush 与有界批写的差异，并检查失败回滚与调用方所需的可见性。[分阶段原始数据](../../test/core_nested/results/stages.tsv)

**读写内容是否一致？** filler 和 15 个回归输入均在新进程重开，两种布局导出的 DEF 与原生基准逐字节相等。另对 filler、routed 和 net_branches 的真实 iDB 引用做断言，分别对照 1,784、1,784、1,787 条对象图记录；独立 SQL 展开 7 条 Net 子路径并检查全部表，双向行差均为零。在第二个 Net 批次写入后注入故障，重开关系版 41 表、嵌套版 34 表均为零行；新文件重试与正常数据库相同。[逐例验证](../../test/core_nested/results/check/manifest.json) · [逐表行差](../../test/core_nested/results/check/filler-storage.json) · [构建指纹](../../test/core_nested/results/build.json)

## 7. 普通 Net 保持嵌套，仅改变 Instance 写入批次

**改动与边界。** 第 6 节中，filler 的 2,604 个 Instance 仍逐根写，每次返回前 core 都要 flush。整库保存的这段循环只读取已有 iDB 对象，不查询部分写完的 Instance。于是 [Instance writer](../../../manager/builder/def_builder/def_write_edadb.cpp#L395) 改为每次构造至多 128 个 Shadow，沿用原始全局下标，调用已有的 `insertVector(shadows, false)`。窗口内 Shadow 不复制、不扩容；成功后同连接可以查询整批，失败由外层 design 事务回滚。**单对象接口仍是立即可见**；没有在 core 偷偷推迟原 `insert()` 的 flush。128 是本次验证的上限，不代表最佳批量。

两款 DuckDB Release 程序复用相同 core、schema、reader 和链接输入，仅替换 writer 对象文件。两边都以嵌套 Net、关系型 Instance、Ordered 读取运行，不是用旧逐行 SQL 与 Appender 对比。读取用新进程恢复完整 iDB；写完整新文件且含提交。每组预热一对，正式六对 AB/BA 串行、固定同一逻辑核；正式计时不加载探针。[复现与证据入口](../../test/instance_window/README.md)

| 输入 | 逐根写 ms | 128 行窗口写 ms | 写配对加速 | 原读 ms | 候选读 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| filler，2,604 个 Instance | 4,907.79 | **1,844.58** | **2.70×** | 171.39 | 173.03 |
| routed，1,460 个 Instance | 3,518.29 | **1,797.75** | **1.96×** | 153.22 | 153.55 |

**写入：** 两个设计各 6/6 对更快；按轮配对，完整写耗时分别降低 **62.95%、48.92%**。写进程峰值 RSS 中位数分别为 283.7 → 283.0 MiB、280.7 → 279.9 MiB，未观察到进程峰值增加。**读取：** 未换读算法，候选配对耗时分别增加约 1.09%、0.23%，不宣称读加速。此次正式 A/B 没有重跑原生 DEF；第 6 节的 SQLite、原生 DEF 只作独立批次参照，不据此计算配对收益。[原始时间](../../test/instance_window/results/formal/samples.tsv) · [逐轮比值](../../test/instance_window/results/formal/summary.json)

**为什么快、还差在哪里？** 独立三对阶段诊断中，filler 的 Instance 写入从 **3,121.69 → 41.22 ms**，而普通 Net 为 **1,162.46 → 1,166.43 ms**、design 提交为 **272.60 → 272.00 ms**。收益来自少做表级 flush，不是少提交事务，也不是 Net 变快。完整写仍约 1.8 秒，未达到 SQLite 或文本的水平。下一个候选是普通 Net：其现有嵌套 `insertRange` 仍逐根 flush，**只在 adapter 把 Net 装进 vector 不够**。应先在 core 对显式批量入口验证多根共用 DataChunk，并限制单批后代数据量；不要改变单根插入的可见性。[分阶段原始数据](../../test/instance_window/results/stages/stages.tsv)

独立 DuckDB 引擎探针记录到：filler 的 Instance 从 **2,604 次 × 1 行**变为 **20 次 × 128 行 + 1 次 × 44 行**（21 次）；routed 从 1,460 次变为 12 次（最后 52 行）。总行数没有减少，两版都不是单行 prepared INSERT。[原始 flush 计数](../../test/instance_window/results/flushes.json)

**SQLite 不建议照搬。** 独立 filler 对照中，原版和窗口版完整写中位数为 **492.02、564.60 ms**；按轮计算窗口／原版的中位数 **1.045×**，六对里四对更慢，提交波动明显，不能把两列中位数的差都归因于 Instance。另开四对阶段诊断，Instance 本身为 **11.27 → 14.44 ms**，四对都变慢。SQLite 的 `insertVector` 仍逐行执行，按窗口重建写入操作器并未省下 DuckDB 式的逐根 flush。**本分支是已验证的 DuckDB 候选，不应据此将窗口策略作为 SQLite 的默认优化。** [完整写样本](../../test/instance_window/results/sqlite-writes.tsv) · [分段样本](../../test/instance_window/results/sqlite-stages.tsv)

**验收。** DuckDB 的 16 个输入重开后均与原生 DEF 逐字节一致；其中 filler、routed、含非空 Halo/RouteHalo 的 fixture 还逐表验证了相同 schema 和 34 表双向零行差。第二批 128 行已进入事务后注入故障，Tcl 报错，独立重开 34 表全空，重新写入成功。[DuckDB 验收](../../test/instance_window/results/duckdb-check.json) · [同事务内可见性单测](../../test/instance_window/results/core-visibility.ctest)。SQLite 三个输入也通过了 41 表逐行及外键检查；独立故障测试确认同进程回滚、重试和完整导出。[SQLite 对照](../../test/instance_window/results/sqlite-check.json) · [回滚](../../test/instance_window/results/sqlite-rollback.json)

<a id="net-window"></a>

## 8. 普通 Net 嵌套批写：同一格式，由逐根 flush 改为多根共用 DataChunk

**结论：完整写入约快 2.5 倍，完整读取基本不变。** A 是第 7 节已验收的 Instance 批写版本；B 只改变普通 Net 向 DuckDB 交付数据的批次。两边均为 Instance 每批至多 128 行、Net 每根一行嵌套 LIST/STRUCT、34 表、Ordered 读，建表和 design 提交策略相同。比较的是两份真实 Sky130 GCD 阶段文件，不是两个独立芯片设计。cherry13、CPU 2、DuckDB 一线程；每份输入预热 1 对、正式 6 对轮换串行，完整写入新库，在新进程完整读取 iDB。[原始样本与 RSS](../../test/net_window/results/formal/samples.tsv) · [每对加速比](../../test/net_window/results/formal/summary.json) · [构建及复现](../../test/net_window/README.md)

| 输入（字节） | A 完整写 ms | B 完整写 ms | 写配对加速 | A 完整读 ms | B 完整读 ms | 读配对加速 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| filler（726,155） | 1,877.88 | **786.78** | **2.48×** | 172.71 | 171.57 | 1.005× |
| routed（616,168） | 1,855.50 | **735.59** | **2.51×** | 153.97 | 153.16 | 1.005× |

- **写入：** 两份输入均 6/6 对更快，同轮耗时分别降低 **59.65%、60.15%**。每份都写 677 个普通 Net，A 做 677 次非空 flush，B 只做 **11 次（10×64 + 37）**。减少的是向引擎提交一批行的次数，不是数据行数、事务次数或索引约束。普通单根 `insert()` 的立即可见性不变。
- **读取及内存：** 未改 reader、schema 或交付顺序。两份输入的读时间变化均不足 1%，不据此声称读优化。整进程写峰值 RSS 中位数（A → B）：filler **283.0 → 282.2 MiB**，routed **279.6 → 279.8 MiB**；读峰值分别为 278.5 → 278.3、278.2 → 278.6 MiB。两版数据库文件均为 11,808,768 B。每批 64 根、达到约 1 MiB 逻辑编码量也提前刷；阈值按完整根检查，不是单个超大 Net 或进程的内存硬上限。
- **正确性：** 16/16 输入均与原生导出逐字节相等，实际 iDB 的反向引用和 VirtualPoint 记录也一致；每个输入的 34 表逐表双向行差均为零。故意在第二批 64 根写入引擎后报错，重新打开已建好的 34 表均为空，重试成功。SQLite 三个输入的 41 表（含 rowid）、导出与已验收版本一致；关闭嵌套开关，DuckDB 关系表的 filler 对照也无行差。[DuckDB 探针与回滚](../../test/net_window/results/duckdb-check.json) · [SQLite 逐行对照](../../test/net_window/results/sqlite-instance-control.json) · [DuckDB 关系表对照](../../test/net_window/results/duckdb-relational-guard.json)

**时间省在哪里？** filler 另跑 3 对阶段诊断（A → B，中位数）：普通 Net 转换及写入 **1,165.91 → 40.90 ms**，Instance **41.07 → 40.95 ms**，design COMMIT **336.41 → 341.04 ms**。读侧 Net **34.77 → 34.48 ms**。因此主要收益是写同一批 Net 时少做非空 flush，不是少做 COMMIT，更不是读取变快。阶段取自独立运行，不与正式总时间相减。[分段原始样本](../../test/net_window/results/stages/stages.tsv)

**下一步：不扩大 Net 批量，先测 Pin 与提交。** 候选的 filler 写阶段中，design COMMIT 约 **341 ms**，Pin 转换及写入约 **188 ms**，都远大于 Net 的 **41 ms**。先保持持久性和一笔 design 事务，区分提交内部工作与等待；再通过独立探针确认 Pin 的 flush 分布后决定是否批写。第 6 节独立参照中，filler 的 SQLite 关系写为 **392.34 ms**、原生 DEF 写为 **8.55 ms**；本轮没有重新配对两者，现有数据不能宣称已超过 SQLite 或文本，也不能把 64 根当作理论最优。

<a id="pin-batch"></a>

## 9. Pin 保持关系表：哪些写入工作可以省掉？

**保留 Pin 批写：两份输入完整写入的配对耗时均降低约 26%，没有读加速。** cherry13、固定 CPU 2、DuckDB 一线程；相同 iDB 写新库（含建表及提交），新进程用 Ordered 完整恢复。每份输入预热 1 对、正式 6 对 A/B 交替串行，正式计时无探针。下表时间为各版中位数；加速比先在同一对内算 A/B，再取中位数，不用表中两列直接相除。

| Sky130 GCD 输入（字节） | A 完整写 ms | B 完整写 ms | 写加速；B 更快对数 | A 完整读 ms | B 完整读 ms | 读加速 |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| filler（726,155） | 724.10 | **519.70** | **1.357×**；5/6 | 171.74 | 172.60 | 0.997× |
| routed（616,168） | 653.30 | **478.54** | **1.361×**；6/6 | 152.80 | 153.72 | 0.994× |

写入配对耗时分别降低 **26.27%、26.54%**，不是每轮都赢：filler 一对为 800.91 → 865.98 ms，该样本保留。两份输入是同一芯片的两个真实阶段；两版各库均为 11,808,768 B。整进程写峰值 RSS 中位数分别为 282.3 → 282.5、279.8 → 279.3 MiB。[逐轮读写及 RSS](../../test/pin_batch/results/formal/samples.tsv) · [配对统计](../../test/pin_batch/results/formal/summary.json) · [构建与复现](../../test/pin_batch/README.md)

**只改一个变量。** A 是第 8 节已验收的 Net 批写程序；B 在此基础上让顶层 I/O Pin 共用 EDADB 的 DuckDB 写入缓冲。两份输入各有 56 个 I/O Pin，原本每写完一个 Pin，就要把 Pin、Port、LayerShape、Rect 四张表各刷一次。两版的行、外键和事务相同；B 按父表先于子表刷入，达到 2,048 个物理行或该族结束时才刷。两份真实输入的非空 flush 均从 **224 次降为 4 次**。这里的 flush 是把缓冲交给引擎，不是提交事务或同步文件。[生产代码差异](../../test/pin_batch/results/production.diff) · [逐表行数和 flush](../../test/pin_batch/results/check/README.md)

**时间省在哪里？** filler 另跑 3 对阶段计时，中位数 A → B：Pin 转换及写入 **186.93 → 8.41 ms**，Net **40.87 → 40.78 ms**。同组 design COMMIT 为 **284.45 → 362.94 ms**，没有随 flush 减少而缩短。不能把不同运行的阶段中位数与正式命令时间相减。[阶段原始数据](../../test/pin_batch/results/stages/stages.tsv)

**design COMMIT 为什么仍贵？** filler 另跑精确到 DuckDB `Connection::Query("COMMIT;")` 的独立诊断，每版 3 次。A → B：墙钟 **332.41 → 328.84 ms**；调用线程 CPU **87.86 → 88.30 ms**；扣除 CPU 和运行队列等待后，估计在 `fsync` 内阻塞 **244.21 → 240.52 ms**。两版每轮同为一次 WAL、两次主库同步；候选的引擎栈显示三次都在 checkpoint 路径。候选约 73% 的提交时间在同步调用内等待，不等于纯介质延迟。未关闭同步，未将提交推迟到计时之外。[边界、调用栈和复现](../../test/pin_batch/commit_report.md) · [原始样本](../../test/pin_batch/commit_results/samples.tsv)

**正确性门槛。** 16/16 份输入均独立读回，与原生 DEF 逐字节一致，通过 iDB 对象图断言，各自 34 表与 A 双向行差为零。在同一 design 事务内，分别于真实输入的末级表 flush 后、压力输入的第二整批（累计 4,096 行）flush 后注入错误；两个失败库重开均为 34 表零行，正常重试成功。未改普通单根 `insert()` 的返回可见性，SQLite 仍逐根写，三份输入的 41 表（含 rowid）、导出和外键检查无差。[DuckDB 验收](../../test/pin_batch/results/check/README.md) · [core 合约](../../test/pin_batch/results/core-release.ctest) · [SQLite 验收](../../test/pin_batch/results/sqlite-check.json)

**决策：保留批写，不把 Pin 改成嵌套格式。** 按 B 的三个阶段样本逐轮算，即使 Pin 写入变成零、其他阶段完全不变，也只能再省完整写入的 **1.37%–1.68%**；这是对 Pin 这一阶段的上限，不是引擎的理论极限。下一步只查 checkpoint 的 WAL 和主库实际写出多少数据，以及能否在同样的持久性、关闭和重开条件下减少这些写入。本轮没有同批重测 SQLite 或原生 DEF，不能据此宣称超过两者。

<a id="connection-options"></a>

## 10. 不逐个改 iDB 类：在 DuckDB 连接上验证两项优化

这一轮的对照是第 9 节已验收的 Pin 批写版。**影响所有表的机制放在 EDADB，而不是放进 15 个 DEF root writer。** 文件块和工作线程是数据库实例的配置，和操作哪张表无关。批量交付也已有共享入口：已有对象用 `insertVector`，流式生成 Shadow 用 `insertGenerated`，后者已由 Net 和 Pin 共用。不能让普通单根 `insert()` 悄悄延迟可见性；也不能从 C++ 的指针或 vector 自动断定子对象是独占还是对已有对象的引用。原有顺序、归属与引用仍由映射及 adapter 恢复，**通用存取不等于全部改为嵌套格式**。

例如现有 [Pin 映射](../../idb/edadb_idb_schema.h) 已将 `_io_term_sd` 存成子结构，将 `_net_name_sd` 存成对 Net 的引用键。core 可以按现有映射遍历，不需要硬编码“这是 Pin”，也不需要给所有类再加一套标记。读回时只有 adapter 知道如何把名字解析为**现存的同一个** iDB Net。写入侧还显式逐根调用的 [SpecialNet](../../../manager/builder/def_builder/def_write_edadb.cpp#L725) 若有切换需求，可复用相同批写入口，不必新增另一个 DuckDB writer；上一轮三个 filler 样本里，即使把整个 SpecialNet 写阶段消掉，也只占完整写的 3.04%–3.74%，不是这轮优先项。

**候选一：减小新文件的物理块。排除，不进入生产。** 同一份 filler、同一 schema，默认 256 KiB 块生成 11,808,768 B；128/64/32/16 KiB 分别生成 6,303,744 / 3,747,840 / 2,797,568 / 2,240,512 B。文件变小并不证明完整保存更快、更可靠：

- 默认块下，filler 的 design COMMIT 向主库写入 **11,800,576 B** 后做两次主库同步；最终关闭不再写主库。64 KiB 时，design COMMIT 向 WAL 写 **1,455,662 B**；最终关闭才向主库写 **3,739,648 B** 并同步两次。原先的 Tcl 命令计时不包含这次关闭，不能拿命令提前返回冒充完整保存加速。这些是系统调用写入字节，不是设备物理写放大。[逐阶段 I/O](../../test/storage_block/io_report.md)
- 16 KiB 的正常产品未通过完整回归。64 KiB 在跨批回滚后的**无故障正常重写**仍不能正常退出；另外在同一合法压力输入上，不加载探针、不注入故障，逐个写新库，32/64/128 KiB 均未正常退出，256 KiB 对照通过。不更改引擎或屏蔽失败，不发布小块开关。这是当前 1.5.6 产品与这些输入的结论，不是所有 DuckDB 小块文件必然失败。[逐档退出状态](../../test/storage_block/evidence/stress.json) · [文件大小](../../test/storage_block/evidence/sizes.json) · [官方块大小说明](https://duckdb.org/docs/1.5/configuration/pragmas#block-sizes)

**候选二：在打开数据库前兑现调用方要求的线程数。** A、B 真正执行 SQL 时均为 1 线程。A 先用默认配置打开引擎，再在 adapter 运行 `SET threads=1`，观察到先创建 39 个 worker 又将其收回。B 将同一请求传给构造函数，实测在这两个位置均为 0 次；没有更改数据库块、同步设置、SQL 或 adapter。未请求限制线程数的调用方没有这笔可消除的成本。是否保留以无探针整库时间为准，不以线程计数代替性能。[真实产品计数](../../test/storage_block/read_scout_product.md) · [双向兼容与回滚](../../test/storage_block/evidence/check/README.md)

**正式结果：提前设线程能稳定改善读，但未达本轮保留门槛。** 每份输入预热 1 对、正式 6 对交替串行，CPU 2；A、B 均为默认 256 KiB 块。完整耗时从放行同步命令到进程正常退出，包含关闭；不含 LEF 加载、写前 DEF 解析，读后 DEF 验证另起进程。每列是各版中位数；降低比例以 A 为分母，按对计算再取中位数。

| 输入 | 完整读 A → B（ms） | 读耗时降低 | 完整写 A → B（ms） | 写耗时降低 |
| --- | ---: | ---: | ---: | ---: |
| filler | 194.03 → 179.08 | 7.96%（6/6 对更快） | 594.19 → 574.81 | 1.82%（4/6） |
| routed | 175.51 → 162.27 | 7.63%（6/6 对更快） | 611.26 → 597.84 | 5.60%（4/6） |

若只计原 Tcl 读命令，filler **171.44 → 153.71 ms（−10.55%）**，routed **153.42 → 137.22 ms（−10.69%）**；它与“包含关闭”是两个口径，不能混算。默认块的候选在 filler 的最终关闭没有额外主库/WAL 写入。16/16 例跨版本读回与原生 DEF 一致，对象图及 34 表对照通过；两类失败均回滚且正常重试成功。[逐轮样本](../../test/storage_block/results/formal/start-one-formal-final/samples.tsv) · [配对结果](../../test/storage_block/results/formal/start-one-formal-final/pairs.tsv) · [从代码到复现](../../test/storage_block/README.md)

**决策与停止依据。** 本轮筛选线是两份输入在同一项**包含关闭**的完整读或完整写均至少省 10%，且正确性通过。小块未过正确性；提前设线程有可复现的读收益但未过这条性能线。二者均只留实验补丁，不改变 EDADB 或 iEDA 产品代码；继续使用第 9 节版本。另一个通用方向是减少取值时重复构造 DuckDB `Value`：实际计到 filler/routed 各 68,810 / 47,074 次判空，但 Instance 投影的独立小实验只省约 3.5 / 1.9 ms，尚未证明完整读有足够收益，本轮不改全局 reader。[计数、微基准与限制](../../test/storage_block/read_scout.md)。这些结果不证明其他输入或未来布局没有优化空间。

<a id="nested-inline"></a>

## 11. 同一套 DuckDB 嵌套遍历：普通 Net 与 Pin

**比较对象。** 两组使用同一新版程序、同一批量 Appender、同一设计事务、相同 Ordered 读。A：Net 嵌套、Pin 走已经批写的关系表（全库 34 张表）。B：Net 不动，只把 Pin → Term 下的 Port、LayerShape、Rect 收进 Pin 行（全库 31 张表）。根标量、Pin 引用的 Net 名及位置仍保留。不是把 Net 实体复制进 Pin。另跑旧程序的 A 布局作回归对照。

**为什么把关库计入写入。** 首版在部分输入上已经打印写成功，但进程退出时 DuckDB checkpoint 崩溃。同一诊断程序、同一输入，只切换是否提前关闭，得到退出码 `−11`（留下 WAL）和 `0`（无残余 WAL）。因此文件写入口在返回前关闭自己打开的 DuckDB 连接，不关闭调用者的连接；不改变事务数、同步配置或 SQLite。只比较旧、新 Tcl 命令时间会漏掉旧程序在退出时支付的关闭成本。[单变量诊断](../../test/nested_inline/results/close-control.json) · [代码与复现入口](../../test/nested_inline/README.md)

**正确性。** 新程序通过 16/16 个产品用例：重开后对照原生 DEF 和 iDB 对象关系，将 Pin 的 LIST 展开，与关系版按完整父键、位置、值双向比较；另外检查了空 Port 集合、多 Rect、两次故障回滚及重试，针对原先失败的场景再跑 16 次全部通过。普通 Net 的旧嵌套文件可双向读回；这不表示旧程序能读新增的 Pin 嵌套文件。core：DuckDB Release 55/55、SQLite Release 45/45、DuckDB 专项 sanitizer 3/3。[core 证据](../../test/nested_inline/results/core-tests.json) · [两仓库版本与实际源码指纹](../../test/nested_inline/results/build-id.json)

**完整读写（ms，越小越好）。** cherry13、Release、热缓存、固定 CPU 2；DuckDB 打开后设置会话为 1 线程。每份输入预热一组，正式六组轮换三种实现的全部次序。计时从放行读／写命令到正常进程退出，包含关闭，不含准备期间的 LEF 加载、写前 DEF 解析或读后 DEF 校验。前三列取各组中位数；末列先在同轮算 B/A 再取中位数，因此不等于两列中位数直接相除。

| 输入／操作 | 旧版：仅 Net 嵌套 | 新版 A：仅 Net 嵌套 | 新版 B：Net＋Pin 嵌套 | B 相对 A 的配对耗时变化 |
| --- | ---: | ---: | ---: | --- |
| filler 读 | 194.536 | 195.041 | 188.793 | −2.61%，6/6 更快 |
| routed 读 | 175.960 | 176.029 | 170.284 | −3.25%，6/6 更快 |
| filler 写 | 555.807 | 559.007 | 590.163 | +5.57%，5/6 更慢 |
| routed 写 | 524.682 | 526.923 | 607.540 | +15.30%，6/6 更慢 |

- **读取：** 少读三张 Pin 子表有可重复的小幅收益，不是整库两位数提速。两份真实 DEF 同为 56 个顶层 Pin，各恢复 56 个 Port、56 个 LayerShape、56 个 Rect，不能据此推断大型 Pin 集合的结果。
- **写入：** A 已经批写 Pin，不是每个孩子单独提交。B 不必写三张子表，却仍要构造 LIST/STRUCT、提交事务并完成关库。两份输入的数据库均从 11,808,768 B 降到 9,711,616 B，但更小不等于更快。本轮没有把增加的毫秒数独立归因给编码、压缩或 checkpoint。
- **取舍：** 保留共用遍历，默认不强制 Pin 嵌套。若使用第 9 节的 Net 嵌套配置并优先考虑写入，继续只选 `iNetSD`；更看重完整读取或文件空间时，可显式选 `iNetSD,iPinSD`。旧、新程序在同为 A 的布局下，四项完整操作的配对中位差异均不到 1%；不是统计等价证明。本轮未重测 SQLite 或文本，不以历史成绩计算同批加速比。

[逐轮原始时间](../../test/nested_inline/results/formal/nested-inline-v2-formal-3way/samples.tsv) · [配对统计](../../test/nested_inline/results/formal/nested-inline-v2-formal-3way/summary.json) · [产品验收](../../test/nested_inline/results/check/v2/summary.json) · [连接所有权](../../test/nested_inline/results/connection-ownership.json)

### 11.1 为什么 Pin 嵌套写得更慢？

**Pin 自己写得更快；慢的是把整份设计持久化。** 第 11 节无探针正式实验中，仅把 Pin 从批写关系表换成嵌套，整库写入在 filler／routed 上慢 **5.57%／15.30%**。为定位原因，在同一 V2 二进制、同一输入和默认 16 MiB checkpoint 阈值下另测：每份输入预热 1 对、正式 4 对，AB/BA 交替，各用新进程写新文件。下表分母是各自的 **Tcl 写命令**（含关库，不含进程退出），百分比为四轮阶段总时间／四轮命令总时间。各行互斥，不能和上一批正式中位数相减。

| 写入阶段，占各自命令时间 | filler：关系 Pin | filler：嵌套 Pin | routed：关系 Pin | routed：嵌套 Pin |
| --- | ---: | ---: | ---: | ---: |
| 初始化、建表及 schema 提交 | 20.1% | 19.6% | 20.9% | 18.6% |
| **Pin 转换及写入** | **1.5%** | **0.5%** | **1.5%** | **0.5%** |
| 其余数据写入（不含 design 提交） | 20.6% | 18.1% | 17.2% | 16.1% |
| design 提交 | 55.7% | 16.1% | 58.3% | 15.7% |
| 其余（含关库、命令包裹开销） | 2.0% | 45.7% | 2.0% | 49.1% |
| 写命令均值 | 543.70 ms | 618.83 ms | 549.49 ms | 587.16 ms |

- 每份输入只有 56 个 I/O Pin。关系版已批写，不是逐个子对象提交。改成嵌套后，Pin 阶段均由约 **8.4 降至 3.1 ms**；即使该阶段变为零，也只能再省嵌套版约 **0.5%**。
- **落盘路径变了。** 每个正式样本中，关系版的 design 提交内有 3 次 `fsync`（WAL 一次、主库两次），提交后 0 次；嵌套版提交内只有 WAL 一次，提交后又有 3 次（WAL 一次、主库两次）。含建库及 schema，整次写入由 **5 次变 6 次**。只计 COMMIT 会误判嵌套版大幅提速。
- **能归到同步等待多少？** 对成功的主库/WAL `fsync` 按调用入口到返回计时，已核对全部来自命令线程。filler 两版 **272.89 → 342.93 ms**，增加 **70.04 ms**，约为本组总增量 75.13 ms 的 **93%**；routed **298.22 → 327.66 ms**，增加 **29.44 ms**，约为总增量 37.67 ms 的 **78%**。这是差额占比，**不能再加到上表**；也不是说某一次同步独占该差额，或把其余时间都归为压缩。

[阶段原始样本](../../test/nested_inline/results/write-cost/stages.tsv) · [逐样本同步次数与提交后耗时](../../test/nested_inline/results/write-cost/sync.tsv) · [诊断脚本](../../test/nested_inline/write_cost.py)

### 11.2 能否优化：不改 Pin，只改 checkpoint 触发阈值

在同一 V2 二进制做 **2 种 Pin 布局 × 2 个阈值** 对照。仅在测试连接初始化时设置并读回 `checkpoint_threshold`；不关闭同步，不减少事务，不把关库移出计时。每份新库一个新进程，LEF 和 iDB 准备并行；全部就绪后，在 CPU 2 上依次计时写入。每份输入预热 1 轮、正式 4 轮，平衡四种配置的运行位置。下表是各自 Tcl 写入中位数；百分比先按轮配对再取中位数。

| Sky130 输入 | 关系 Pin：16 MiB | 嵌套 Pin：16 MiB | 关系 Pin：1 MiB | 嵌套 Pin：1 MiB | 嵌套自身：16 → 1 MiB | 同为 1 MiB：嵌套相对关系 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| filler | 586.89 ms | 658.09 ms | 581.80 ms | **538.65 ms** | **−17.16%**，3/4 更快 | **−7.36%**，3/4 更快 |
| routed | 560.08 ms | 626.99 ms | 565.06 ms | **530.83 ms** | **−15.74%**，4/4 更快 | **−5.85%**，4/4 更快 |

在另开的两个嵌套新库上复核：1 MiB 时，design 提交内恢复为 3 次同步，提交后为 0 次；全程从 6 次降回 **5 次**，两库均可在独立进程恢复出与原生导出相同的 DEF。**这是改变落盘时机，而不是放弃持久性或加速了字段编码。** 这些计数不能反推出引擎内部的精确 WAL 估算值。

**为什么 Net 获益大，Pin 在默认配置反而拖慢整库？** filler 的 677 个普通 Net 有 29,430 条子表记录（其中 8,997 个 Segment、14,256 个 Point）；嵌套后这些值仍保存，但不再逐行维护子表及父键。第 6 节的 Net 写阶段从 3,310.23 降到 1,164.62 ms。相比之下，56 个顶层 I/O Pin 只有 168 条子记录（56 Port、56 LayerShape、56 Rect），且关系版早已把四张表各批写一次。嵌套 Pin 的局部净收益只有约 5.3 ms。两处不在同一批程序上比较，更不能把前者解释成 Net 这个类天然适合嵌套。

**直接观测 DuckDB 1.5.6 的提交判定。** 保持产品、事务和数据不变，在新进程的 design COMMIT 内记录原函数的输入及返回值；每格 1 次，只看判定和同步次数，不用探针计产品时间。该分支比较的是“已有 WAL 字节＋本事务估算字节”，不是最终文件大小。[引擎判定源码](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/storage_manager.cpp#L713-L724)

| 输入 | 关系 Pin：估算总量／16 MiB 判定 | 嵌套 Pin：估算总量／16 MiB 判定 | 仅将嵌套阈值降到 1 MiB |
| --- | --- | --- | --- |
| filler | 17.75 MiB，触发 | 13.99 MiB，不触发 | 仍是 13.99 MiB，触发 |
| routed | 17.60 MiB，触发 | 13.84 MiB，不触发 | 仍是 13.84 MiB，触发 |

filler 再分别追踪一次逐表估算：两布局的事务估算相差 3,940,888 B，其中 **3,932,040 B（99.8%）来自索引内存估算项**。这解释了为什么少了 3 张小表就跨过阈值；**不是**说索引占了 99.8% 写入时间，也不是实际写了这么多 WAL。默认设置下嵌套版因此先同步 WAL，再在关库时 checkpoint；1 MiB 恢复提交时 checkpoint，整次同步由 6 次回到 5 次。[逐组原始字节及返回值](../../test/nested_inline/results/write-cost/decision.tsv) · [只转发原调用的探针](../../test/nested_inline/checkpoint_decision.cpp) · [DuckDB 逐表估算源码](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/local_storage.cpp#L88-L121)

建议仅把较小阈值作为 **EDADB 自己新建、独占写入的 DuckDB 快照**的候选配置，不改 Pin adapter。该设置是数据库实例级 `GLOBAL`，不是单表开关；长连接、增量写或并发提交可能更频繁地触发 checkpoint。推广前应在另一规模设计上复测完整写入、失败回滚和并发延时。不把 1 MiB 当作普适最优值。[DuckDB 1.5 配置说明](https://duckdb.org/docs/1.5/configuration/overview)

[四组逐轮写入](../../test/nested_inline/results/write-cost/threshold.tsv) · [逐库内容审计](../../test/nested_inline/results/write-cost/threshold-audit.json) · [独立恢复和同步记录](../../test/nested_inline/results/write-cost/threshold-native-check.json) · [阈值对照脚本](../../test/nested_inline/checkpoint_trial.py)。复现：在本测试目录分别运行 `python3 -B write_cost.py /tmp/pin-cost-new` 和 `python3 -B checkpoint_trial.py /tmp/pin-threshold-new`；需要本机归档中指定的二进制与基线数据，输出目录须不存在。同一进程反复保存导致部分内部键与基线不等的试跑已排除。

<a id="all-nested"></a>
## 12. DuckDB：全部集合嵌套，首次保存只提交一次

**改了什么。** EDADB 根据 `table4class` 的映射识别集合，包括藏在内联对象里的集合；不用逐个修改 iDB 类。新 DuckDB 文件默认每个 root 类型一张表、每个 root 对象一行，有集合就用 `STRUCT` 中的 `LIST` 随本行写入并读回，不再访问独立子表。跨对象引用仍保存引用字段，不复制目标对象。无子集合的 Design、Row、GCellGrid、Instance 仍是标量行；不为它们增加空 `LIST`。这不是把整个设计塞进一行，也不是 Parquet。[布局判定](../../core/include/edadb/backend/duckdb/DbNestedLayout.h) · [集合识别](../../core/include/edadb/backend/duckdb/DbNestedFields.h)

**事务边界。** 仅对 iEDA 自己打开的、调用方独占的全新 DuckDB 快照路径，默认将建表、写全部 root、刷完 Appender 放在同一事务内，然后提交并关库；失败回滚。已有库和借用连接不套这条策略，SQLite 不变。读旧关系库或混合库时以实际表结构为准，不要求读者设置写入开关。一次 `COMMIT` **不等于**一次文件写或一次 `fsync`。[接入位置](../../../manager/builder/def_builder/def_write_edadb.cpp) · [建表事务](../../idb/edadb_idb_init.cpp)

| DuckDB 新库的写入设置 | 物理布局 | 重开读取 |
| --- | --- | --- |
| 不设置 `EDADB_DUCKDB_NESTED_ROOT` | 全嵌套：15 张 root 表，11 张带集合载荷 | 从本行读集合，无独立子表 |
| 设为 `iNetSD,iPinSD` | 旧混合方案：31 张表，仅 Net、Pin 嵌套 | 两种格式按表识别 |
| 显式设为空字符串 | PK/FK 对照：41 张表，含 26 张子表 | 从关系表恢复 |

三种布局都保留 root 业务键；嵌套布局不再提供可独立用 SQL 更新的子表行。`IEDA_EDADB_SNAPSHOT_TXN=split` 仅用于恢复双事务对照；产品未降低持久性，也未把 checkpoint 默认阈值改成 1 MiB。

**怎么比。** 同一 Release 程序、Sky130 filler 与 routed、DuckDB 单线程。固定事务和阈值比较布局；固定布局和阈值比较单／双事务；固定布局和事务比较 checkpoint 阈值 1／16 MiB。写新文件计到关闭完成；读用新进程完整恢复 iDB。每份计时库须核对实际布局及恢复结果，文件同步次数另跑诊断，不混入耗时。[正确性驱动](../../test/all_nested/check.py) · [逻辑内容对照](../../test/all_nested/check_catalog.py) · [计时矩阵](../../test/all_nested/bench.py)

**先验正确性。** 产品 Release `f28957bdccb5` [通过 26/26 项](../../test/all_nested/check.md)：用原生 DEF 和 iDB 对象图核对恢复，SQL 展开新库集合并与旧库比较行数和双向 `EXCEPT ALL`，另验旧库读取和连接归属。Appender 已成功刷入后注入故障：单事务不留下已提交的业务表；双事务留下已提交的空表、没有部分 design 数据。两者都能在新的快照路径重试。这不是断电恢复测试。独立 [core Debug 回归](../../test/all_nested/results/core-verification.md)：DuckDB 80/80、SQLite 45/45。

已知边界：同一 iDB 进程二次安装 DEF service 的文件读回、内存库写失败重试后在原进程读回，旧混合版和本版均未通过；不把这两种调用序列算作新进程快照恢复的覆盖范围。

**正式结果。** 同一 Sky130 GCD 的 filler（726,155 B）与 routed（616,168 B），不是两个不同芯片。每格预热 1 轮、正式 4 轮，120 份新库中 96 份参与统计。下表是完整耗时中位数（ms）：从放行 Tcl 操作到该进程退出，写含最终关库；LEF 准备、写前 DEF 导入和独立校验不计时。准备可并行，所有读写计时窗口互不重叠、固定 CPU 2。[全矩阵](../../test/all_nested/results/bench-timing-v1-b4/report.md) · [逐轮样本](../../test/all_nested/results/bench-timing-v1-b4/samples.tsv) · [运行配置](../../test/all_nested/results/bench-timing-v1-b4/manifest.json)

| DuckDB 布局 | 新库事务 | 阈值 MiB | filler 读 | filler 写 | routed 读 | routed 写 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 全关系 PK/FK | 双 | 16 | 292.85 | 4,055.95 | 273.02 | 4,072.84 |
| 仅 Net/Pin 嵌套 | 双 | 16 | 189.36 | 664.44 | 169.06 | 628.73 |
| 全关系 PK/FK | 单 | 16 | 295.83 | 3,966.95 | 275.12 | 3,967.76 |
| 仅 Net/Pin 嵌套 | 单 | 16 | 188.15 | 596.38 | 169.83 | 588.84 |
| 全部集合嵌套 | 双 | 16 | 170.76 | 590.68 | 151.60 | 550.68 |
| **全部集合嵌套（新库默认）** | **单** | **16** | **170.40** | **523.29** | **151.92** | **483.91** |
| 全部集合嵌套 | 双 | 1 | 170.06 | 475.15 | 153.12 | 444.25 |
| 全部集合嵌套 | 单 | 1 | 170.70 | **414.28** | 152.27 | **377.68** |

- **布局本身有收益。** 固定单事务、16 MiB，由仅 Net/Pin 嵌套改为全部集合嵌套：filler／routed 完整读耗时减少 **9.39%／10.51%**，完整写减少 **15.10%／17.82%**。相对同配置全关系版，读减少 **41.83%／44.54%**，写减少 **86.71%／87.71%**；以上对照都是 4/4 轮更快。两份输入的全嵌套库均为 5.26 MiB，混合库为 9.26 MiB。无需再扫描 16 张剩余子表，写入也不再逐张维护它们和它们的关系键；百分比是整次操作的净差，不是各内部函数的独占时间。
- **提交与阈值主要影响写。** 全嵌套、16 MiB 下双事务改单事务，写减少 **13.06%／14.24%**；再固定单事务将 16 改为 1 MiB，写减少 **22.35%／21.95%**。这两项都没有带来有意义的读取改善。百分比取同一正式轮次内的耗时比中位数，不是上表中位数相除，也不能相加。
- **不是“只落盘一次”。** 另跑 24 次同步诊断（每格一次）。全嵌套在两份输入上结果相同：双事务／16 MiB 为 **6** 次文件同步；单事务／16 MiB 和双事务／1 MiB 均为 **5** 次；单事务／1 MiB 为 **3** 次。最后一种为数据库主文件 3 次 `fsync`、WAL 文件 0 次。这里数的是成功的文件同步调用，不是设备物理写次数，不能把节省的毫秒数全部归给 `fsync`。[独立同步计数](../../test/all_nested/results/bench-sync-v1-b4/sync.tsv)
- **结论边界。** 全嵌套＋单事务＋1 MiB 是这两份快照实测写入最快的组合。1 MiB 没有设为通用默认值；本批未跑原生 DEF、SQLite 或长期增量更新，不能据此宣称超过文本、SQLite，或推广到所有设计。

<a id="cross-engine"></a>
## 13. 原始 iEDA DEF、SQLite PK/FK 与全嵌套 DuckDB：完整读写与剩余代价

只比较产品路径：原始 iEDA `007435241` 的 `def_init` / `def_save`；SQLite 已验收的最快读取方式（PK/FK、父键索引、Ordered 读，写仍是已优化的事务路径）；DuckDB 全集合嵌套、Ordered 读、独占新文件单事务、1 MiB checkpoint 阈值。这里的 SQLite 不是只取列的引擎参照，也不是已撤回的实验补丁。

**同批结果。** cherry13，Release，热输入、固定 CPU 2，DuckDB 单线程。同一 Sky130 GCD 的两个阶段，1 轮预热＋4 轮正式，各路线轮换串行。单位 ms，主表取同步 Tcl 产品命令的中位数：读到完整 iDB 可用；写到首次保存返回（DuckDB 含自己打开的文件关库，DEF 含 `fclose`）。不含 LEF 准备、写前读 DEF、进程退出或额外的校验导出。20 份新库分别独立重开，导出与同轮原生 DEF 字节一致。[二进制与输入哈希](../../test/all_nested/cross_engine_results_dkqx8fa8/manifest.json) · [两种时钟的逐轮样本](../../test/all_nested/cross_engine_results_dkqx8fa8/samples.tsv) · [配对复算](../../test/all_nested/cross_engine_results_dkqx8fa8/summary.json)

| 实现 | filler 读 ms | filler 写 ms | routed 读 ms | routed 写 ms |
| --- | ---: | ---: | ---: | ---: |
| 原始 iEDA：DEF 文本 | **73.24** | **9.95** | **63.44** | **8.76** |
| SQLite：已优化 PK/FK | 127.36 | 469.10 | 116.09 | 464.08 |
| DuckDB：全嵌套 | 150.37 | 421.44 | 132.41 | 448.20 |

- **整库读：原生 DEF 最快，SQLite 在两个数据库中最快。** 逐轮用 DuckDB 除以对照再取中位数：相对 SQLite，filler／routed 是 **1.181×／1.141×**（两者均 4/4 轮更慢）；相对 DEF 是 **2.050×／2.094×**。filler 的名义读差距为 DuckDB 比 SQLite 多约 23 ms、比 DEF 多约 77 ms。
- **首次写：DuckDB 已与 SQLite 同量级，但还不能称为稳定显著领先。** 配对耗时只低 **2.6%／4.5%**（3/4、4/4 轮更快）。filler 有一轮 DuckDB 964.35 ms、SQLite 481.05 ms，保留，不把它未经追踪就归因于 I/O。相对原生 DEF，DuckDB 写用时仍是 **43.04×／51.33×**。独立文件大小（filler／routed）：DuckDB **5.26／5.26 MiB**、SQLite **2.80／2.67 MiB**、DEF **0.69／0.59 MiB**；小设计上嵌套也没有空间优势。
- **如果按上一节的 GO→进程退出时钟：** DuckDB 两组读 **172.80／154.24 ms**、写 **450.67／478.53 ms**；SQLite 读 **148.44／136.86 ms**、写 **505.60／500.50 ms**；原生 DEF 读 **94.64／83.71 ms**、写 **31.33／30.03 ms**。排名不变，但退出成本相对一次 DEF 写入很大，因此不能混用两种时钟计算倍数。

**当前 DuckDB 的代价在哪里？** [独立阶段诊断](../../test/all_nested/cost_now_rows.tsv)使用同一 Release、同一布局和阈值；filler 3 次取中位数，routed 仅 1 次作方向核对。百分比用每次阶段耗时除以该次 Tcl 命令耗时，再取中位数，不除以正式计时表的数字。

| 不重叠的阶段（同一操作内） | filler ms（占该命令） | routed ms（占该命令） |
| --- | ---: | ---: |
| 读：初始化（连接、配置和表映射） | 40.68（27.0%） | 40.88（30.8%） |
| 读：Instance 查询、转换与挂接 | 40.35（26.8%） | 24.40（18.4%） |
| 读：普通 Net 查询、转换与挂接 | 34.72（23.0%） | 34.79（26.2%） |
| 写：初始化 | 64.46（14.8%） | 73.31（20.7%） |
| 写：建表 | 10.86（2.5%） | 10.88（3.1%） |
| 写：数据阶段扣除最终提交（含所有 root 的转换及写入） | 99.52（23.2%） | 82.66（23.3%） |
| 写：唯一一次数据提交 | **247.24（57.6%）** | **179.81（50.7%）** |

**嵌套具体赢在哪里？** 以 filler 的普通 Net 为例，根和七条子路径可从同一行恢复，不再跨八张表按父键组装。同一 SQLite 产品二进制的[历史读阶段诊断](../../test/def_throughput/results/read-detail.tsv)中，普通 Net 为 **89.42 ms**，而当前 DuckDB 为 **34.72 ms**；反过来，SQLite 初始化仅 **0.50 ms**、Instance **22.71 ms**，当前 DuckDB 分别为 **40.68、40.35 ms**。这些是同输入、不同诊断批次的定位线索，不相减来推算整体净收益。文件大小、整库耗时与局部查询能力也不是同一指标；本轮未测局部查询或更新。

- **读先查 Instance 和开库，而不是再减少子表。** 当前标量路径先 `fetchNull`、非 NULL 再 `fetchColumn`；两者都会对同一位置调用 `DataChunk::GetValue`。先用同一 Instance 投影比较“只取一次并判空”与现状，再用完整恢复、NULL、字符串所有权和引用断言验收。另把开库、连接配置和注册映射分开计时；一次性全读不能用预先打开的连接代替。整段 40 ms 包含其他工作，不是优化能全部收回的预算。[遍历](../../core/include/edadb/backend/duckdb/DbTableOpSelect4Duckdb.h#L103) · [取值](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L143) · [读初始化](../../idb/edadb_idb_init.cpp#L120)
- **写先查持久提交，不先调 Appender 批量。** 对第 12 节最快配置的独立 [同步诊断](../../test/all_nested/results/bench-sync-v1-b4/sync.tsv)复核原始 `write.log`：filler／routed 各一份，3 次主库 `fsync` 总墙钟分别为 **178.84／161.46 ms**，占对应写命令约 **45%**。其中 2 次位于最终提交内，不能把同步时间再加到提交时间上。对同一 15 表新库分组测仅建表、少量合法数据、完整设计，分别记录 checkpoint 决策、主库/WAL 字节、提交 CPU 及同步等待；以此判断还有多少可通过少编码、少写页消除。保留独立重开、失败回滚和返回前关库。原始 DEF 没有显式 `fsync`，产品耗时仍然要比，但两者不是等价的持久性承诺。[原生 writer](../../../manager/builder/def_builder/def_write.cpp#L84) · [DuckDB 1.5 对 checkpoint 的定义](https://duckdb.org/docs/1.5/sql/statements/checkpoint)

**开发取舍。** 若下一步想先超过 SQLite，优先做读：filler 要从 150 ms 降到约 127 ms，改动后用同批两份输入的整次读验收。若目标是超过原生写，则不能只加快转换：仅最终提交在独立诊断中就已远高于整份 DEF 写入。不要用关同步、提前返回或排除建库来宣布达标；目前也没有证据证明数据库在所有数据集上不可能超过文本。

<a id="phases"></a>
## 14. 同一设计：打开、读写数据和持久化分别花多久？

**两个问题，两种终点。** 第 13 节回答“从新进程发出命令，要多久才能用设计或得到输出？”不能删去数据库启动或提交。要回答“相同内容本身读写得快不快？”，则单列打开、建表和提交，不把它们算作取数或编码。下面都是热文件缓存，不等于预先打开了数据库；写均从同一完整 iDB 开始，读均恢复完整 iDB，不用数行代替读。

- **读：** 初始化包括开库、配置与注册映射；数据包括取列、恢复和挂接最终对象。读没有提交或持久化阶段。命令外的释放不能算进恢复时间。原生 DEF 也要打开文件、准备解析器，但无需启动数据库引擎。
- **写：** 建表和建表提交分开；数据阶段含对象转换、绑定或追加、约束检查和本阶段发生的 I/O，扣除数据提交。提交是应用调用所耗墙钟，**不是纯磁盘时间**；同步也可能在提交之外发生。关库只在实际发生的边界计一次；各阶段中位数不强行相加。
- **持久化对照：** 普通 DEF 的 `fclose` 是原生行为，不能说它做了显式持久提交。另测同目录临时 DEF → 同步文件 → 原子重命名 → 同步目录，把“有一个已发布的新快照”作为更接近的完成条件。它不是数据库事务，也不是断电测试。[Linux 对文件及目录同步的说明](https://man7.org/linux/man-pages/man2/fsync.2.html)；[DuckDB 区分 WAL 和 checkpoint](https://duckdb.org/docs/1.5/sql/statements/checkpoint)。

**三路同批分段复测。** Sky130 filler（726,155 B），同第 13 节的三个二进制。固定 CPU 2；1 轮预热、3 轮正式，轮换顺序，串行计时；表中为正式中位数，单位 ms。数据库启用阶段计时，因此本表用于拆分，不替换第 13 节无阶段计时的产品结果。8 份新库（含预热）独立重开，均导出与同轮原生 DEF 逐字节相同的文件，并通过布局/完整性核验。[原始数据](../../test/all_nested/results/phases-v1/samples.tsv) · [配置及逐库验收](../../test/all_nested/results/phases-v1/manifest.json) · [复现脚本](../../test/all_nested/phase_compare.py)

| 读取实现 | 初始化 | 数据 → 完整 iDB | 命令内其余 | 完整读命令 |
| --- | ---: | ---: | ---: | ---: |
| 原始 DEF 文本 | — | — | — | **76.21** |
| SQLite PK/FK，Ordered | 0.53 | 123.78 | 4.73 | 129.44 |
| DuckDB 全嵌套 | 40.07 | **106.29** | 4.84 | 151.16 |

| 写入实现 | 初始化 | 建表（不含提交） | 数据（不含提交） | 建表提交 | 数据提交 | 命令内其余 | 完整写命令 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 原始 DEF 文本 | — | — | — | 不适用 | 无显式同步 | — | **10.29** |
| SQLite PK/FK | 0.23 | 5.55 | 209.58 | 75.04 | 116.48 | 0.14 | 386.90 |
| DuckDB 全嵌套 | 64.90 | 10.88 | **100.35** | 合入数据事务 | 196.82 | 7.58 | 380.51 |

“—”表示这批未给原生程序加拆分探针，**不是零**。命令内其余是每轮用命令时间减去已列阶段的余数，包括当时发生的关闭、阶段之外的工作和计时边界开销，不全部算作持久化。

**给文本加上发布条件会怎样？** 同一原生二进制、同一 726,155 B 输出的独立对照，1 轮预热＋4 轮正式。普通 DEF 读中位数 **75.23 ms**，其中实际文件打开后到开始关闭 **69.86 ms**，关闭后到完整命令结束还要 **5.09 ms**；不能把解析器的文件循环当作完整恢复。普通写中位数 **9.78 ms**，输出文件写入主体 **9.34 ms**、最终 `fclose` **0.17 ms**，没有显式同步。加入文件同步、原子重命名、目录同步后，**写主体仍为 9.38 ms，完整发布变为 89.40 ms**（4 次为 67.05、111.74、325.13、65.58 ms）。两个版本都独立重读并验证字节。89.40 ms 是另一批文本诊断，不能拿它和数据库表里的中位数相除当成配对结论。[方法、命令和证据](../../test/all_nested/def_boundary.md)

**结论。** 对同轮 SQLite，DuckDB 的数据恢复耗时低 **13.85%**，但完整读高 **17.51%**；数据写入低 **52.33%**，完整写只低 **4.65%**（逐轮比值的中位数；读写数据阶段均 3/3 轮快，完整写仅 2/3 轮快）。因此只比较整次命令，会低估嵌套数据路径本身的收益。反过来，即便扣去建库、启动和提交，这份 filler 上 DuckDB 的**数据阶段本身**仍分别是原生 DEF **完整**读、写命令的 **1.38×、9.71×**：数据库没有因为改变统计口径就超过文本。

**为什么 DuckDB 读初始化要约 41 ms？** 在同一个已验收的 iEDA 二进制、同一份热 filler 库上，对四个不重叠的实际调用计时（3 个新进程，以下取均值）。总初始化 **40.95 ms**，其中数据库构造/打开文件 **36.59 ms（89.4%）**，创建连接 **0.024 ms**，执行 `SET threads=1` **2.40 ms**，查询并确认配置 **0.82 ms**，其他初始化合计 **1.11 ms**（包括映射，不是映射的独占时间）。所以不应先改 adapter 的 15 类注册；构造器时间也不能直接称作磁盘等待。

同版本独立 DuckDB 小程序保持最终单线程及配置核验，只把线程数改为开库前设置：filler 6 轮配对平均省 **4.22 ms**（3.81–4.97 ms）。即使开预建的空库，提前配置后整个初始化仍需 **16.76 ms**。这是引擎级可优化的证据，**不是产品能省 41 ms 或省 4.22 ms 的承诺**；进程内复用连接是另一种工作负载，应另报首读和后续读。[产品原始记录](../../test/all_nested/init_cost_product.json) · [引擎对照](../../test/all_nested/init_cost_controls.tsv) · [复算脚本](../../test/all_nested/init_cost_audit.py)

若实际流程是“开一次、访问多次”，另用一个新进程打开同一数据库，分别计首个请求、后续每次请求及最后关闭；文本端也保留相同生命周期（若已经持有完整 iDB，双方都只计内存操作）。**不要从首读样本直接减去初始化来冒充热连接实测**，也不要把预建库上的增量更新与 DEF 的首次全量保存比较。

**已验证的读优化，不混入上表。** DuckDB 标量读取把同一个单元的判空和取值合并为一次 `DataChunk::GetValue`；不改初始化、字段投影、SQLite、写入或 adapter。在相同库的配对测试中，filler 完整读 **149.79 → 145.42 ms**（配对中位数少 **2.92%**），routed **131.61 → 129.48 ms**（少 **1.55%**），两份输入均 4/4 轮更快。独立单对诊断的 Instance 阶段为 **40.68 → 36.28 ms**（2,604 个）、**24.15 → 22.10 ms**（1,460 个）；不是把 Instance 的时间都省掉。NULL、类型转换、两种读取模式、原生 DEF 与对象图已校验。开发分支已采用实测的两个头文件；这项优化不能消除 41 ms 的启动，也不足以追平 SQLite 的首次整读。[补丁、验收与独立 A/B](../../test/all_nested/fetch_once.md)

<a id="macro"></a>
## 15. 全部 DEF 类一起存取：Sky130 整库四路复测

**实际跑的是什么。** 原生 iEDA 用 `def_save/def_init`；数据库均从 iEDA Tcl 进入 `edadb_write/edadb_read`，不是单独的 SQL 或某个类的微基准。DuckDB 关系版和嵌套版使用**同一个** Release 二进制（`e168454765`，含单次取值优化），只在新建库时选择布局；读端从实际库读取。两者都是 Ordered 读、批量写、1 线程、新库单事务、1 MiB checkpoint 阈值。SQLite 用已优化 PK/FK 和 Ordered 读，保持原有事务设置；原生 DEF 未增加显式同步。

| 实际存储范围 | 类 / 验证方式 |
| --- | --- |
| 11 类有子集合的根 | Die、TrackGrid、Via、Region、Pin、Blockage、Slot、Group、Fill、SpecialNet、Net。原来共 26 条子表路径；嵌套版用根记录中的 DuckDB `STRUCT` / `LIST` 保存，不再写 26 张独立子表。 |
| 4 类无子集合的根 | Design、Row、GCellGrid、Instance 都照常写入和恢复；保留行内列，没有为它们构造空 LIST，也不是把每个根的所有标量再包一层 STRUCT。 |
| 计时输入 | Sky130 GCD 的 `iPL_filler_result.def`（726,155 B）和 `iRT_result.def`（616,168 B）；分别有 3,402／2,258 条根记录，均含 30,956 条逻辑子记录。两份设计中 Blockage、Slot、Group、Region、Fill 均为空；另用有数据的 fixture 做正确性测试，不把合成数据混入计时。 |

“全部”指[DEF adapter 注册的 15 类根](../../idb/edadb_idb_init.cpp#L93)和其持久化后代，不含由 LEF 提供的技术库；对已有对象的引用仍按引用恢复，不复制为独立对象。16 个用例逐一从新库重开，Lookup 和 Ordered 的导出与原生 iEDA 对照，通过对象引用和反向归属断言；每一类根都至少一次非空。[逐类、逐用例行数](../../test/all_nested/results/sky130-macro-v1/coverage/gate.json)

**怎样计时。** cherry13，热文件缓存，每次新进程、新文件。先独立准备 LEF 和写前 iDB，随后四条路线在同一 CPU 2 串行轮换；不把准备或读后校验算进命令。完整读到 iDB 可用，完整写到命令返回（原生含 fclose，DB 含事务提交）。正式组不开阶段探针，1 轮预热＋4 轮正式；另跑 3 轮诊断，仅比较数据库数据阶段，读含取数和组装，写含转换和写入，不含初始化、DDL、提交。报中位数，不把不同批次的时间相减。

复现（本机已有固定 SHA 的二进制和 fixture；使用新输出目录）：依次运行 [macro_check.py](../../test/all_nested/macro_check.py) `<out>/coverage`、[macro_bench.py](../../test/all_nested/macro_bench.py) `<out>`、[macro_audit.py](../../test/all_nested/macro_audit.py) `<out>`，均用 `python3 -B`。前两步使用与既有基准相同的互斥锁；最后一步只读已生成的库。

### 15.1 只比较数据读写：以同轮原生 DEF 为分母

这两张表回答“从文件恢复相同的 iDB、从相同的 iDB 输出数据，各用多久”。数据库只用 `data_ms` 参加比较：读含取值、转换和挂接完整 iDB；写含转换、追加或插入，以及期间实际发生的 I/O，**不含开库、建表和提交**。原生端用原版 `def_init` / `def_save`：含普通文件打开/关闭，读到 iDB 可用；写到 `fclose` 返回，无显式同步。原生时间不是纯解析或纯格式化时间，因此这个比值也不是两种编解码器的速度比。

以下均来自[同一 TSV](../../test/all_nested/results/sky130-macro-v1/timing/samples.tsv)的 3 轮诊断（block 5、6、7）。时间是各列中位数，单位 ms；**耗时比 = 每轮 DB 的 RW ÷ 同轮同一输入的原生 DEF 命令，再取中位数**，越小越好。初始化、建表和提交列仅用于解释，不进分子；“—”不表示测得 0 ms。

**读：从 DEF／数据库恢复完整 iDB。** 读没有建表或提交。

| 输入 | 实现 | DB 初始化 | 数据恢复（原生为 DEF 读命令） | 读 / 原生 DEF |
| --- | --- | ---: | ---: | ---: |
| filler | 原生 DEF | — | 75.94 | 1.00× |
| filler | SQLite PK/FK | 0.52 | 123.58 | 1.61× |
| filler | DuckDB PK/FK | 48.35 | 201.63 | 2.67× |
| filler | DuckDB 全嵌套 | 41.54 | 100.76 | **1.32×** |
| routed | 原生 DEF | — | 64.02 | 1.00× |
| routed | SQLite PK/FK | 0.52 | 112.76 | 1.77× |
| routed | DuckDB PK/FK | 49.78 | 186.24 | 2.92× |
| routed | DuckDB 全嵌套 | 40.10 | 85.43 | **1.33×** |

**写：从已加载的 iDB 输出数据。** SQLite 将建表和数据分别提交；DuckDB 将两者合为一次，列在“最终提交”，不重复扣除。

| 输入 | 实现 | DB 初始化 | 建表（不含提交） | 建表提交 | 数据写入（原生为 DEF 写命令） | 最终提交 | 写 / 原生 DEF |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| filler | 原生 DEF | — | — | — | 9.79 | — | 1.00× |
| filler | SQLite PK/FK | 0.22 | 5.52 | 105.22 | 215.08 | 110.70 | 22.79× |
| filler | DuckDB PK/FK | 73.86 | 22.58 | 合并 | 3,396.91 | 397.46 | 346.97× |
| filler | DuckDB 全嵌套 | 63.76 | 10.89 | 合并 | 99.97 | 214.22 | **10.21×** |
| routed | 原生 DEF | — | — | — | 8.64 | — | 1.00× |
| routed | SQLite PK/FK | 0.24 | 5.50 | 92.17 | 216.86 | 124.91 | 24.76× |
| routed | DuckDB PK/FK | 74.40 | 22.54 | 合并 | 3,366.09 | 389.14 | 389.72× |
| routed | DuckDB 全嵌套 | 79.64 | 10.86 | 合并 | 82.22 | 222.75 | **9.50×** |

**结论：** 只看 RW，全嵌套在两个设计上均 3/3 轮快于 SQLite，配对读耗时少 **18.6%／24.4%**，写少 **53.4%／62.2%**。但即使不算数据库初始化和提交，最快的数据库读仍比原生 DEF 多用约三成时间，写仍需约十倍时间；差距不能全部归因于持久化。这些分段不相加推算完整命令，命令内其余时间另见 TSV 的 `other_ms`。

**如果目标是跑赢文本 RW：** 按上表三轮逐轮计算 `DuckDB 全嵌套 RW − 原生 DEF 命令`，差值中位数是 filler **读 +24.43、写 +90.18 ms**，routed **读 +21.40、写 +73.43 ms**。这才是数据路径需要收回的时间。优化读开库（约 40–42 ms）或写最终提交（约 214–223 ms）能缩短用户等待，但不会缩小这个 RW 差距。见 §16 的分族实测。

### 15.2 完整命令：只用于比较首次恢复或保存的等待时间

以下保留独立 4 轮正式产品计时（ms），不作 15.1 的分母。

| 实现 | filler 读 | filler 写 | routed 读 | routed 写 |
| --- | ---: | ---: | ---: | ---: |
| 原生 iEDA DEF 文本 | **74.33** | **9.80** | **64.12** | **8.65** |
| EDADB + SQLite：PK/FK | 128.16 | 408.98 | 116.26 | 419.37 |
| EDADB + DuckDB：PK/FK | 253.56 | 3,910.75 | 237.46 | 3,889.24 |
| EDADB + DuckDB：全部集合嵌套 | 144.84 | 403.67 | 128.98 | 391.25 |

- **对同引擎 PK/FK：** 布局改为全嵌套后，两个设计的完整读耗时分别少 **42.9%／45.6%**，完整写少 **89.7%／89.9%**，四项均 4/4 轮更快。两条路径存储同样的子记录；差别是写入和恢复集合时，是否要分别处理子表和关系键。
- **对当前最快 SQLite PK/FK：** DuckDB 全嵌套的完整读仍多耗时 **13.1%／10.9%**；完整写少 **1.2%／4.0%**，但两份设计均只有 2/4 轮更快，不能说稳定领先。对原生 DEF，完整读为其 **1.95×／2.02×**，完整写为其 **40.77×／45.36×**。这些是逐轮同输入相除后的中位数，不是从表中四舍五入的数反推。写比值是用户等待时间，不意味着二者持久性承诺相同。

文件大小：两份快照的嵌套库均为 **5.26 MiB**，小于同引擎关系库（**15.76 MiB**），但大于 SQLite（**2.80／2.67 MiB**）。

**核验。** 16 个正确性用例合计 **15/15 根、26/26 集合路径**有非空记录。两个计时输入各自只有 **10/15 根、15/26 路径**非空，不宣称在它们上测到了空类的非空性能。另将两份设计真实生成的嵌套库展开，对同轮关系库的 15 个根和 26 条子路径逐表双向 `EXCEPT ALL`（保留重复次数），两边均无差异。预热、正式、诊断共 128 条读写样本，未混用。分段探针首次校验沿用了旧的双事务 BEGIN 规则，已按单事务真实回执修正；完整命令样本逐条核对日志并保留，分段样本全部重跑。见[逐路径覆盖](../../test/all_nested/results/sky130-macro-v1/coverage.tsv)、[原始时间](../../test/all_nested/results/sky130-macro-v1/timing/samples.tsv)、[二进制与计时边界](../../test/all_nested/results/sky130-macro-v1/timing/manifest.json)、[内容与配对统计复核](../../test/all_nested/results/sky130-macro-v1/audit.json)。

## 16. DuckDB 全嵌套：时间花在取列、恢复对象，还是写入批次？

用 §15 的配对里程碑和同两份 Sky130 设计做诊断，**不改生产代码**。filler／routed 分别有 2,604／1,460 个 Instance，各有 677 个普通 Net。每栏是 1 轮预热后 5 轮正式样本的中位数（ms）。以下是**单个对象族**的时间，不是整库时间，不含初始化或持久提交。

| 输入／对象族 | 读：完整取列 A | 读：完整 Shadow B | 读：最终 iDB C | 写：预备列 → DataChunk D | 写：真实 iDB → Shadow → DB W |
| --- | ---: | ---: | ---: | ---: | ---: |
| filler／Instance | 5.84 | 15.93 | 34.58 | 25.06 | 40.82 |
| filler／普通 Net | 12.49 | 22.74 | 32.60 | 20.38 | 38.95 |
| routed／Instance | 4.17 | 9.82 | 21.05 | 14.49 | 23.39 |
| routed／普通 Net | 12.68 | 22.95 | 32.67 | 20.75 | 39.05 |

- **读：Instance 优先看对象组装，Net 不能只看 adapter。** filler 的 Instance 在 B→C 多 **18.66 ms**，大于 A→B 的 **10.10 ms**；routed 分别多 **11.30／5.65 ms**。Net 两段在两个输入都各差约 **10 ms**。C 在恢复完整设计及依赖的真实流程中测量，包含业务顺序恢复、创建、关联和 Shadow 释放；差值不是某个函数的独占时间。下一步先把 Instance 的排序交付与 `fromShadow/add_instance` 分开对照，不先删排序或改 PK。
- **写：仅省去对象转换不够。** 在相同布局、事务、非空刷批次数下，列数据即使已准备好，D 仍为 W 的 **52%–62%**（逐轮相除）。这部分包含填充目标 chunk、Appender 建立及刷批，并非磁盘 COMMIT。其余差值也包含编码、列映射等，不能全部叫作 Shadow 时间。
- **写：有实测依据的下一步是减少刷批。** 仅在直接写探针上，把 Instance 的 128、Net 的 64 个根/批改为最多 512 个；filler 的 Instance **25.01→11.21 ms**、Net **20.39→8.97 ms**，routed 分别 **14.44→6.27 ms、20.31→8.96 ms**。四组各 **5/5** 更快，逐轮耗时降低 **55%–57%**。这是独立批次，不是生产加速比。建议先在标量 Instance 做同口径产品对照，再试带字节上限的 Net；同时核对峰值内存、失败回滚和整库写入。**本轮没有证明已超过原生 DEF。**

A/B/D/W 每份结果都重开并与源库双向比对全行，C 每次与原生 DEF 字节及 iDB 引用轨迹对照，均通过。见[计时边界和复现命令](../../test/all_nested/rw_reference/README.md)、[读写原始样本](../../test/all_nested/rw_reference/evidence/samples.tsv)、[刷批原始样本](../../test/all_nested/rw_reference/evidence/batches.tsv)。

**一个可单独验证的读优化。** Instance 本身没有 LIST；不能把它的组装时间归给嵌套解码。原生 DEF 的 [parse_component](../../../manager/builder/def_builder/def_read.cpp#L898) 遇到连续相同的 cell master 会复用上次结果；当前 [Instance::fromShadow](../../idb/shadow/shadow_idb_instance.h#L70) 每个实例按名字查一次。对实际嵌套库按交付顺序复核（两份输入的 `_order_sd` 均非空且唯一）：

```sql
SELECT count(*) AS instances, count(*) FILTER (WHERE master = previous) AS reusable
FROM (SELECT _cell_master_name_sd AS master,
             lag(_cell_master_name_sd) OVER (ORDER BY _order_sd) AS previous FROM iInstSD);
```

filler 可少 **1,627/2,604（62.5%）** 次 master 查找，routed 可少 **1,149/1,460（78.7%）** 次。它们是查找次数，不是时间收益：底层已有名字映射，`set_cell_master` 仍须建立该实例的 Pin。候选只在一次 Instance 恢复内缓存上一个成功解析的 master，不跨设计持有指针；与不缓存版配对验证整库读、DEF 和 Pin 引用。若无稳定收益，不引入缓存。

## 17. 真实产品验证：保留两项写窗口调整，不采用读缓存

**只改变首次保存时一次送入引擎的行数，不改变 schema 或提交时机。** DuckDB 的 [Instance writer](../../../manager/builder/def_builder/def_write_edadb.cpp#L441) 一次转换并写最多 512 个 Instance（原 128；SQLite 仍为 128）。[普通 Net](../../../manager/builder/def_builder/def_write_edadb.cpp#L785) 使用 core 的可选行上限 512（原 64），**1 MiB 逻辑字节先到仍提前刷批**，流式创建单根 Shadow；Pin 和其他调用者沿用原默认。刷入事务不等于提交。

**同一实验程序，逐项增加改动。** 热缓存，两份输入各 1 轮预热＋6 轮正式配对，单位 ms；主指标为整库写 RW，不含初始化、建表和最终提交。

| 输入 | 原窗口 128/64 | 只扩大 Instance | 再扩大普通 Net | Instance 单步降幅 | Net 在上一步基础上的降幅 |
| --- | ---: | ---: | ---: | ---: | ---: |
| filler | 99.79 | 78.69 | 64.54 | 21.43% | 17.93% |
| routed | 81.72 | 68.98 | 55.32 | 15.56% | 19.80% |

每个单步在两个输入各 **6/6** 轮更快，百分比取配对中位数、不相加。独立比较冻结产品和不带试验开关的候选产品，整库写 RW 分别降低 **35.49%／32.51%**；两边开相同的阶段计时。整个进程峰值 RSS 中位数 **277.74→277.54／277.57→277.48 MiB**（filler／routed），未观察到整体内存增长，不等于测出了批缓冲的精确大小。这批未重测原生文本或 SQLite，不与 §15 拼成同批加速比。

同批产品写入的[独立阶段](../../test/all_nested/product_windows/evidence/phases.tsv)，每格为冻结版 → 候选版的中位数（ms）。RW 包含实际刷批，不含最终 COMMIT；完整命令还含未单列的收尾，各项中位数不能直接相加。

| 输入 | init | create | 写 RW | 最终 COMMIT | 完整命令 |
| --- | ---: | ---: | ---: | ---: | ---: |
| filler | 67.04 → 67.89 | 10.86 → 10.84 | 100.13 → 64.57 | 189.05 → 186.97 | 374.27 → 338.32 |
| routed | 68.71 → 67.06 | 10.87 → 10.88 | 81.90 → 55.29 | 194.33 → 188.34 | 363.36 → 332.16 |

候选版最终 COMMIT 占完整写命令的 **55.9%／57.0%**（逐轮相除再取中位数）。它不在写 RW 内；若目标是缩短用户等待时间，下一步应独立分析提交，而不是继续假定扩大批次能省下这部分时间。

**Instance 读：缓存未采用。** 在同一试验二进制中只改变是否复用上一个 cell master。filler 整库读 RW **100.96→100.65 ms**（配对少 0.35%，4/6 更快），routed **85.22→84.98 ms**（少 0.36%，6/6 更快）。少查名字没有转化为足够且一致的产品收益；生产 reader 保持原样。

**Net 读：先定位，再决定是否改 adapter。** 单独计时，每份设计 677 个普通 Net，各 1＋3 轮。以下是每个阶段在整个 Net family 内的累计毫秒中位数。解码和最终组装是不同区间。

| 输入 | 解码 IO pin 名 | 解码实例 pin 引用 | 解码 Wire 整个子树 | 创建、挂接最终 Net | 其中 Pin 挂接 | 其中 Wire 子树重建 | Net family 全部 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| filler | 0.13 | 0.53 | **9.64** | 9.00 | 1.55 | **6.84** | 34.24 |
| routed | 0.13 | 0.52 | **9.54** | 9.04 | 1.60 | **6.84** | 34.53 |

结论不是“adapter 是唯一瓶颈”，而是**两层的 Wire 子树都值得查**。两份库的这条路径均含 8,997 个 Segment、14,256 个 Point。当前 [Segment 恢复](../../idb/shadow/shadow_idb_net.h#L148) 从临时 Point 取出 x/y，再由 iDB 的 `add_point` 申请最终 Point。下一项最小对照：先计数并测量 Point 的二次分配；再比较原路径与预留容量或受控的所有权转移，保留越界、顺序、虚点及 Via 引用检查，并用非空虚点 fixture 验证。**6.84 ms 是整棵 Wire 在 adapter 的重建时间，不是 Point 分配的可省时间。** 本轮未修改 Net reader。

**验证确实减少了批次，而非少写数据。** filler 的 Instance 非空 Flush **21→6**，routed **12→3**；两份设计的 Net 均 **11→2**（512＋165），Pin 仍为 1 批 56 行。98 个采样进程的写入全表行差或读取 DEF 均通过；另有 16 个用例独立重开、Lookup/Ordered 与原生 DEF/对象图一致。在两份设计的 Instance 和 Net 各注入一次「第二批已经写入后失败」，均未留下部分表或数据，新路径重试与原设计一致。失败可能留下空文件；按快照入口原有的禁止覆盖规则，不在该文件上直接重写。

方法与复算：[入口](../../test/all_nested/product_windows/README.md)；[原始配对时间](../../test/all_nested/product_windows/evidence/samples.tsv)、[Net 桩点](../../test/all_nested/product_windows/evidence/net.tsv)、[批次与回滚](../../test/all_nested/product_windows/evidence/checks.json)、[重开回归](../../test/all_nested/product_windows/evidence/roundtrip.json)。[源码与验证回执](../../test/all_nested/product_windows/evidence/validation.json)：core CTest 为 DuckDB 80/80、SQLite 45/45；SQLite 后端的 iEDA writer 通过 Release 编译参数下的语法检查，未重测其整库性能。

## 18. 新建 DuckDB 快照：初始化能省多少，提交为何仍慢？

**先设线程能缩短初始化，但不作为通用改动保留。** 基线是 §17 扩批版。候选仅在 DuckDB 构造前传入 1 线程，后续的线程设置和校验不变。两者都在同一 ext4 文件系统写新文件，建表和数据共用一次事务，checkpoint 阈值 1 MiB，命令返回前已经关库。各预热 1 轮、正式 6 轮，AB/BA 交替；单位 ms。此表不是和 SQLite 或 DEF 重比。

| 真实 Sky130 输入 | 初始化：原版 → 提前设线程 | 完整保存：原版 → 提前设线程 | 完整保存配对降幅 | 更快轮数 |
| --- | ---: | ---: | ---: | ---: |
| filler | 67.65 → 57.27 | 348.99 → 321.82 | 8.28% | 6/6 |
| routed | 66.23 → 52.06 | 313.00 → 311.73 | 2.73% | 3/6 |

时间列是各臂中位数，降幅是逐轮相除后的中位数。两份输入的初始化都 **6/6** 加快；但不能把 filler 整次保存省下的时间全部归给开库，它的提交耗时也发生了波动。routed 未过预先设定的完整保存门槛（两个输入均至少 5/6 更快且降幅 ≥2%），**生产连接代码不变**。

**提交：数据少，并不能免去同步。** 另用相同的 15 表 DDL 比较极小的合法设计（同一 Sky130 文件头、Die、1 Row、1 Instance、0 Net）和完整设计。下表只报原版的独立诊断，各预热 1 轮、正式 3 轮；同步时间是实际进入文件同步函数到返回的墙钟，不是设备内部延时。

| 设计 | 提交中写入主库 | 提交耗时 ms | 其中两次主库同步 ms | 同步占提交 | 最终关库 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| 极小设计 | 2.50 MiB | 106.79 | 93.83 | 87.9% | 4.02 |
| filler | 5.25 MiB | 207.54 | 144.31 | 69.5% | 7.65 |
| routed | 5.25 MiB | 183.38 | 123.30 | 67.2% | 7.07 |

所有诊断样本中，**初始化**另向主库写 12 KiB 并同步一次；**提交**同步两次；**最终关库**没有观察到主库/WAL 写入或同步。完整设计原版初始化的那一次同步分别用了 30.88／34.50 ms，已包含在开库时间内。即使两个完整设计提交时写的字节数相同，同步时间仍不同；不能只按数据量估算耗时，也不能把提交余下的时间全归给 CPU。

**下一步只验证一个问题：** 用同一文件系统、相同写入字节量和两次同步做普通文件对照，分别记录写调用和同步耗时。如果普通文件也付出相近的同步代价，优先检查存储路径；如果差距明显，再给 DuckDB checkpoint 的非同步工作单独采样。两者都不能通过关闭同步或延后关库来冒充加速。

[运行与复算](../../test/all_nested/save_cost/README.md) · [正式配对样本](../../test/all_nested/save_cost/evidence/formal/samples.tsv) · [独立诊断](../../test/all_nested/save_cost/evidence/diagnostic/samples.tsv) · [逐次文件 I/O](../../test/all_nested/save_cost/evidence/diagnostic/events.tsv) · [DEF 和对象图重开验证](../../test/all_nested/save_cost/evidence/reopen/checks.json)。

## 19. DuckDB 的 COMMIT 慢在哪里？

**Sky130 首次完整保存不是只提交一条事务记录。** 在全嵌套、单事务、1 线程、1 MiB checkpoint 阈值下，本轮每次 COMMIT 都在返回前完成一个 checkpoint。完整设计约花 **195–199 ms**：约 **68–69% 等在两次文件同步**；实际写系统调用约 **4 ms**；其余约 **57–59 ms**，主要在 DuckDB 生成各表的持久化数据。初始化、写对象和最终关库不在此表内。

| 输入 | 实际 COMMIT (ms) | 两次 fsync 合计 (占比) | pwrite (ms) | 其余 (ms) | 普通文件重放：两次 fsync 合计 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 极小设计：1 Instance、0 Net | 106.83 | 93.92 (87.9%) | 1.91 | 11.06 | 98.51 |
| Sky130 filler：2,604 Instance、677 Net | 195.08 | 132.51 (67.9%) | 4.08 | 58.52 | 137.54 |
| Sky130 routed：1,460 Instance、677 Net | 199.49 | 138.18 (69.2%) | 4.12 | 56.91 | 137.84 |

各列是排除预热后的 6 轮中位数，先逐轮分解再取中位数，各列不要求恰好相加。普通文件对照在同一 ext4 卷，以相同字节、偏移和同步顺序写新文件，重放结果与捕获库 SHA-256 相同。它不运行 DuckDB，也要等这么久；**不是 SQL、adapter 或压缩独占了这约 130 ms**。逐轮 DuckDB 减去普通文件的同步差值：filler 中位数 −0.84 ms（范围 −22.36～+52.37），routed −0.08 ms（−28.33～+46.18）。这证明在此机器上能复现该量级的代价，不证明每一对样本等价，也不是磁盘的理论下界。

- **为什么同步两次？** 两份完整设计实测都是：写 21 个 256 KiB 块 → 同步主文件 → 在偏移 4096 写 4 KiB 的新文件头 → 再同步主文件。先让新头指向的数据可持久恢复，再发布新头；两个屏障不是两次 SQL COMMIT。首次开库另有一次同步，未计入。内核跟踪与调用栈一致。DuckDB 1.5.6 官方源码：[自动 checkpoint 如何判断](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/storage_manager.cpp#L713-L729)、[写入交替文件头及两个同步点](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/single_file_block_manager.cpp#L1225-L1251)。阈值用 WAL 估算量判断，不是用最终数据库大小判断。
- **还有什么可优化？** 两份完整设计在 15 张表的 checkpoint 内、扣除其写系统调用后，分别有 **52.25／51.82 ms**。独立的按表 CPU 测量中，普通 Net 花 **20.10／19.99 ms**，是最大单表；全部表的压缩候选分析扫描与实际编码扫描合计仅约 **11／9 ms CPU**，不是整个余额。这里测的是引擎持久化列，不是 adapter 写对象。[列写入源码](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/table/column_data_checkpointer.cpp#L274-L310)
- **下一步：** 若有另一种持久存储，先在其上重复同一对照，看两次同步能省多少；若硬件固定，则优先拆普通 Net 的列 checkpoint，把列状态初始化、编码收尾与块写出分开，再选优化。不建议先改 iEDA adapter、删除屏障，或把 checkpoint 延到关库后再声称保存更快。本轮没有改生产代码，也没有做断电测试。

[复现与复算](../../test/all_nested/commit_replay/README.md) · [逐轮时间](../../test/all_nested/commit_replay/evidence/samples.tsv) · [实际内核调用](../../test/all_nested/commit_replay/evidence/kernel-filler.txt) · [分表 CPU](../../test/all_nested/commit_replay/evidence/columns.tsv)。

## 20. 换存储后：pomelo 完整保存、bean4 同机双盘对照

**同一版 iEDA + DuckDB 1.5.6 全嵌套，pomelo 完整保存比本轮 cherry13 快 4.68×／4.72×（filler／routed）。** 两机均使用原二进制、真实 Sky130 输入、1 线程、单事务、1 MiB checkpoint；每次写新库，计到关库，不降低持久性。每格预热 1 轮、测量 6 轮，表内为中位数，单位 ms。pomelo 没有预约低争用窗口，是探索结果，不替换里程碑基线。

| 机器 / 设计 | 初始化 | 建表 | 写对象（不含提交） | COMMIT | 其中：同步数据 | 其中：同步新文件头 | 两次同步合计 | 完整保存 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| cherry13 / filler | 73.52 | 10.94 | 64.75 | 260.67 | 139.69 | 41.66 | 197.67 | 417.71 |
| pomelo / filler | 24.94 | 4.64 | 27.64 | 28.98 | 1.98 | 0.13 | 2.11 | 89.20 |
| cherry13 / routed | 77.69 | 10.96 | 55.45 | 249.02 | 150.35 | 41.67 | 187.84 | 404.18 |
| pomelo / routed | 24.91 | 4.61 | 24.30 | 28.81 | 2.00 | 0.14 | 2.13 | 85.70 |

完整保存是同步 Tcl 命令，另含关库等收尾；写对象按原桩点逐轮扣除提交，仍含 Appender 刷批。每轮先计算同步合计，再取中位数，所以各列的中位数不一定相加相等。§19 的 133–138 ms 是 cherry13 另一批次的真实提交同步；本次**重新测**到 188–198 ms，未挑旧数字作分母。

**只换存储路径能说明什么？** 下表不是数据库保存，而是逐字节重放同一数据、同一偏移、同样两次同步。每个文件均与原始库 SHA-256 一致。

| 机器 / 持久盘（均 ext4） | filler 两次同步 (ms) | routed 两次同步 (ms) |
| --- | ---: | ---: |
| cherry13，`/dev/sdb3` | 172.35 | 159.14 |
| pomelo，本地 NVMe | 2.39 | 2.36 |
| bean4，家目录 PERC RAID | 1.64 | 1.39 |
| bean4，`/usr3` 本地 NVMe | 2.42 | 2.59 |

- **存储路径很重要，但“NVMe 一定比 RAID 快”不成立。** bean4 两盘逐轮交替、同机同文件系统，RAID 路径此次同步更短。其后端介质、写回策略和掉电保护未知；不能据此断言物理介质性能或等价断电保障。pomelo 与 cherry13 还换了 CPU、内核，整机的 4.7× 不能全部归给磁盘。
- **在 pomelo，不值得优先开异步同步线程。** 两次同步中位数只剩约 2.1 ms；15 张表 checkpoint 扣掉其写系统调用后仍约 22.9／23.0 ms，约占提交的八成。若继续优化该机上的单次保存，优先看表数据转换成持久化列的开销，再看约 25 ms 的初始化。
- **值得预约独立窗口复核。** pomelo 六轮完整保存范围为 filler 87.88–90.25 ms、routed 85.19–87.12 ms；轮前 2 秒磁盘观察曾见约 103 MiB/s 写入，不代表计时窗口完全无争用。两机各做 1 次小快照冒烟和 14 次完整保存，均通过独立进程重开、15 表 DDL 和逐表双向 `EXCEPT ALL`。本轮没有重测原生 DEF、SQLite 或模拟断电。

[复算脚本](../../test/all_nested/commit_replay/volumes_review.py) · [pomelo 逐轮保存](../../test/all_nested/commit_replay/evidence/volumes/pomelo/product/samples.tsv) · [同批 cherry13](../../test/all_nested/commit_replay/evidence/volumes/cherry13/product/samples.tsv) · [bean4 双盘重放](../../test/all_nested/commit_replay/evidence/volumes/bean4/screen/samples.tsv)。

## 21. pomelo 同机三路：原生 DEF、SQLite PK/FK、DuckDB 全嵌套

**结论：两份 Sky130 设计的完整读、完整写，在 6 个正式轮次中每次都是原生 DEF 最快、SQLite 第二、DuckDB 第三。** DuckDB 的优势在数据写入阶段，不是完整保存；换到 NVMe 后仍不能省略开库和提交。

| 实现 | filler 读 ms（相对 DEF） | filler 写 ms（相对 DEF） | routed 读 ms（相对 DEF） | routed 写 ms（相对 DEF） |
| --- | ---: | ---: | ---: | ---: |
| 原生 iEDA DEF | 22.354（1.00×） | 4.155（1.00×） | 18.066（1.00×） | 3.642（1.00×） |
| EDADB + SQLite 3.37.2，PK/FK、Ordered | 45.119（2.01×） | 61.058（14.69×） | 40.888（2.27×） | 58.768（16.21×） |
| EDADB + DuckDB 1.5.6，全嵌套、Ordered | 79.511（3.56×） | 87.776（21.12×） | 70.085（3.91×） | 84.846（23.40×） |

**表怎么看：** 时间是原 Tcl 命令到返回的中位数；倍率是同一轮、同一输入的“本实现耗时 ÷ 原生 DEF 耗时”再取中位数，越小越好。读到完整 iDB；数据库写从已准备好的 iDB 到新库提交并关闭，原生写到普通文件关闭、无显式 fsync。比较的是实际产品行为，不是等价的断电承诺。

### 21.1 只比较读写操作：从文件恢复 iDB，从 iDB 写出数据

以下两表只用同一批 **3 轮阶段诊断**。数据库读计取数、解码和 iDB 组装；数据库写计 iDB 转换、插入或追加、批次刷出，按每轮写阶段减去数据提交。初始化、建表、提交和命令收尾不进下表。原生 DEF 取同轮 `def_init`／`def_save`，含普通文件打开和关闭，无显式 fsync；这里比的是应用读写，不是纯 SQL 或裸磁盘带宽。

| 输入 / 操作 | 原生 DEF ms（1×） | SQLite PK/FK ms（相对 DEF） | DuckDB 全嵌套 ms（相对 DEF） |
| --- | ---: | ---: | ---: |
| filler 读 | 22.516 | 43.071（1.91×） | 45.195（2.00×） |
| routed 读 | 18.161 | 39.122（2.15×） | 38.457（2.12×） |
| filler 写 | 4.208 | 53.480（12.63×） | 27.767（6.56×） |
| routed 写 | 3.685 | 53.154（14.71×） | 24.281（6.59×） |

倍率是每轮数据库**数据操作**除以同轮原生 DEF 命令时间，再取中位数，越小越好。**读：** 两库相差不超过 2.2 ms，原生 DEF 仍最快。**写：** DuckDB 数据写入相对 SQLite 的逐轮耗时减少 **48.5%／55.0%**，但仍是原生 DEF 的约 **6.6 倍**。因此只优化开库和提交，不足以让 DuckDB 写入快过文本。

### 21.2 写入阶段：哪一列与 DEF 文本写入对比？

单位 ms。**只有“写数据”列进入 §21.1 的写操作对比**；“完整写命令”是同一批诊断中实测的总时间。原生 DEF 的写数据用整个 `def_save`，没有单独计时的文件打开、格式化、关闭子阶段。

| 输入 / 实现 | 初始化 | 建表（不含提交） | 建表提交 | **写数据** | 数据或整库提交 | 其余命令开销 | 完整写命令 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| filler / 原生 DEF | — | — | — | **4.208** | — | — | 4.208 |
| filler / SQLite | 0.154 | 2.132 | 1.327 | **53.480** | 3.672 | 0.091 | 60.969 |
| filler / DuckDB | 24.161 | 4.637 | — | **27.767** | 28.573 | 3.034 | 88.213 |
| routed / 原生 DEF | — | — | — | **3.685** | — | — | 3.685 |
| routed / SQLite | 0.179 | 2.297 | 1.118 | **53.154** | 3.567 | 0.107 | 60.248 |
| routed / DuckDB | 24.493 | 4.663 | — | **24.281** | 28.627 | 3.071 | 85.168 |

SQLite 分开提交建表和数据；DuckDB 只在最后提交一次，不能把它重复计入建表或写数据。“其余”是每轮命令时间扣除已计阶段后的差额，不是独立测得的关库时间。各列分别取 3 轮中位数，因此不必相加恰好等于总数。

读操作不建表、无写提交。§21.1 已排除的**读初始化**：SQLite 为 0.349 / 0.365 ms，DuckDB 为 31.501 / 29.075 ms（filler / routed）。

**配置与校验。** pomelo 本地 NVMe/ext4，同一 Sky130 GCD 的 filler（726,155 B）及 routed（616,168 B），不是两个芯片。三路都用原版生产程序；原生为接入 EDADB 前的 `007435241`，SQLite 为已验证关系版，DuckDB 为 §17 扩批版。并行准备、CPU 2 串行计时，热文件缓存。每个输入 1 轮预热、6 轮关闭阶段计时的正式样本、3 轮独立诊断。每次写新文件，每次读在新进程中恢复，读后的 DEF 导出在计时外。SQLite 保留两笔事务，DuckDB 为 1 线程、单事务、1 MiB checkpoint 阈值。未预约独占窗口；正式轮前 2 秒观察的最高背景写约 8.17 MiB/s，不代表计时期间没有争用。

120 条命令记录已从原始日志逐条复算。每轮三路导出与已验收的原生 DEF 逐字节一致；20 个 SQLite 文件通过 41 表 schema 指纹、完整性快速检查和外键检查，20 个 DuckDB 文件通过 15 表 DDL 与参考库逐表双向 `EXCEPT ALL`。不把这些检查等同于断电测试或本轮未运行的内存指针图断言。

[逐轮时间](../../test/all_nested/commit_replay/evidence/pomelo-baselines/samples.tsv) · [校验回执](../../test/all_nested/commit_replay/evidence/pomelo-baselines/checks.tsv) · [二进制、版本与输入 SHA](../../test/all_nested/commit_replay/evidence/pomelo-baselines/manifest.json) · [复现说明](../../test/all_nested/commit_replay/README.md#pomelo-三路完整读写)。

## 22. pomelo：DuckDB 在 checkpoint 中花时间做什么？

**表处理慢，不等于磁盘写得慢。** 首次保存时，Appender 给 DuckDB 的是内存数据；本配置在提交返回前还要把它变成可重开的持久化列段。以 filler 为例：提交 **29.21 ms**，其中表 checkpoint 扣掉其写系统调用后占 **22.83 ms**；所有实际写调用 **1.42 ms**，两次同步合计 **2.17 ms**。初始化、建表、adapter 写对象都不在这 29.21 ms 内。

- **贵在哪一列？** 独立线程 CPU 探针：filler 的 15 表合计 26.86 ms，普通 Net 占 9.50 ms，其中仅 `__edadb_children_v1` 占 7.00 ms；routed 对应 26.19、9.26、7.33 ms。这一列包含 Wire、Segment、Point 等集合；filler 自动编码后实际有 **69 条物理段记录**（含有效性段），并非把一个 STRUCT 当一个值写一次。列、表时间为包含关系，不能与正式组墙钟相加。
- **为什么不只是扫描？** filler 的列 `WriteToDisk` 共 238 次。候选分析扫描 2.76 ms、实际编码扫描 2.04 ms；列写函数内、两次扫描以外还有 14.00 ms CPU。后者包括候选评分、编码状态建立及收尾等，不是全部花在压缩循环上。[DuckDB 1.5.6 实现](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/table/column_data_checkpointer.cpp#L274-L316)

**对照一：让引擎优先使用不压缩编码。** 只改变写连接的 `force_compression`，不改 iEDA、schema、事务、checkpoint 或同步。相同程序交替运行，每格 1 轮预热、6 轮测量；以下为各组中位数，ms，完整保存含关库。读取用未修改的配置在新进程中进行。

| 设计 | COMMIT：自动 → 不压缩 | 完整保存：自动 → 不压缩 | 完整读取：自动 → 不压缩 | 文件字节：自动 → 不压缩 |
| --- | ---: | ---: | ---: | ---: |
| filler | 29.21 → 19.53 | 90.10 → 80.10 | 78.15 → 79.17 | 5,517,312 → 6,303,744 |
| routed | 28.65 → 18.16 | 86.46 → 76.35 | 71.92 → 70.91 | 5,517,312 → 6,303,744 |

两份设计均 6/6 轮提交和完整保存更快，但文件增大 **14.3%**。filler 的嵌套 Net 列由 41 个 Constant 段和 28 个其他段变为 41 个 Constant 段和 28 个 Uncompressed 段。两次同步未减少，表内非写调用时间却从 **22.83 → 12.90 ms**；收益来自少做列编码相关工作，不是推迟落盘。引擎将 `force_compression` 标为调试开关，不建议直接改全局默认。

**对照二（优先候选）：只排除 FSST 字符串编码，其他编码仍自动选择。** 为什么更有针对性？DuckDB 在决定是否使用 FSST **之前**，已经用字符串样本建立编码表、试压并估算大小。即使最后选的是 Dictionary 或 Uncompressed，这段工作也已经发生。[1.5.6 的评分函数](https://github.com/duckdb/duckdb/blob/v1.5.6/src/storage/compression/fsst.cpp#L142-L188)

| 设计 | COMMIT：自动 → 排除 FSST | 完整保存：自动 → 排除 FSST | 完整读取：自动 → 排除 FSST | 两份库的字节数 |
| --- | ---: | ---: | ---: | ---: |
| filler | 29.11 → 22.38 | 89.66 → 83.27 | 78.74 → 78.87 | 均 5,517,312 |
| routed | 28.46 → 22.73 | 86.35 → 80.59 | 70.00 → 70.10 | 均 5,517,312 |

- **证据链：** 独立 3 轮函数探针，每个设计每轮均调用 `FSSTStorage::StringFinalAnalyze` **38 次**，耗 **6.15／6.48 ms 线程 CPU**（filler／routed，中位数）。实际落盘使用 FSST 的列段却只有 **1／0** 个：filler 只有 Instance 名字列，routed 没有。排除 FSST 后调用数为零，6/6 轮两份设计提交和完整保存都更快；两次同步仍约 2.1–2.2 ms。文件长度不变，不表示编码或文件内容逐字节相同。
- **取舍：** 对本次快速保存，优先验证在 EDADB **独占新建的 DuckDB 实例**设置 `SET disabled_compression_methods='fsst'`。两输入的完整读取中位数相差不到 0.2 ms，不宣称读加速。不修改 adapter、事务或同步；若写长字符串/更大设计，FSST 可能值得，先复测文件大小、完整保存及重开，不设成所有用户的默认策略。
- **验收边界：** 两个 A/B 和独立函数诊断共生成 92 份新库，均在新进程重开、核对 15 表 DDL 与所有行的嵌套值，恢复导出与对应原生 DEF 逐字节一致；没有模拟断电或重测 SQLite。各配置保留 1 线程、单事务、1 MiB 阈值及提交内两次同步。原始证据：[按轮时间与列 CPU](../../test/all_nested/commit_replay/evidence/pomelo-codec)、[实际物理编码](../../test/all_nested/commit_replay/evidence/pomelo-codec/storage.tsv)、[复算与复跑](../../test/all_nested/commit_replay/README.md#pomelo-列持久化与编码策略)。

## 23. 16 倍 routed GCD：两台机器、四条路线

**数据集。** 将同一真实 Sky130 routed GCD 沿 X 轴平移复制 16 份，重命名信号网、实例和 IO，并同步改写连接。共享两条电源网、两个电源 IO 和 Via 定义。输入从 **616,168 B → 10,229,331 B**；从输出数据库实查：

| 数据 | Instance | IO Pin | 普通 Net / Wire | Segment | Point | Net 的实例引脚引用 | 实例名中位长度 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 原 routed | 1,460 | 56 | 677 / 677 | 8,997 | 14,256 | 1,730 | 10 |
| 16 倍合成 | 23,360 | 866 | 10,832 / 10,832 | 143,952 | 228,096 | 27,680 | 15 |

**完整命令时间（ms，越低越好）。** 每台机器使用相同 DEF、LEF、二进制和热缓存策略；写新库，读在新进程中恢复完整 iDB。1 轮预热、4 轮正式，各路线在每个计时位置恰出现一次。两机并行，各机只让一个计时进程使用 CPU 2；DuckDB 1 线程、单事务、1 MiB checkpoint，SQLite 保留原有两笔事务。

| 路线 | cherry13 读 | cherry13 写 | pomelo 读 | pomelo 写 |
| --- | ---: | ---: | ---: | ---: |
| 原生 iEDA DEF | 1,130.10 | 174.73 | 374.73 | 56.87 |
| SQLite PK/FK，Ordered | 1,974.22 | 3,152.74 | 729.77 | 946.46 |
| DuckDB 全嵌套，自动编码 | 1,052.91 | 1,122.02 | 455.28 | 344.70 |
| DuckDB 全嵌套，仅排除 FSST | 1,054.04 | 1,090.09 | 453.35 | 332.10 |

**结果判断以同机配对为准。** 相对 SQLite，DuckDB 自动编码在两机的读、写均 4/4 轮更快。相对原生 DEF，DuckDB 自动编码完整读取在 cherry13 **4/4 轮更快**（配对耗时比 0.932），在 pomelo **4/4 轮更慢**（1.211）；完整写入仍分别约为文本的 6.98 和 6.08 倍。不能跨机器合成一个读写都快于文本的结论。

**只比读写操作：看粗体两列。** 下表为独立 3 轮阶段诊断的中位数，ms。原生列是同批完整 `def_init` / `def_save`，没有伪造对应的事务或文件打开子阶段。数据库“读对象”包含 iDB 重建；“写对象”包含转换、写数据和该阶段内的 Appender 刷批，不含 COMMIT。各阶段不必相加等于上表正式命令中位数。

| 机器 / 路线 | 读初始化 | **读对象 / DEF 读** | 写初始化 | 建表 | 建表提交 | **写对象 / DEF 写** | 数据或整库提交 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| cherry13 / DEF | — | **1,131.44** | — | — | — | **138.78** | — |
| cherry13 / SQLite | 0.50 | **1,873.21** | 0.25 | 6.42 | 115.50 | **2,458.58** | 508.93 |
| cherry13 / DuckDB 自动 | 42.82 | **926.76** | 73.31 | 11.00 | — | **575.51** | 455.05 |
| cherry13 / DuckDB 排除 FSST | 43.06 | **924.43** | 87.32 | 10.96 | — | **581.22** | 436.72 |
| pomelo / DEF | — | **373.85** | — | — | — | **57.31** | — |
| pomelo / SQLite | 0.36 | **682.23** | 0.17 | 2.61 | 1.24 | **913.87** | 16.44 |
| pomelo / DuckDB 自动 | 28.68 | **379.38** | 23.06 | 4.67 | — | **212.71** | 99.04 |
| pomelo / DuckDB 排除 FSST | 29.44 | **381.65** | 23.00 | 4.66 | — | **212.44** | 84.81 |

**大数据改变了编码取舍。** 默认 FSST 在小 routed 库未被选中，这次每库实际有 **2–4 个** FSST 物理段。原生 DEF 输出 10,498,299 B、SQLite 46,333,952 B；DuckDB 自动 8,663,040 B、排除 FSST 9,187,328 B（多 **512 KiB，6.05%**）。pomelo 上禁用后完整写入 4/4 轮更快，配对耗时比 **0.965**；cherry13 上 2/4 轮更快、配对耗时比 **1.001**，不能根据两组中位数相减宣称有稳定收益。两机的 DuckDB 即使只算写对象，仍慢于同批 DEF 约 **4.15× / 3.71×**（自动编码，cherry13 / pomelo）。优先优化对象写入，而非为了追平 DEF 一律禁用压缩。

- **为什么同一设置在两台机器上表现不同？** 独立 3 轮提交探针，默认 FSST 评分均调用 38 次：cherry13 中位 24.59 ms CPU，pomelo 10.34 ms；禁用后均为零。但 cherry13 自动组两次同步的合计墙钟范围为 **142–229 ms**，pomelo 为 **4.15–4.75 ms**。省掉 CPU 工作并不能保证每轮完整保存都缩短；这不是把全部跨机差异归因于硬盘。
- **验收与边界：** 两机 128 条宏观命令已按日志哈希及原始计时字段复核。48 份新库均在另一进程恢复，导出与独立原生 DEF 的 SHA-256 一致；每轮另核对 SQLite schema、完整性及 FK 和两份 DuckDB 的 15 表 DDL、逐表双向行差。独立提交诊断另有 12 份新库，不混入正式时间。重复同一块电路会增加层级前缀和路由的重复度；测的是这一类放大负载，不代表所有大芯片，也不是断电测试。

[cherry13 样本](../../test/all_nested/commit_replay/evidence/scaled-routed/cherry13/samples.tsv) · [pomelo 样本](../../test/all_nested/commit_replay/evidence/scaled-routed/pomelo/samples.tsv) · [生成器](../../test/all_nested/commit_replay/scale_routed.py) · [数据路径和复现命令](../../test/all_nested/commit_replay/README.md#cherry13--pomelo16-倍合成-routed-gcd)

<a id="single-design-capacity"></a>

## 24. 10 MB 至 20 GB：单个完整 routed 设计

按单个 DEF 的十进制字节数定规模，不按数据库大小、累计写量或重复运行次数计算。种子均为 Sky130 GCD 的 `iRT_result.def`。10 MB 复用 §23 已验证的 16 tile 输入，其余档位二维平铺同一种子。五档输入均已生成，同档两机的 SHA-256 一致；只有读回通过原生导出对照，才报告性能。

| 输入 | DEF 字节 | tile | 实例 | 普通 Net | 路由 Segment | 路由 Point |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 MB | 10,229,331 | 16 | 23,360 | 10,832 | 143,952 | 228,096 |
| 100 MB | 100,396,389 | 152 | 221,920 | 102,904 | 1,367,544 | 2,166,912 |
| 1 GB | 1,000,377,896 | 1,490 | 2,175,400 | 1,008,730 | 13,405,530 | 21,241,440 |
| 10 GB | 10,000,656,315 | 14,531 | 21,215,260 | 9,837,487 | 130,735,407 | 207,153,936 |
| 20 GB | 20,000,414,939 | 28,866 | 42,144,360 | 19,542,282 | 259,707,402 | 411,513,696 |

**如何读结果：** 10 MB 的完整命令和阶段时间在此均取 §23 三轮诊断的中位数，不混入四轮正式样本；其余档是单次容量测试。原生 DEF 直接读入和写出完整 iDB；SQLite 使用 PK/FK 有序扫描；DuckDB 使用全嵌套，自动编码与仅排除 FSST 分开。DB 写新库后由新进程读回，导出对照通过才报告耗时。首要对比是对象读、对象写；初始化、建表、提交及完整命令另列。

**汇报结论（pomelo，1 GB，单次）：** DuckDB 嵌套自动编码的对象读/写为 **101.005 / 21.840 秒**，SQLite PK/FK 为 **134.236 / 94.625 秒**。DuckDB 相对 SQLite 读快 **1.33×**、写快 **4.33×**；相对原生 DEF（**94.851 / 5.384 秒**），DuckDB 仍用 **1.06× / 4.06×** 的时间。这是读回完整设计并验证后的结果，不是把 1 GB 放大十倍的预测。

在 cherry13 的同一 1 GB 输入上，DuckDB 自动编码的对象读/写为 **310.728 / 63.977 秒**，原生 DEF 为 **349.084 / 27.010 秒**。这一对已验证样本中，DuckDB 读取耗时比为 **0.89×**，写入为 **2.37×**。因此“读取是否快过文本”要按机器报告；两台机器的写入在本次采样中都没有快过文本。

**作图或汇报：** [可直接导入 Excel 的 TSV](../../test/all_nested/commit_replay/evidence/gb-routed/results.tsv)，每行是同机同规模的一个已核验样本。两列耗时比均为“本路线对象操作 ÷ 同机同规模原生 DEF 命令”，**小于 1 才是快过文本**；空白表示无对应阶段。[分阶段明细与未完成项](../../test/all_nested/commit_replay/evidence/gb-routed/comparison.md) · [生成与复测步骤](../../test/all_nested/commit_replay/README.md#cherry13--pomelo1-gb-与-10-gb-单设计容量试验) · [两机回执复算](../../test/all_nested/commit_replay/gb_report.py)

**原始文件：** cherry13 `/tmp/sky130-gb.4r3cRxZg`；pomelo `/home/zhiyiwang/edadb-bench/sky130-gb.RLAXCmCh`。每个规模/后端的 `operations.jsonl` 保留单阶段时间，`monitor.jsonl` 保留内存记录；仓库只留输入标识、计时和校验回执，不收 GB 级生成文件。

**最终状态：** 10 MB、100 MB、1 GB 各有双机 × 四条路线通过，共 24 组可报告的读写对照。六个同机同规模对照中，DuckDB 嵌套（自动编码）的对象读、写都快于 SQLite PK/FK；相对原生 DEF，读有四组更快，写没有一组更快。这不是首次持久化保存的端到端加速比。

10 GB、20 GB 在两机上均因原生恢复进程触发 swap 保护而停止。四次原生尝试均无完整参照，另外十二组数据库路线未运行；缺少这十六组完整耗时，并非数据库读写失败或仍在排队。按本轮约定，只报告该保护条件下的单设计容量边界，不用若干小设计的累计吞吐代替。[最终容量矩阵](../../test/all_nested/commit_replay/evidence/gb-routed/capacity-matrix.tsv)

**逐档汇报：** [已完成规模](../../test/all_nested/commit_replay/evidence/gb-routed/completed.md) 按完成顺序追加。只有 cherry13 和 pomelo 各自四条路线全部验证通过，才发布该档的读写对照；排队、运行中和容量中止只出现在状态表。

### 相对原生 DEF 的加速比（读 / 写）

每格为**同机同输入的 DEF 命令耗时 ÷ 该路线对象操作耗时**，分别算读和写；大于 1 才比文本快，文本自身为 1 / 1。数据库不含初始化、建表及提交。这是[原始 TSV](../../test/all_nested/commit_replay/evidence/gb-routed/results.tsv)中“相对文本耗时比”的反方向，用未截断到毫秒的操作时间计算。

| 机器 | 单设计 DEF | SQLite PK/FK | DuckDB 嵌套（自动） | DuckDB 嵌套（排除 FSST） |
| --- | ---: | ---: | ---: | ---: |
| cherry13 | 10 MB | 0.604 / 0.056 | 1.221 / 0.241 | 1.224 / 0.239 |
| cherry13 | 100 MB | 0.646 / 0.091 | 1.236 / 0.425 | 1.232 / 0.425 |
| cherry13 | 1 GB | 0.878 / 0.108 | 1.123 / 0.422 | 1.142 / 0.449 |
| pomelo | 10 MB | 0.548 / 0.063 | 0.985 / 0.269 | 0.980 / 0.270 |
| pomelo | 100 MB | 0.621 / 0.060 | 1.066 / 0.287 | 1.059 / 0.290 |
| pomelo | 1 GB | 0.707 / 0.057 | 0.939 / 0.247 | 0.938 / 0.251 |
| 两机分别 | 10 GB | — | — | — |

**10 GB 独立重试（pomelo）：** 使用同一份 10,000,656,315 字节的单设计、同版程序及相同保护，固定 CPU 2，新增进程级 NUMA 节点 0/1 交错分配。原生 DEF 启动准入时有 147.4 GiB 可用，随后检测到本进程换页 317 MiB，中止；其余三路在重新评估可用内存时均未获准入。没有校验通过的原生整库读写时间，不计算数据库加速比。这是新增的容量尝试，不覆盖原五档矩阵，不是实测最大容量。[运行配置](../../test/all_nested/commit_replay/evidence/retry10g/pomelo/capacity-config.json) · [四路原始回执](../../test/all_nested/commit_replay/evidence/retry10g/pomelo/capacity.jsonl)

**bean4 单列。** 四路小设计冒烟已通过，正式 10 GB 输入与前两机的整文件 SHA-256 一致。验收使用 bean4 自己的文本参考，结果以运行目录 `formal/speedups.tsv` 中的 `verified` 行为准，不纳入前两机表格。查看[配置、心跳与复算入口](../../test/all_nested/commit_replay/README.md#bean4单一运行目录)。
