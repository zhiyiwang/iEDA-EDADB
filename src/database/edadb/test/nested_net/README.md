# 真实 iDB 普通 Net：三种存储布局的配对实验

**问题**：同一份 iDB，DuckDB 原生 LIST/STRUCT 比 SQLite／DuckDB 多表关系实现快多少？分别判定读和写。不测试 Parquet，不替换 EDADB 产品后端，不承诺局部更新。

| | SQLite 关系对照 | DuckDB 关系对照 | DuckDB 嵌套候选 |
| --- | --- | --- | --- |
| 存储 | 产品普通 Net 的 8 张表、原 PK/FK 和索引 | 产品普通 Net 的 8 张表、原 PK/FK | 一行一个 Net，以名字为 PK，独占子集合为 LIST/STRUCT，Pin/Via 仍为引用 |
| 写入 | 可复用的最多 64 行 INSERT | 每表 Appender，最多 1,024 行一个 DataChunk | 同一 Appender/Chunk 实现，最多 1,024 个 Net 一个块 |
| 读取 | EDADB OrderedCursor，根按业务顺序恢复 | 同左 | SELECT * FROM Net ORDER BY ord；直接解码子向量，沿用相同 fromShadow |
| 提交 | 新文件；建表、数据各一次事务，DELETE journal、FULL | 新文件；相同事务边界，默认持久提交 | 同左 |

**边界**：写从原生 DEF 已加载的真实 iDB 开始，包含 toShadow、两条关系路径和候选共用的类型化缓冲、打开新库、DDL、插入、提交、关闭、临时数据释放。读从已有 LEF/非普通 Net 的依赖对象开始，此时普通 Net 列表为空，另一个进程打开刚写的库，到 Net、Wire、Segment、Point 和共享引用恢复完毕、库已关闭为止。测试程序使用产品 Ordered API 和恢复逻辑；批量写是实验对照，不是产品默认 writer。三条路线都不计 LEF/输入 DEF 的解析或校验导出。根顺序保留 ord，内部成员通过列表或现有位置字段恢复。不是整库时间，不比较另一批原生 DEF 时间。原型暂存普通 Net 全族；块大小不等于进程的内存上限。

**复现**（cherry13，从 iEDA 根目录；两个已有 Release 构建应与同一 core gitlink 配对）：

```bash
testdir=src/database/edadb/test/nested_net
work=$(mktemp -d /tmp/net-snapshot.XXXXXXXX)
sdk=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
python3 "$testdir/build.py" "$work/bin" build-release /tmp/edadb-sky130-duckdb-20261117/build "$sdk" "$testdir/frozen-codec"
python3 "$testdir/run.py" "$work/bin" "$work/formal" scripts/design/sky130_gcd/result/{iPL_filler_result,iRT_result}.def
g++ -O2 -std=c++17 -I"$sdk" src/database/edadb/test/net_identity/duck_sql.cpp -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -o "$work/duck-sql"
for case in iPL_filler_result iRT_result; do
    python3 "$testdir/audit.py" "$work/formal/$case" "$work/duck-sql"
done
```

- 正式计时：每输入 1 轮预热、6 轮正式；遍历三路线全部 6 种次序。每轮六个独立进程在同一 NUMA socket 不同物理核并行加载依赖，到管道屏障后全部静止；逐一固定到 CPU 2 放行写和读，DuckDB 1 线程。统计配对的“关系耗时 / 嵌套耗时”；原始表也记录含 LEF 的进程峰值 RSS。完整 DEF SHA 和有序 Pin 反向引用摘要与原生均须相等。
- 独立核对：`audit.py` 用 SQL 导出嵌套数据，用 Python 展开成 8 种记录，和两种关系库比较每一列、NULL、顺序字段及记录重数。可给 `--production-sqlite 原始整库.db` 再和未修改产品写出的 8 表比对。正式成绩不计审计用时。
- 含特殊网的 fixture 即使没有普通 NETS 段，原生解析也可能预建无布线的 Net。读端准备先确认无布线，再调用产品同样的 `IdbNetList::reset()` 清除占位和反向指针，三条路线从相同的空表开始。候选只承诺对 writer 生成的有效顺序往返，不是任意外部 SQL 更新后的迁移/修复器。
- 边界用例：从 `../run_idb_roundtrip_regression.sh` 加载 fixture 函数，依次运行 `generate_via_branch_fixture "$ROUTED_DEF" "$work/via.def"`、`generate_net_branch_fixture "$work/via.def" "$work/net.def"`，对 `net.def` 用 `--rounds 1` 作正确性门槛；对正式输出的 `iPL_filler_result/dependencies.def` 用 `--rounds 3` 测零普通 Net 的固定开销。两个诊断均不混入正式表。

## 首次保存：合并嵌套 DDL 与数据事务

在新的空工作目录按上文构建两个测试程序和 `duck-sql` 后运行。旧的 `nested` 仍先提交建表，再提交数据；`nested-single` 只省略中间的 `COMMIT; BEGIN`。两者均维护名字 PK，并计入 Appender 关闭、最终提交和数据库关闭。

```bash
src=scripts/design/sky130_gcd/result/iPL_filler_result.def
duckbuild=/tmp/edadb-sky130-duckdb-20261117/build
python3 "$testdir/build_command.py" "$duckbuild" "$work/hybrid" "$work/bin/store.o"
python3 "$testdir/run.py" "$work/bin" "$work/formal" "$src" --single-commit --rounds 8
empty="$work/formal/iPL_filler_result/dependencies.def"
for route in nested nested-single; do
  python3 "$testdir/probe_write.py" "$work/bin/duckdb" "$work/formal/manifest.json" "$work/probe-$route" "$empty" "$src" --route "$route" --rollback-cli "$work/duck-sql"
done
python3 "$testdir/audit.py" "$work/formal/iPL_filler_result" "$work/duck-sql" --round 8 --nested-route nested-single
python3 "$testdir/command_compare.py" "$work/hybrid/iEDA" "$work/whole" "$work/duck-sql"
python3 "$testdir/compare_pairs.py" "$work/formal/samples.tsv" "$work/whole/commands.tsv"
```

- 分段只在诊断进程开启。正式试验中四路线轮换顺序，独立进程写新文件、重开、恢复真实 iDB；不混入故障注入、导出和逐字段审计。
- 整库实验在构建目录生成 adapter 副本，只替换普通 Net 的读写分派；其余 root、现有事务、Tcl 和安装的 iEDA 不变。嵌套表与其余数据使用同一个文件和同一条 EDADB 连接。整库读不以输入 DEF 补 Net。
- 新库失败在 Appender 关闭后、数据提交前注入。外部 SQL 进程检查已提交内容；独立 Net 快照重试使用**新的文件**，不承诺覆盖或修复旧库。
- 原始文件：`sqlite.sql` 和 `duckdb.sql` 从产品库 catalog 抽取；`frozen-codec/` 是既有 idb-graph-20261027-r2 的两个未修改头文件，构建时校验 SHA。嵌套布局不提供子行独立 SQL FK 或原地更新协议；本实验没有测试掉电或不同机器。
