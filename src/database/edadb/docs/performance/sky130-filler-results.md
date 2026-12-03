# Sky130 GCD filler：原生 DEF、SQLite、DuckDB 读写对比

**原生 DEF 读写最快。** 全量 Ordered 让 DuckDB 的完整读取从 20.74 秒降到 269 毫秒，让 SQLite 从 138 毫秒降到 126 毫秒；它不改变写入。

本页保留 Ordered Scan v1 原始成绩。其后的独立写优化见[关系表 Appender 里程碑](duckdb-relational-appender.md)：同表、同约束、同事务，只更换 DuckDB 写入方式。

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

**DuckDB 三组怎么区分（引擎均为 1.5.6）：**
- **初版**（iEDA `2df29f4bd` / core `8b8566a`）：关系表 PK/FK，Lookup 为每个父对象查子表；40 线程和 1 线程是同一个程序的两种配置。
- **当前版**（iEDA 全量 reader 提交 `3c9a61099` / core `03b43ee`）：保留相同 schema、逐行写入和默认 Lookup，新增可选 Ordered Scan。固定 1 线程，继续用 Lookup 几乎不变；同一程序切 Ordered 才从 20,741.590 降至 269.106 ms。
- **当前版＋13 个索引**：仍用当前版 Lookup，只在数据库副本的子表上补建父外键列索引，不改父表主键。Point 按 Net、Wire、Segment 三列查子记录，实测[执行计划](../../../../../scripts/edadb/performance/duckdb-filler/results/20261117/query-plans.txt#L248)仍是顺序扫描。

[DuckDB 1.5 官方文档《ART Index Scans》](https://duckdb.org/docs/1.5/guides/performance/indexing#art-index-scans)明确说明：

> Indexes are only eligible for index scans if they index a single column without expressions.

即只有不含表达式的**单列**索引才有资格用于 ART 索引扫描。DuckDB 支持 `PRIMARY KEY (a, b)` 并据此检查唯一性；但即使 `SELECT * FROM t WHERE a = ? AND b = ?` 指定了完整主键，也不能用**这个多列索引**做点查。该限制不排除优化器使用另建的合适单列索引。

## 3. 读取结论：少发查询，不等于少读数据

- **省掉的是逐父查询。** 在[独立的多矩形回归用例](../../test/ordered_paths/README.md)中，26 条子表路径从 30,575 次 SELECT 降到 26 次。普通 Net 的 Point 表从 8,998 次查询降到 1 次，但两种方式都要取回 14,259 行。这里测的是 SQL 执行次数，不是上表 filler 的耗时。
- **时间收益取决于旧查询有多贵。** filler 上，SQLite 的 Lookup 已能用父键索引，切 Ordered 只省 **12.207 ms（8.84%）**；DuckDB 原来对普通 Net 后代反复扫描，切 Ordered 省 **20,472.484 ms（98.70%）**。两后端各 5 对正式样本均变快。
- **为什么仍慢于文本？** 数据库仍要取列、比较父键、恢复 Shadow，再由 adapter 按业务顺序组装 iDB。独立测普通 Net、只恢复到 Shadow 时，SQLite / DuckDB Ordered 已分别用 **82.293 / 116.585 ms**，说明成本不只在 adapter。不能用这批数与整库中位数相减分摊耗时；下一步应在同一投影分别测“只取列 → 完整 Shadow → 最终 iDB”。[计时边界和样本](duckdb-filler-results.md#original-schema-rerun)

## 4. 写入结果

- **SQLite：** 合并建表事务和 design 写事务等改动后，写入从 **1,895.904** 降至 **376.497 ms（5.04×）**。这是整体收益，不是单项事务优化的独立收益。
- **DuckDB：** 初版与当前版都逐行写入；固定 1 线程，完整写入分别为 **24.83 秒、24.87 秒**，未见改善。Ordered 是读策略，不能用它的读加速比推算写入收益。

## 5. 可尝试的优化（以本里程碑为基线，收益待验证）

| 优先级 | 假设与依据 | 建议的最小对照 |
| --- | --- | --- |
| 1 · DuckDB 写入 | 逐行执行 INSERT 可能比最后一次提交更值得优化：[独立诊断](duckdb-filler-results.md#5-慢在哪里)中 Net 写入约 20.17 秒，最终提交约 0.47 秒；前者不是纯 SQL 时间。 | 只对 Net 路径比较逐行执行和 Appender 批写。保持 PK/FK、事务和持久性不变，分别记录数据写入、刷批、提交及完整写命令；注入一次失败验证整批回滚。 |
| 2 · EDADB 读取 | 普通 Net 单独恢复到 Shadow 仍需取列、解码和分配子集合，暂不清楚哪项最贵。 | 按第 3 节用相同 SQL、相同字段分别测只取列、恢复 Shadow、恢复 iDB。若分配采样确认容器扩容是热点，再单独试减少扩容；不为预分配额外发计数查询。 |
| 3 · iEDA 对象交付 | Ordered 按键扫描，但部分根对象须按业务顺序交付。暂存整个 family 并排序可能有成本，尚无证据说明值得移除。 | 先测普通 Net 的暂存、排序和峰值内存。若占比明显且能验证 `_order_sd` 连续、唯一，可试按下标放置并顺序交付；条件不满足时保留原路径。 |

建议一次只改一项：先在 filler 做同机对照，再用 routed 检查能否推广。以完整读或写命令是否稳定变快为准；阶段变快但整库未改善，不计为收益。读后还应核对原生 DEF、vector 顺序和 Pin 引用。
