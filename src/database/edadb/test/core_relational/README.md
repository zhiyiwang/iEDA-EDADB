# DuckDB core Appender：纯关系 iEDA 验收

本目录不参与产品构建。四路是冻结原生 DEF、冻结 SQLite、冻结 DuckDB、HEAD adapter + 新 DuckDB core。普通 Net 始终用关系表；不使用 `nested_net/build_command.py`、`store.o` 或 Instance 实验开关。[旧混合实验](../nested_net/instance_append/README.md)另行复现。

**本轮验收**（2026-11-30）：唯一收录的候选 SHA-256 为 `7e35b3c1fc8ed4430d548d89aa34b31295a260941cd80ddd40d44424a975ac81`。[构建指纹](results/20261130-7e35b3c1/build/build.json) · [逐表双向差](results/20261130-7e35b3c1/check/tables.tsv) · [schema 指纹](results/20261130-7e35b3c1/check/schema.tsv) · [逐表回滚](results/20261130-7e35b3c1/check/rollback.tsv) · [15 个 fixture](results/20261130-7e35b3c1/cases/cases.tsv)。41 表、34,358 行对两份原库均无差异；15/15 **字节相等**，均未用规范化。这里没有执行旧 SQLite 用例的反序扰动，不能把这个结果解读为反序测试。功能 fixture 最多 3 并行（CPU 16–18），不取耗时。

### 构建与资源

从仓库根执行。此次固定工作目录为 `/tmp/ieda-core-relational.c96GGbgb`；复测另取新目录，脚本拒绝复用已有输出。cherry13 的冻结构建为 `/tmp/edadb-sky130-duckdb-20261117/build`。不运行其中的 make，不更新生产文件、gitlink、基线可执行文件或归档。

```bash
p=src/database/edadb/test/core_relational
w=$(mktemp -d /tmp/ieda-core-relational.XXXXXXXX)
export PYTHONDONTWRITEBYTECODE=1
python3 "$p/build.py"                         # 只查真实 .o.d、产品源码、三个 .a 与链接命令指纹
bash "$p/fixtures.sh" "$w/fixtures" > "$w/fixtures.sha256"
# core ready 后；如 core 在独立仓库，加 --core /path/to/edadb
/usr/bin/time -v -o "$w/build.time" taskset -c 24 nice -n 10 \
  python3 "$p/build.py" --out "$w/build" > "$w/build.log" 2>&1
```

- 复制 ready 的 core 源/头到私有目录，记录包括未提交文件在内的快照 SHA。四个实际依赖者是 `edadb.cpp`、`edadb_idb_init.cpp`、`def_read_edadb.cpp`、`def_write_edadb.cpp`。用冻结的 DuckDB Release 编译命令重编，将同名成员替换到三个归档的**副本**，其余 iEDA 对象只读复用，再独立 LTO 链接。依赖闭包或 CMake 构建规则变动时停止，不能套用旧配方。
- 默认串行编译、单工 LTO；预算 1 个逻辑核、4–8 GiB 内存、2 GiB 工作盘（估计，实测以 `build.time` 为准）。产品串行 CPU 2，DuckDB 一线程；冻结批次 filler 进程峰值约 298 MiB。原 DuckDB 每次 filler 完整写约 25 s，单是 1+3 中的旧 DuckDB 写就需约 100 s。不在 core 全测或链接期间取正式成绩。
- 本轮正式候选取 **mapped column names + 浮点转 double** 修复后的 `$w/final-fp64`。实际构建：`taskset -c 24-35 python3 "$p/build.py" --out "$w/final-fp64" --jobs 4 --lto-jobs 12`。链接到独立的 `link-12`，完成后才发布 `iEDA` 和 `build.json`。先前的 `$w/build`、`$w/final` 都已淘汰，不得用作验收或正式计时。若仅调整链接并发，可用 `--resume-link` 核对全部源码和归档成员后复用同一快照的四个对象；不能跨 core 更新复用。

### 正确性（不采样）

```bash
python3 "$p/run.py" check "$w/build/iEDA" "$w/check"
python3 "$p/run.py" fixtures "$w/build/iEDA" "$w/cases" --fixtures "$w/fixtures"
```

- 产品入口为冻结的 `scripts/edadb/performance/benchmark.tcl`。写新文件，另一进程重开并导出 DEF，和同轮独立原生导出及冻结 SHA 严格一致。生产 writer 使用原来的逐 root 调用，不把它描述成客户端调用了 `insertRange`。
- 独立 SQL 程序以只读方式附加两个 DB，核对 catalog 表/列/类型、约束和显式索引；每张表保存旧/新行数及两方向 `EXCEPT ALL` 的计数，保留重复值、NULL、顺序列和所有字段。分别比对同批冻结 writer 和上轮原始 DuckDB 文件；要求 41 张关系表、677 个普通 Net、2,604 个 Instance，没有混合 Net 表。
- 真实重复 Instance 名字违反 PK。冻结与候选均须从 `edadb_write` 返回非零、报 duplicate key、无成功指标；独立重开，与成功 schema 对齐后逐表检查零行。不是失败后删除文件，也不是断电验证。
- 原回归的 13 个生成函数 + 两个原设计组成 15 个用例。逐例独立用冻结 SQLite 二进制执行**原生** `def_init/def_save`（不开 DB；避免老原生版本在扩展 fixture 导出时崩溃），与候选的 EDADB 写/重开/导出比较。严格用例不降级，只有原验收允许的五例可使用原 root 顺序规范化；每例均保留日志，并继续跑完其他用例。此项是 DuckDB 端到端 DEF 验收，**不是**执行 SQLite 专属的 SQL/反序重排和 debug 日志断言。

### 调用计数与正式计时（独立进程）

本轮已完成。[5 轮正式样本及预热](results/20261130-7e35b3c1/formal/samples.tsv) · [逐轮耗时比](results/20261130-7e35b3c1/formal/manifest.json) · [调用计数](results/append-calls.json) · [完整命令结果与分析](../../docs/performance/sky130-filler-results.md#5-全部关系表改用-edadb-appender)。

与正式计时分开，用同一个探针核实「是否所有关系表都经过 Appender」。它在成功写入后独立打开文件，将所有表的行数与预编译 INSERT 执行次数、非空 Appender 批次的实际行数核对。这里记录的是调用次数，不是毫秒数：

```bash
d=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
g++ -std=c++17 -O1 -shared -fPIC -I"$d" "$p/append_calls.cpp" -o "$w/counts.so" -ldl -L"$d" -Wl,-rpath,"$d" -lduckdb
python3 "$p/count_calls.py" /tmp/edadb-sky130-duckdb-20261117/bin/iEDA "$w/counts.so" "$w/count-old"
python3 "$p/count_calls.py" "$w/build/iEDA" "$w/counts.so" "$w/count-new"
```

```bash
python3 "$p/run.py" timing "$w/build/iEDA" "$w/formal" --rounds 5 --passed-check "$w/check/manifest.json"
```

每路预热一次、正式至少三轮。每轮四路轮换串行；热输入，CPU 2，DuckDB 单线程，Ordered 读；禁用阶段诊断与探针。只计完整 Tcl 命令，不含 LEF、EDADB 写前原生解析、读后校验导出或外部 SQL。留存每轮样本与 DEF SHA，分读/写计算中位数和逐轮“候选 / 对照”耗时比。不能与旧混合版或正确性运行拼成一组。

归档：在本目录下以 `results/<新批次>/` 保存 `build.json`、`build.time`、fixture 指纹、正确性和正式运行各自的 manifest、逐表审计、逐用例状态、原始 `samples.tsv`。不覆盖已有归档；大 DB、DEF、链接对象、全日志保留在对应 `/tmp` 目录。

```bash
batch="$p/results/$(date +%Y%m%d-%H%M%S)"
for phase in build check cases formal; do
    python3 "$p/archive.py" "$w/$phase" "$batch/$phase"
done
```
