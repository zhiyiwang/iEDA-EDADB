# Superblue12：原生 DEF、SQLite 与 DuckDB Appender v2

**结果里程碑：** iEDA 标签 `milestone/ieda-superblue12-results-v2` 固定本报告、运行脚本及逐轮样本，core 仍固定为 `95e5083`。默认 2048 的五轮基线与可调阈值专项分开归档：后者使用带实验改动的 core 二进制，标签内的默认 core 不支持通过环境变量切换阈值。

## 数据集

[ISPD 2015 官方数据集](https://ispd.cc/contests/15/web/benchmark.html)中的真实布局设计 `mgc_superblue12`，未经复制放大。输入路径为 `~/cs/arch/eda/data/mgc_superblue12/`：工艺库 `tech.lef`（75.12 kB）、单元库 `cells.lef`（3.79 MB）、布局 `floorplan.def`（155.14 MB），合计 **159.00 MB**。设计含 **128.70 万个实例、129.34 万条普通网**，另有 5,908 个顶层引脚、2 条特殊网和 297 个实际过孔定义。输入包含未放置实例，原生读取产生的诊断开销计入耗时。

## 实验配置

- **同机同盘：** cherry13，双路 Xeon E5-2650 v3（共 20 个物理核、40 个逻辑 CPU），125 GiB 内存。三路输出均在 `/tmp` 的同一 ext4 分区（`/dev/sdb3`）。脚本未绑核，未清操作系统页缓存。
- **版本与路径：** Release，基于 iEDA `d398f2cb9` / EDADB `95e5083` 加 DEF writer 修复。原生 DEF 与 SQLite 使用同一可执行文件，DuckDB 使用单独构建；每轮 `inputs.sha256` 记录两个二进制和三个输入的指纹。

| 路径 | 读取 | 写入 |
|---|---|---|
| 原生 iEDA | `def_init` 解析输入 DEF | `def_save` 输出 DEF；未追加显式 fsync |
| SQLite | `edadb_read`，关系表 PK/FK，Ordered | `edadb_write`，新建关系库，启用外键；脚本不覆盖日志或同步配置 |
| DuckDB | `edadb_read`，关系表 PK/FK，Ordered，1 线程 | `edadb_write`，新建关系库，Appender v2，1 线程；无嵌套表 |

- **计时边界：** 各进程先加载两份 LEF，不计时。数据库写不计准备 iDB 的 DEF 导入，**计入建表、数据写入和提交**；数据库读在新进程重开，不计验证用的 DEF 导出。报告取 Tcl 命令墙钟耗时，不取整个进程时间。文本与数据库比较的是各自完整保存操作，不是等持久性的磁盘吞吐量。
- **轮次与统计：** 五轮串行，每轮新库，无单独预热；文本每轮先跑，两个数据库交换先后。开启 `EDADB_STAGE_TIMING=1`。下表为五轮中位数；耗时比先除以同轮文本耗时，再取中位数，越小越快。

## 如何让 iEDA 加载 Superblue12

**在 cherry13 上运行一轮。** 无须修改 iEDA 配置文件：`SOURCE` 指定数据目录，两个 Release 可执行文件分别选择 SQLite 和 DuckDB 后端。若临时二进制已清理，替换下面两个路径。

```bash
cd ~/cs/arch/eda/iEDA-EDADB
export SOURCE="$HOME/cs/arch/eda/data/mgc_superblue12"
export SQLITE_BIN=/tmp/sb12-perf-20261210/sqlite/iEDA
export DUCKDB_BIN=/tmp/sb12-perf-20261210/duckdb/iEDA
unset NESTED_BIN
out=$(mktemp -d /tmp/sb12.XXXXXXXX)/results
bash src/database/edadb/test/core_relational/physical_roundtrip.sh "$out"
grep '^ELAPSED_US' "$out"/{native,sqlite-read,sqlite-write,duckdb-read,duckdb-write}.log
```

**每个 iEDA 进程内的加载顺序。** [Shell 的 run 函数](physical_roundtrip.sh#L23)只传路径和模式，用 `"$binary" -v -script "$driver"` 启动 iEDA；读取 LEF 的是 iEDA 执行的 [Tcl 第 8–10 行](physical_roundtrip.tcl#L8)。它不扫描目录，而是从环境变量 `SOURCE` 拼出两个确定的文件名。去掉计时包装后，实际先后顺序等价于：

```tcl
set source_dir $::env(SOURCE)
tech_lef_init -path [file join $source_dir tech.lef]
lef_init      -path [file join $source_dir cells.lef]
```

第一步读工艺层和规则；第二步在已有工艺层上加载单元 master、引脚和几何。**两步都返回后**才进入下面的模式分支，读 DEF 或从 DB 恢复设计。无需加载 `design.v`。两个 LEF 各自单独计时，不计入表中的设计读写时间。

| Tcl 模式 | 加载 LEF 后执行的命令（按顺序） |
|---|---|
| `native` | `def_init -path $::env(INPUT)` → `def_save -path $::env(OUTPUT)` |
| `write` | `def_init -path $::env(INPUT)` → `edadb_write -edadb_db_path $::env(DB)` |
| `read` | `edadb_read -edadb_db_path $::env(DB) -path $::env(INPUT)` → `def_save -path $::env(OUTPUT)` |

**一轮实验的进程顺序**（默认 SQLite 先跑）：① 原生读 `floorplan.def`、写 `native.def`；② 新进程读 `native.def`、写 `reopened.def` 并比对；③ SQLite 写库；④ SQLite 读库并导出；⑤ DuckDB 写库；⑥ DuckDB 读库并导出。每个编号都是一次新的 iEDA 调用，**各自重新加载 tech.lef → cells.lef**，不共享上一个进程的内存。设置 `RELATIONAL_ORDER=duckdb-first` 只交换两组数据库的先后，不改变 LEF 顺序或每组先写后读的顺序。

例如，只验证 iEDA 能否加载并写回 SB，不必跑两个数据库。沿用上面的 `SOURCE`、`SQLITE_BIN` 和仓库目录，直接调用：

```bash
MODE=native INPUT="$SOURCE/floorplan.def" OUTPUT="$(mktemp -d)/native.def" \
  "$SQLITE_BIN" -v -script src/database/edadb/test/core_relational/physical_roundtrip.tcl
```

完整脚本成功退出时，`$out` 中的 `sqlite.db`、`duckdb.db` 均已在新进程重开，其导出 DEF 已用 `cmp` 与 `native.def` 比对。上面的命令跑一轮；复现下表的五轮统计请用[五轮运行步骤](../../docs/performance/new-lef-def-dataset.md)。

## 结果

各数据集独立比较。**读／文本**和**写／文本**分别是系统耗时除以同一数据集、同一轮原生 iEDA DEF 的对应耗时，再取五轮中位数；1.00× 为文本基线，越小越快。时间列是各系统完整命令的中位数。

### Superblue12：相对本设计的原生 DEF

输入 DEF **155.14 MB**，1,287,037 个实例、1,293,413 条普通网。五轮，无单独预热、无刷新计数探针。

| 实现 | 读 | 读／文本 | 写 | 写／文本 | 写出文件大小¹ |
|---|---:|---:|---:|---:|---:|
| 原生 iEDA DEF | 41.59 s | 1.00× | 5.85 s | 1.00× | 149.48 MB |
| SQLite PK/FK，Ordered | 48.51 s | 1.18× | 43.91 s | 7.62× | 450.85 MB |
| DuckDB PK/FK，Ordered + Appender v2 | 59.45 s | 1.45× | 52.51 s | 8.96× | 330.31–330.84 MB |

¹ 五轮关库后的主文件，十进制 MB，不含日志。

#### Superblue12：DuckDB 刷新阈值专项（三轮，有探针）

同一 Superblue12、同一新编译 DuckDB 二进制、单线程、每次新库；三轮串行，每轮轮换三档的执行顺序。启动写进程前设置 `export EDADB_DUCKDB_FLUSH_ROWS=8192` 即可换档，无须改 Tcl。该值是一个批次中**所有表累计完成的行数**；达到时 EDADB 主动刷新，组末不足一批也刷新。它不设置 DuckDB 内部向量大小，也不提交事务。

| 阈值（行） | 完整写中位数 | 其中 COMMIT | 每次完整写入的非空刷新次数 | 写进程峰值 RSS 中位数 |
|---:|---:|---:|---:|---:|
| 2048（默认） | 53.62 s | 14.04 s | 6,723 | 4.27 GiB |
| 8192 | 49.18 s | 13.93 s | 1,695 | 4.27 GiB |
| 32768 | 47.28 s | 13.55 s | 441 | 4.27 GiB |

每次均写入 7,485,361 行。三档使用相同的非空 Appender 刷新计数探针；仅在本表内比较，不和上方五轮无探针数据混算。32768 对比 2048 的完整写中位数降低 **11.8%**，但第三轮 8192 更快，不能据此确定全局最优值。三档均通过 core 的重复键失败、事务回滚和重试测试。[九次原始样本](superblue12-flush-rows.tsv)；服务器日志和数据库：`/tmp/sb12-flush.v9zhmkEA/<轮次>-<阈值>/`。
每档另取第一轮数据库，在新进程中重开并导出 DEF，三份输出均与原生 iEDA 导出的 DEF 逐字节一致。

#### Superblue12 五轮基线的产物路径

下列是 cherry13 上可直接打开的第 1 轮文件；将输出路径中的 `/1/` 换为 `/2/`～`/5/` 即对应其余轮次。`20261210` 是批次路径标签，不是运行日期。

| 文件 | 实际路径 |
|---|---|
| 输入 DEF 文本 | `/home/zhiyiwang/cs/arch/eda/data/mgc_superblue12/floorplan.def` |
| 原生输出 DEF 文本 | `/tmp/sb12-paired-20261210.xYKcoKyA/1/native.def` |
| SQLite 主文件 | `/tmp/sb12-paired-20261210.xYKcoKyA/1/sqlite.db` |
| DuckDB 主文件 | `/tmp/sb12-paired-20261210.xYKcoKyA/1/duckdb.db` |

两种数据库重开后导出的文本在同一轮目录内，分别为 `sqlite.def`、`duckdb.def`。

**为什么 DuckDB 主文件不完全等大？** 五轮关库后只读查询 `pragma_database_size()`：第 1、4 轮使用 1,260 块，其余三轮 1,262 块，每块 256 KiB，空闲块均为 0、WAL 均为 0 字节。文件大小正好差 **512 KiB**。逐表查询 `pragma_storage_info`，列段占用的不同数据块数也分别为 240 和 242；例如第 1、2 轮普通 Net 名字列的 FSST 压缩段分别有 30 和 32 个。可见差异在物理分段与块占用，不是少写了设计对象；尚未定位分段选择发生变化的具体触发原因。

#### Superblue12 上为什么 SQLite 更快？

- **读：差距集中在普通网和实例恢复。** 五轮中位数，SQLite / DuckDB 恢复普通 Net 为 **20.72 / 26.99 s**，恢复 Instance 为 **10.25 / 12.42 s**。这些阶段包括数据库取数和 iDB 对象重建，不是单独的解码时间。
- **写：主要差在提交。** DuckDB 每轮完整写比 SQLite 多 **7.58–9.20 s**，设计事务 COMMIT 多 **8.17–9.58 s**。部分轮次提交差额大于整次写入差额，因为其他阶段抵消了一部分；不能把提交时间全部归给编码或刷盘。
- **可信范围：** 五轮的读、写排名均为原生 DEF、SQLite、DuckDB。各轮均校验对象计数；原生导出、空库重读导出及两种数据库重开导出的 20 份 DEF 哈希一致。结论针对这份布局设计及当前配置。

**与[上批五轮](superblue12-five-rounds.tsv)对照：** 输入与二进制指纹相同，三条路径本批都更慢，读／写中位数分别增加：原生 DEF **28%／54%**、SQLite **25%／33%**、DuckDB **40%／23%**。排名未变。本批前三轮与后两轮分时段执行，中断的第 4 轮已整轮重跑，不计残样；未控制跨批主机负载，不能把变化归因于代码。

[加载与复现命令](../../docs/performance/new-lef-def-dataset.md) · [本批五轮原始样本](superblue12-five-rounds-20261210.tsv) · [结果校验脚本](summarize_superblue12.py)

### Sky130 GCD filler：相对本设计的原生 DEF

输入 DEF **726.16 kB**，2,604 个实例、677 条普通网。[四路原始样本](../../../../../scripts/edadb/performance/duckdb-filler/results/appender-v2-fourway/samples.tsv)在 cherry13 固定 CPU，预热一轮后取五轮；不计 LEF 加载，不使用刷新计数探针。

| 实现 | 读 | 读／文本 | 写 | 写／文本 |
|---|---:|---:|---:|---:|
| 原生 iEDA DEF | 74.86 ms | 1.00× | 8.52 ms | 1.00× |
| SQLite PK/FK，Lookup | 145.05 ms | 1.92× | 392.29 ms | 45.14× |
| SQLite PK/FK，Ordered | 129.41 ms | 1.71× | 398.55 ms | 46.11× |
| DuckDB PK/FK，Ordered + Appender v2 | 255.62 ms | 3.37× | 928.52 ms | 108.05× |

SQLite 的 Lookup 与 Ordered 只改变读取路径，两行写入是相同写法的独立测量。

#### Sky130：DuckDB 刷新阈值专项（三轮，有探针）

| 阈值（行） | 完整写中位数 | 相对默认 2048 的加速比 | 每次完整写入的非空刷新次数 |
|---:|---:|---:|---:|
| 2048（默认） | 926.10 ms | 1.00× | 111 |
| 8192 | **805.03 ms** | **1.15×** | 43 |
| 32768 | 871.25 ms | 1.06× | 25 |

本专项只测 DuckDB，分母不是 DEF：加速比为默认阈值耗时除以候选阈值耗时。8192 的写入中位数最低。九次重开导出哈希均与原生参考一致。[专项原始样本](sky130-flush-rows.tsv)。
