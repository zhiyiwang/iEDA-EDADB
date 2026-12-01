# DEF throughput：首轮决策实验

从仓库根目录执行。使用[冻结版本及构建说明](../../docs/performance/duckdb-filler-results.md#full-comparison)的三个 Release 二进制；`commands.py` 默认从冻结 manifest 取路径，并在计时前核对文件哈希。路径变化可传 `--native`、`--sqlite`、`--duckdb`。所有输出目录必须是新目录。

```bash
testdir=src/database/edadb/test/def_throughput
out=$(mktemp -d /tmp/def-throughput.XXXXXXXX)
export SQLITE_BUILD=$PWD/build-release DUCK_BUILD=/tmp/edadb-sky130-duckdb-20261117/build
export DUCKDB_ROOT=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
bash "$testdir/prepare.sh" "$out/tools"
python3 "$testdir/../ordered_paths/build_graph.py" "$SQLITE_BUILD" "$out/sqlite-graph"
python3 "$testdir/../ordered_paths/build_graph.py" "$DUCK_BUILD" "$out/duckdb-graph"
python3 "$testdir/commands.py" "$out/full"
python3 "$testdir/layers.py" "$out/full" "$out/tools" "$out/layers"
bash "$testdir/graph_check.sh" "$out/full" "$out/sqlite-graph" "$out/duckdb-graph" "$out/graph"
python3 "$testdir/commands.py" "$out/sync" --sync-trace
python3 "$testdir/publish.py" "$out/full" "$out/layers" "$out/graph" "$out/sync" "$out/tools" "$out/evidence"
```

- **完整命令**：每轮每后端写新库；另一进程读同库；每次导出与原生 DEF 核对。LEF 加载、写前 DEF 解析、读后导出均在 Tcl 计时外。第 0 轮预热，正式 1–5 轮；CPU 2，热输入，DuckDB 单线程；阶段开关和 `strace` 不进入正式时间。
- **普通 Net 读**：在每轮刚写的同一库上，A 重放实际截获的 8 条 SELECT（取全字段，不构造 Shadow）；B 用生产 Ordered 游标恢复并释放完整 Net Shadow；C 在另一个完整读进程里计 `readIdbNet()`，此时其依赖已恢复。A/B 不含连接初始化。A 含内容摘要、按表依次扫描，不冒充 B 的函数级独占时间。RSS 是各进程的高水位，不是某阶段分配量。
- **固定写成本**：调用生产 `initWriteDb()`，分别只建全 schema、再提交 1 个 Net 和 1 个 Wire；小例子的两条 INSERT 是合法 SQL，不是完整 adapter 性能。库关闭后独立重开，比对与整库相同的 DDL 摘要、父子关联和行数。完整写的阶段诊断另跑一次；不把 DDL 子阶段加回完整耗时。
- **独立校验**：SQLite Python 游标重算每个字段的摘要；同一份设计在两后端必须通过；`graph_check.sh` 核对 iDB 实例、Pin 和 Net 的归属、反向引用及导出。同步调用另外用 `strace -f -yy` 检查，不能用其耗时作性能结论，也不代表已验证掉电。

## 第二轮：整库引擎参照与父键对照

[结果与决策](../../docs/performance/engine-reference.md)。需要上一轮相同的三个产品二进制、`full/5-{sqlite,duckdb}.db`、`trace-{sqlite,duckdb}.so` 和 `duck-sql`，以及 SQLite 开发库和 DuckDB 1.5.6 SDK。编译和功能回归可以并行；**等它们全部结束**再串行跑性能。

```bash
testdir=src/database/edadb/test/def_throughput
out=$(mktemp -d /tmp/def-engine.XXXXXXXX)
seed=/tmp/def-throughput.1PHQie2q/full
tools=/tmp/def-throughput.1PHQie2q
sdk=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
g++-10 -O3 -DNDEBUG -std=c++17 "$testdir/engine.cpp" -I"$sdk" -L"$sdk" \
  -Wl,-rpath,"$sdk" -lduckdb -lsqlite3 -o "$out/engine"
git -C src/database/edadb/core apply --check "$PWD/$testdir/engine-results/sqlite-text-key.diff"
git -C src/database/edadb/core apply "$PWD/$testdir/engine-results/sqlite-text-key.diff"
python3 "$testdir/build_candidate.py" build-release "$out/candidate"
python3 "$testdir/engine_suite.py" setup "$out" "$seed" "$tools"
python3 "$testdir/engine_suite.py" bench "$out" "$seed" "$tools"
python3 "$testdir/engine_suite.py" audit "$out" "$seed" "$tools"
git -C src/database/edadb/core apply -R "$PWD/$testdir/engine-results/sqlite-text-key.diff"
```

`build_candidate.py` 只重编受 SQLite statement 头影响的四个生产编译单元，在临时目录替换归档并重新链接，**不会覆盖基线二进制**。运行时令原版与候选读同一个 SQLite 文件，隔轮颠倒先后顺序。第 0 轮预热、1–5 轮正式。筛选标准：五对均更快、配对改善中位数至少 2%、正确性通过，才建议推广；这是工程筛选线，不是置信区间。写入参照使用每次新建的实际文件，退出时若目标已存在则拒绝覆盖。
