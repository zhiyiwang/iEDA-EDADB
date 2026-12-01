# DEF 全量读写：先判断该改哪一层

后续实测：[两后端的整库引擎参照，以及与真实 ORM 命令的差距](engine-reference.md)。两个批次分别使用各自的原生分母。

本轮是诊断，不是优化版本。iEDA 与 EDADB 的开发分支均为 `perf/def-throughput`，起点为配对里程碑 `milestone/ieda-edadb-ordered-scan-v1`：iEDA `071d1e7fd`，其 core gitlink 为 `03b43ee`。iEDA 仓库只新增测试、数据与报告；EDADB 生产代码未改。[冻结版完整对照](sky130-filler-results.md)保留 Lookup 和历史版本，本报告不跨批次相减。

## 完整命令：未超过原生 DEF

同批五轮中位数，单位 ms；倍数 = 本实现耗时 ÷ 原生耗时，越小越好。两后端每一轮的读和写都慢于该轮原生。

| 实现 | 完整读 | 读／原生 | 完整写 | 写／原生 |
| --- | ---: | ---: | ---: | ---: |
| 原始 iEDA DEF | 74.917 | 1.00× | 8.494 | 1.00× |
| SQLite Ordered | 126.829 | 1.69× | 371.297 | 43.71× |
| DuckDB Ordered | 268.415 | 3.58× | 24,984.467 | 2,941.43× |

五轮正式导出全部与原生 DEF 的 SHA-256 一致。另用独立进程在最后一轮库上核对 iDB 指针归属，并与直接解析的 iDB 比较，三个路径的 [1,784 条对象图记录](../../test/def_throughput/results/graph.tsv)一致。完整读进程的峰值 RSS 中位数：原生 272.3、SQLite 267.3、DuckDB 278.4 MiB；这是含 LEF 的进程峰值，不是 Net 的增量内存。

## 读取：只改最后一步组装不够

| 同库普通 Net；ms | SQLite | DuckDB |
| --- | ---: | ---: |
| A：原 SQL 取列并做摘要，不创建 Shadow | 53.190 | 87.975 |
| B：恢复完整 Shadow，不交付给 iDB | 82.359 | 115.889 |
| C：完整 `readIdbNet()`，交付给 iDB | 89.424 | 129.441 |
| 阶段开启的 Tcl 读命令减 C（逐轮相减后取中位数） | 36.681 | 141.093 |

- **SQLite** 要省 51.912 ms。维持其余路径不变，则普通 Net 的时间预算约为 **38 ms**（74.917 − 36.681）；现有 B 单独就要 82 ms。仅把最终 `fromShadow` 做快不是充分方案。优先试 core，且需回到完整命令看是否节省足够；不能把 A/B/C 的差值直接分配给 adapter。
- **DuckDB** 即便假设普通 Net 恢复完全免费，诊断中剩余仍约 **141 ms**，高于整次原生读。必须同时关注非 Net 工作：初始化 48.256 ms、Instance 40.170 ms、SpecialNet 19.313 ms。优先选择多个类可共用的改动，而非为 Net 特化。
- 两后端各执行普通 Net 的 8 条 SELECT（1 个根、7 条子路径），读出 **30,107 行、232,356 个字段**，与独立重算的摘要一致。[实际查询与计划](../../test/def_throughput/results/plans.tsv)显示 SQLite 三条路径需临时 B-tree；DuckDB 八条均为扫描并排序。这是工作量证据，不是排序耗时。Filler 的 VirtualPoint 索引表为空，不由这批样本推断其非空性能。

## 写入：数据循环和新库固定成本是两个问题

| 真实 schema 的独立运行；ms | SQLite | DuckDB |
| --- | ---: | ---: |
| 只建空库，含初始化、schema 提交及关闭 | 74.075 | 202.545 |
| 其中：建表／建索引操作，不含提交 | 5.893 | 21.646 |
| 其中：schema COMMIT | **67.252** | **27.645** |
| 新库 + 1 个 Net、1 个 Wire，含两次提交及关闭 | 125.901 | 270.745 |
| 其中：执行两条数据 INSERT | 0.268 | 2.340 |
| 其中：数据 COMMIT | 47.227 | 30.514 |

- **仅优化 INSERT 无法达标。** 空库 schema COMMIT 五轮范围：SQLite 66.084–85.494 ms、DuckDB 19.291–27.847 ms；两者的最短样本都超过原生完整写的五轮最大值 8.856 ms。这是本机、当前两事务实现的实测限制，不是数据库的理论下界。
- **写完的承诺不同**：对完整进程单独跟踪，原生 DEF 未调用 fsync/fdatasync；[SQLite](../../test/def_throughput/results/sqlite-sync.txt) 有 10 次成功的 fdatasync（日志、目录、库），[DuckDB](../../test/def_throughput/results/duckdb-sync.txt) 有 5 次成功的 fsync（WAL 和库）。计数包含进程结束，不等于都发生在某一次 COMMIT 内，也不能换算成毫秒。仍以原生 8.494 ms 为产品目标，不降低数据库持久性来制造胜出。
- 另一次[完整写阶段诊断](../../test/def_throughput/results/write-detail.tsv)中，SQLite 总计 418.169 ms，普通 Net writer 197.129 ms，design 提交 127.749 ms；DuckDB 总计 25,072.651 ms，普通 Net writer 20,280.669 ms，design 提交 525.998 ms。DuckDB 先改写入循环有很大实用价值，**但只改这个循环还不够追平文本**。writer 时间包括 Shadow 转换、父子遍历和后端执行，不是单项 SQL 时间。

## 建议的最小改动及验收顺序

1. **先试一项读改动**：在 SQLite [父键比较](../../core/include/edadb/backend/sqlite/DbStatement4Sqlite.h#L51)中，比较当前文本单元与已持有的父键时，直接比较字节及长度，不为每次比较构造临时 `std::string`。保留类型、NULL、完整祖先键与 BINARY 顺序检查，临时指针不跨 step。先以空串、前缀键及反序子表作反例，再复跑 B 与完整读；没有完整命令收益就不推广。DuckDB 的独立候选是减少[空值检查与取值两次获取同一单元](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L143)，不是把 SQLite 的结论直接移植。
2. **写分两种目标**：若先降低 DuckDB 的 25 秒，针对普通 Net 做同事务、同约束的批写对照，替换[逐行 Execute](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L229)，计入 flush/commit，验证父行可见、失败回滚、重开正确。若目标是首次完整写低于 8.494 ms，则先单独试验 schema 和 design 共用一次持久事务，并检查失败后的新库语义；即使少提交一次也不保证达标。模板库复制、已有库增量保存必须另立口径。
3. **暂不做**：不换字符串 PK、不删除 FK/索引、不去掉顺序重建、不重写所有 adapter、不降低同步。当前证据没有要求这些改动，局部查找和更新仍需保留。候选在 filler 通过后再用真实 routed DEF 复测，同一后端的完整读、完整写均稳定胜过原生才算达标。本轮未验证批写原型、掉电恢复或 routed 外推。

## 怎么测

- **同一份输入**：Sky130 GCD `iPL_filler_result.def`，726,155 字节；2,604 个 Component、677 个普通 Net。复用并核对冻结批次的原生 iEDA、SQLite、DuckDB Release 二进制哈希。cherry13，热缓存，CPU 2；每轮换路线顺序，预热 1 轮、正式 5 轮。DuckDB 固定 1 线程。
- **完整读／写**：Tcl 分别计 `def_init`／`def_save` 或 `edadb_read`／`edadb_write`。读恢复整个 iDB；写从已经加载的 iDB 生成新文件，数据库含 schema 和 design 两次提交。LEF、读后 DEF 导出和故障诊断不进入正式时间。不把预建库、关闭同步或推迟提交当作加速。
- **写入诊断**：两后端均用生产初始化创建 41 表、27 个 PK、26 个 FK；SQLite 有 13 个显式父键索引，DuckDB 无这 13 个显式索引。测试①只建库，②在另一次事务写入 1 个 Net 和其 1 个 Wire，③实际完整设计。①②调用结束含关库，正式写命令的终点是 Tcl 返回；比较固定成本时主要看共同的 schema COMMIT。重开后验证 DDL、行数及父子关联。
- **读取诊断**：每轮每后端的 A/B/C 都读该轮同一个库。A 重放普通 Net 的 8 条真实查询，逐列取值并计算摘要，无 Shadow；B 用既有 Ordered 游标构造、统计、释放完整 Net Shadow；C 用完整读中的阶段计时，测此前置依赖已经就绪时的 `readIdbNet()`，含根顺序交付、`fromShadow`、iDB 组装和清理。A 按表依次扫描且有校验工作，B/C 调度和分配不同；差值不是某个函数的独占耗时。

[复现命令](../../test/def_throughput/README.md) · [完整命令逐轮样本](../../test/def_throughput/results/commands.tsv) · [分层逐轮样本](../../test/def_throughput/results/layers.tsv) · [中位数与范围](../../test/def_throughput/results/statistics.tsv) · [版本及哈希](../../test/def_throughput/results/manifest.json)
