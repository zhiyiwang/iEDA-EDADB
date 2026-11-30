# Sky130 GCD filler 有序扫描结果总结：DuckDB 与 SQLite

**最新同批对照：** 原生 DEF 读／写 **75.307 / 8.536 ms**。SQLite 完整读取 Lookup **138.163** → Ordered **125.956 ms（1.10×）**；DuckDB 单线程 **20,741.590** → **269.106 ms（77.08×）**。两者 Ordered 均未快于文本，也不改变写入。旧版／优化版读写、DuckDB 父键索引单独对照及全部样本见[总报告第 11 节](duckdb-filler-results.md#full-comparison)。[第 10 节](duckdb-filler-results.md#original-schema-rerun)保留原 schema 的逐类诊断；以下是更早批次。

- **两轮不要混读：** 首轮只接 TrackGrid 和 SpecialNet，DuckDB 完整读取少 2.35%；后续全量批次已覆盖普通 Net 和其余 DEF root。两轮各自与同一二进制的 Lookup 对照，写入路径没有改变。
- **测试口径：** Sky130 GCD `iPL_filler_result.def`，726,155 字节、2,604 个 Component、677 个普通 Net。全量读取实验以 iEDA `2df29f4bd` 加 adapter 改动、EDADB dev `03b43ee` 构建 Release；在 cherry13 固定 CPU 2、热缓存，DuckDB 1.5.6 单线程。每个后端用同一二进制和数据库交替读，预热 1 对、正式 5 对取中位数。计完整 `edadb_read`，不计加载 LEF、导出和校验；各轮导出与原生 DEF 逐字节一致。

## 首次全量读取：15 个 root（含普通 Net）

- **DuckDB：20,683.565 → 268.896 ms，快 76.92×；SQLite：136.917 → 125.655 ms，快 1.09×。** 两者各 5 对均变快，但 Ordered 耗时仍分别是历史原生 DEF 的 5.66 倍、2.65 倍。
- **决定性变化是普通 Net 也走了有序子游标。** 独立诊断里，DuckDB 的普通 Net 从 20,002.176 ms 降至 130.262 ms；不是把名字顺序当作 DEF 顺序，而是扫描后按 `_order_sd` 交付，再恢复 iDB 关系。反序 SpecialNet 也不再回退。代价是部分 root 需要暂存一个 family；本次小设计的进程峰值接近，不能外推到大设计。[完整结果与审计见第 8 节](duckdb-filler-results.md#8-全部-15-个-def-root-使用-orderedcursor)。

## 首轮读取：为什么只改两类时收益不大？

- **DuckDB 完整读取：** Lookup **21,488.859 ms → Ordered 20,984.815 ms**，中位数少 **504.044 ms（2.35%）**，5 对均变快。相对历史原始 iEDA 的 **47.484 ms**，有序模式仍耗时 **441.93 倍**。
- **收益上限由优化范围决定。** 独立 Lookup 诊断里，TrackGrid 和 SpecialNet 合计仅 **465.754 ms**（7.374 + 458.380），普通 Net 单项就有 **20,810.552 ms**。即使前两项耗时降到零、其他阶段不变，这次诊断也只能省约 **0.47 秒**。切换后两项实测为 **2.675 / 19.473 ms**；SpecialNet 局部快 **23.5 倍**，不能把这个倍数套到整次读取。阶段诊断独立运行，不与正式中位数逐项相减。
- **为什么没切普通 Net？** 新游标按存储主键扫描；普通 Net 的 adapter 按 `_order_sd` 创建 iDB 对象，再恢复关联。直接改成按名字交付不能保证相同行为，因此本轮仍逐父查询子表。历史 [Point/ViaRef 执行计划](../../../../../scripts/edadb/performance/duckdb-filler/results/20261117/query-plans.txt#L248)显示复合父键过滤走 `SEQ_SCAN`；补建 13 个索引也未改变 6 个代表性访问路径。这支持优先减少重复查询，但**不能认定普通 Net 的 20.8 秒全花在扫描上**。
- **SQLite 完整读取：** Lookup **137.612 ms → Ordered 139.534 ms（+1.40%）**，5 对中 4 对更慢。阶段诊断的 SpecialNet 为 **6.920 → 7.164 ms**，没有 DuckDB 那样的局部收益。未单独测量排序或游标维护成本，不把这 1.40% 归因于某个内部操作。
- **历史读取参照（ms，不与本轮混算收益）：** 原始 iEDA **47.484**；未优化 / 已优化 SQLite **11,931.378 / 103.668**；旧 DuckDB 单线程 / 默认 40 线程 **20,656.599 / 23,431.180**。40 线程配置的进程同样只绑定 CPU 2，不是 40 核跑分。

**为什么“每张子表只查一次”不一定更快？**

- **省的是反复启动查询，不是返回的数据。** 完整恢复仍须逐行取字段、识别父对象、恢复 Shadow 并组装 iDB。有序游标不再为每个父对象绑定和重启子查询，但要求结果按完整父键排序，并在推进时比较键以判断一组子记录在哪里结束。
- **SQLite 的旧路径并非每次都全表扫描。** 在本轮数据库上单独用 `EXPLAIN QUERY PLAN` 检查 SpecialNet → Wire → Segment → Point：按三个父键等值过滤的 Lookup 显示 `SEARCH … USING INDEX`；按三个父键和 `_vec_idx` 排序的 Ordered 显示 `SCAN … USING INDEX` 加 `USE TEMP B-TREE FOR RIGHT PART OF ORDER BY`。现有索引能定位父组，却不能提供组内 Point 的完整顺序。新路径用一次有序扫描替代多次索引查找，并不等于免排序，也不等于少取行。
- **证据边界：** 这是本轮 SQLite 一个代表性叶子表的计划，不是 DuckDB 的计划，也没有测出排序独占多少毫秒。DuckDB 的主要限制是普通 Net 未切换；SQLite 则是已切换部分也没有测出净收益。两者不应归结为同一个“scan 慢”。

## 早期读取专项：写入仅用于准备（正式写入见第 11 节）

- **历史完整写入中位数（ms）：** 原始 iEDA **6.855**；未优化 / 已优化 SQLite **2,277.177 / 391.170**；旧 DuckDB 单线程 / 默认 40 线程 **24,859.674 / 29,233.615**。旧 DuckDB 单线程诊断中，Net 写入约 **20.17 秒**，最终提交约 **0.47 秒**，主要耗时不在最后一次提交。
- **首轮写库只为准备读对照：** SQLite **465.956 ms**、DuckDB **24,944.169 ms**，各一次。写入仍逐行执行 INSERT，未改事务或 PK/FK；这两个数不是写性能基线，也不能证明约束检查是主因。

## 下一步

独立的[纯 EDADB 快测（第 9 节）](duckdb-filler-results.md#core-read-cost)不经过 adapter，也不比较 DEF：同一三层对象图上，DuckDB 的整数键 / 字符串键 Ordered 分别快 68.31× / 54.33×；SQLite 分别少 0.725 ms / 多 0.212 ms。此数据不能与上面的 Sky130 时间相减来估算 adapter 成本。

- **读再测更大的设计：** 全量模式为了按原顺序组装对象，会暂存部分 family。需扩大 routed 数据量，检查内存增长、临时排序和剩余阶段耗时，再决定是否更改默认模式。
- **写另做单变量对照：** 固定 schema、约束、线程和事务，只换逐行执行与批量写入；分开报告数据写入和提交。不要用本轮读实验预测写入收益。
- **复核入口：** [完整报告、编译及运行命令](duckdb-filler-results.md)；[本轮原始样本与两后端审计](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/)。
