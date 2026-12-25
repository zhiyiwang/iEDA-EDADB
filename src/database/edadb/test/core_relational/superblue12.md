# Superblue12：原生 DEF、SQLite 与 DuckDB 读写对比

## TODO: 20261214
1. 分析各部分的性能开销：a. db backend 的真实的执行时间 和 adapter 的时间：这两部分的开销和占比。
2. duckdb 内部执行sql的时间分析？
3. duckdb interface bin转化为text or bin？
4. write 过程具体操作的每一步骤的时间消耗？
5. 读的性能和磁盘的带宽有差异：有些和假设不一致的地方
6. 再找一个 instance + size 相近的数据集进行测试
7. 进一步加速的方式：1. 多线程？2. tbd

## Superblue12 五轮基线（历史批次 20261210）

此页保留原始实验和加载方式。**对照原程序与消融版，请看[同轮复测 §2.7](superblue12-layers.md#sec-2-7)**。这里的程序未绑核，不能把下表和另一批消融计时直接相减。

**原生 DEF 五轮读写均最快，SQLite 次之，DuckDB 第三。** 测试使用真实的 Superblue12 布局设计，输入 DEF 为 **155.14 MB**，含 1,287,037 个实例、1,293,413 条普通网。两种数据库均使用 PK/FK 关系表。

| 实现 | 完整读 | 读／文本 | 完整写 | 写／文本 | 每轮输出文件及大小 |
|---|---:|---:|---:|---:|---:|
| 原生 iEDA DEF | 41.59 s | 1.00× | 5.85 s | 1.00× | `native.def` 149.48 MB |
| SQLite · Ordered | 48.51 s | 1.18× | 43.91 s | 7.62× | `sqlite.db` 450.85 MB |
| DuckDB · Ordered + Appender v2，1 线程 | 59.45 s | 1.45× | 52.51 s | 8.96× | `duckdb.db` 330.31–330.84 MB |

[五轮原始样本](superblue12-five-rounds-20261210.tsv)取完整命令耗时中位数，不含 LEF 加载。耗时比先逐轮除以同轮原生 DEF 的对应耗时，再取中位数，越小越快。数据库写含建表和提交，文本未额外调用 `fsync`。

### 本次数据在哪里（cherry13）

| 要找的内容 | 绝对路径 |
|---|---|
| **汇报用的五轮计时数据**（已入 Git） | `/home/zhiyiwang/cs/arch/eda/iEDA-EDADB/src/database/edadb/test/core_relational/superblue12-five-rounds-20261210.tsv` |
| 原始设计，依次加载 `tech.lef` → `cells.lef` → `floorplan.def` | `/home/zhiyiwang/cs/arch/eda/data/mgc_superblue12/` |
| 服务器上的同一份计时数据 | `/tmp/sb12-paired-20261210.xYKcoKyA/samples.tsv` |
| 历史日志（第 1 至 5 轮） | `/tmp/sb12-paired-20261210.xYKcoKyA/{1..5}/`；生成的数据库和 DEF 已清理，五轮计时表已与仓库副本逐字节核对。 |

**复算主表用带 `-20261210` 的 TSV**，共 5 轮 × 3 种实现 = 15 条记录。`read_us`、`write_us` 单位是微秒，`design_commit_ns` 单位是纳秒，已包含在数据库写入耗时中。不带该后缀的文件是上批数据；`20261210` 是批次标识，不是运行日期。

每轮目录含上表三个输出文件、重读导出的 `reopened.def`、`sqlite.def`、`duckdb.def`，以及 `*.log`、`*.time` 和输入指纹 `inputs.sha256`。`interrupted-round-4/` 是中断残样，不纳入统计。原始设计和 `/tmp` 产物不随 Git 分发；临时目录可能被清理。

### 读写时间差在哪里？

- **读**：同轮比较，DuckDB 完整读取比 SQLite 多 **10.92 s**，其中 Net 和 Instance 的取数与对象恢复合计多 **8.64 s**。
- **写**：DuckDB 完整写入多 **8.83 s**，其中设计事务提交多 **8.47 s**。两库写入 15 类对象的时间只差 **0.065 s**。

差额按每轮 DuckDB 耗时减 SQLite 耗时，再取中位数。[读写分步计时与独立取值实验](superblue12-layers.md)

五轮均校验对象计数；原生导出、空库重读导出及两种数据库重开导出的 20 份 DEF 哈希一致。[结果校验脚本](summarize_superblue12.py) · [历史实验说明](#历史实验说明)

## Superblue12 数据集

**本批来源：** iEDA 标签 `milestone/ieda-superblue12-results-v2`，core `95e5083`。默认阈值 2,048 的五轮基线不带刷新计数探针。下文阈值专项使用带实验改动的 core，标签内的默认 core 不支持通过环境变量切换阈值。

[ISPD 2015 官方数据集](https://ispd.cc/contests/15/web/benchmark.html)中的真实布局设计 `mgc_superblue12`，未经复制放大。工艺库 `tech.lef`（75.12 kB）、单元库 `cells.lef`（3.79 MB）、布局 `floorplan.def`（155.14 MB），合计 **159.00 MB**。设计另有 5,908 个顶层引脚、2 条特殊网和 297 个实际过孔定义。输入包含未放置实例，原生读取产生的诊断开销计入耗时。

## Superblue12 本批实验配置

- **同机同盘：** cherry13，双路 Xeon E5-2650 v3（共 20 个物理核、40 个逻辑 CPU），125 GiB 内存。三路输出均在 `/tmp` 的同一 ext4 分区（`/dev/sdb3`）。脚本未绑核，未清操作系统页缓存。
- **版本与路径：** Release，基于 iEDA `d398f2cb9` / EDADB `95e5083` 加 DEF writer 修复。原生 DEF 与 SQLite 使用同一可执行文件，DuckDB 使用单独构建；每轮 `inputs.sha256` 记录两个二进制和三个输入的指纹。

| 路径 | 读取 | 写入 |
|---|---|---|
| 原生 iEDA | `def_init` 解析输入 DEF | `def_save` 输出 DEF；未追加显式 fsync |
| SQLite | `edadb_read`，关系表 PK/FK，Ordered | `edadb_write`，新建关系库，启用外键；脚本不覆盖日志或同步配置 |
| DuckDB | `edadb_read`，关系表 PK/FK，Ordered，1 线程 | `edadb_write`，新建关系库，Appender v2，1 线程；无嵌套表 |

- **计时边界：** 各进程先加载两份 LEF，不计时。数据库写不计准备 iDB 的 DEF 导入，**计入建表、数据写入和提交**；数据库读在新进程重开，计入 iEDA 后处理，不计验证用的 DEF 导出。[Tcl 计时器](physical_roundtrip.tcl#L1)记录从调用开始到命令返回的墙钟时间，不含进程退出时关库。文本与数据库比较的是各自完整命令，不是等持久性的磁盘吞吐量。
- **运行顺序：** 五轮串行，每轮新库，无单独预热；文本每轮先跑，两个数据库交换先后。开启 `EDADB_STAGE_TIMING=1`。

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

完整脚本成功退出时，`$out` 中的 `sqlite.db`、`duckdb.db` 均已在新进程重开，其导出 DEF 已用 `cmp` 与 `native.def` 比对。上面的命令跑一轮；复现本次 Superblue12 结果请用[五轮运行步骤](../../docs/performance/new-lef-def-dataset.md)。

## Superblue12：DuckDB 刷新阈值专项（三轮，有探针）

同一 Superblue12、同一新编译 DuckDB 二进制、单线程、每次新库；三轮串行，每轮轮换三档的执行顺序。启动写进程前设置 `export EDADB_DUCKDB_FLUSH_ROWS=8192` 即可换档，无须改 Tcl。该值是一个批次中**所有表累计完成的行数**；达到时 EDADB 主动刷新，组末不足一批也刷新。它不设置 DuckDB 内部向量大小，也不提交事务。

| 阈值（行） | 完整写中位数 | 其中 COMMIT | 每次完整写入的非空刷新次数 | 写进程峰值 RSS 中位数 |
|---:|---:|---:|---:|---:|
| 2048（默认） | 53.62 s | 14.04 s | 6,723 | 4.27 GiB |
| 8192 | 49.18 s | 13.93 s | 1,695 | 4.27 GiB |
| 32768 | 47.28 s | 13.55 s | 441 | 4.27 GiB |

每次均写入 7,485,361 行。三档使用相同的非空 Appender 刷新计数探针；仅在本表内比较，不和五轮无探针数据混算。32768 对比 2048 的完整写中位数降低 **11.8%**，但第三轮 8192 更快，不能据此确定全局最优值。三档均通过 core 的重复键失败、事务回滚和重试测试。[九次原始样本](superblue12-flush-rows.tsv)；服务器日志和数据库：`/tmp/sb12-flush.v9zhmkEA/<轮次>-<阈值>/`。
每档另取第一轮数据库，在新进程中重开并导出 DEF，三份输出均与原生 iEDA 导出的 DEF 逐字节一致。

## Superblue12 五轮基线的 DuckDB 文件大小

**为什么 DuckDB 主文件不完全等大？** 五轮关库后只读查询 `pragma_database_size()`：第 1、4 轮使用 1,260 块，其余三轮 1,262 块，每块 256 KiB，空闲块均为 0、WAL 均为 0 字节。文件大小正好差 **512 KiB**。逐表查询 `pragma_storage_info`，列段占用的不同数据块数也分别为 240 和 242；例如第 1、2 轮普通 Net 名字列的 FSST 压缩段分别有 30 和 32 个。可见差异在物理分段与块占用，不是少写了设计对象；尚未定位分段选择发生变化的具体触发原因。

## 历史实验说明

### Superblue12 早期测试：验证流程与波动

以下是同一设计的旧批次，**不计入本次五轮**。每格为完整读 / 写，单位秒。

| 历史批次 | 原生 DEF | SQLite Ordered | DuckDB Ordered + Appender v2 |
|---|---:|---:|---:|
| [首次验证，单轮](https://github.com/zhiyiwang/iEDA-EDADB/blob/c999461e77e64f552313feffc595f037e4563f41/src/database/edadb/test/core_relational/superblue12.md) | 41.88 / 5.15 | 52.27 / 42.52 | 58.05 / 54.35 |
| [上批五轮，中位数](superblue12-five-rounds.tsv) | 32.58 / 3.81 | 38.79 / 32.98 | 42.49 / 42.59 |

首测验证导入、写回、重开与 DEF 一致性。上批五轮与本批的输入、二进制指纹相同，排名一致；未控制跨批主机负载，不能把时间变化归因于代码。本批前三轮与后两轮分时段执行，中断的第 4 轮已整轮重跑，不计残样。

### Sky130 GCD filler：验证历次优化

[Sky130 输入 DEF](../../../../../scripts/design/sky130_gcd/result/iPL_filler_result.def) 只有 726.16 kB，含 2,604 个实例、677 条普通网。下列加速比均为**各自同批旧实现耗时中位数 ÷ 新实现耗时中位数**，不是相对文本的加速比，也不是 Superblue12 的结果。

- [Ordered Scan](../../../../../scripts/edadb/performance/duckdb-filler/results/full-comparison/samples.tsv)：DuckDB 从逐父查询改为有序扫描，读从 20,741.590 降到 269.106 ms（**77.08×**）；SQLite 读快 **1.10×**。
- [Appender v1](results/20261130-7e35b3c1/formal/samples.tsv)：DuckDB 从逐行 INSERT 改为按表追加，写从 25,050.681 降到 7,313.538 ms（**3.43×**）。
- [Appender v2](results/family-batch/filler.tsv)：多个根对象共用批次，同样写入 34,358 行，非空刷新从 [6,962 次](results/append-calls.json)降到 [111 次](results/family-batch/counts.json)。写从 7,197.441 降到 891.646 ms（**8.07×**），读没有相应改善。

[Sky130 历史总表：未优化、Lookup、Ordered、40 / 1 线程、补索引及 Appender](../../docs/performance/duckdb-relational-appender.md) · [四路复测样本](../../../../../scripts/edadb/performance/duckdb-filler/results/appender-v2-fourway/samples.tsv)

**Sky130 刷新阈值专项（独立三轮）：** 2,048、8,192、32,768 行的写入中位数分别为 926.10、805.03、871.25 ms，非空刷新分别为 111、43、25 次。8,192 行最快，九次重开导出哈希均与原生参考一致。[专项原始样本](sky130-flush-rows.tsv)。
