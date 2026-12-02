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

## 3. 读取结果

- **DuckDB：** Lookup 为每个父对象查询子记录；Ordered 让全部 15 个 DEF root（含普通 Net）使用有序游标，按表路径连续取子记录，adapter 仍按所需顺序组装对象。同库切换快 **77.08×**，而仅补父键索引未变快。[按类诊断](duckdb-filler-results.md#original-schema-rerun)显示主要收益来自普通 Net。
- **SQLite：** 父键索引等改动已让 Lookup 比未优化版快 **137.14×**；在已优化库上切换 Ordered 再快 **1.10×**。两个后端各 5 对样本均是 Ordered 更快，但都没快过原生 DEF。

## 4. 写入结果

- **SQLite：** 合并建表事务和 design 写事务等改动后，写入从 **1,895.904** 降至 **376.497 ms（5.04×）**。这是整体收益，不是单项事务优化的独立收益。
- **DuckDB：** 初版与当前版都逐行写入；固定 1 线程，完整写入分别为 **24.83 秒、24.87 秒**，未见改善。Ordered 是读策略，不能用它的读加速比推算写入收益。
