# cherry13 串行复测：DEF、SQLite 和三版 DuckDB

**已完成并归档（P0–P3）**：[两套设计各 5 轮](results/cherry13-serial/cherry13-v3-01/summary.md)，原运行包为 `~/edadb-bench/cherry13-v3-01`。后续 [test10 读优化](ispd19-test10-layers.md#读取)独立计时，不在本批内。

## 1. 启动、查看、断线后续跑

按第 4 节准备**新目录**后，在 cherry13 的普通 SSH 终端运行。首次五轮建议至少 220 GiB。不要并行启动第二组计时。

```bash
RUN="$HOME/edadb-bench/cherry13-v3-02"
cat "$RUN/status"
df -h "$RUN"
tmux -L edadb-serial -f /dev/null new-session -d -s compare -c "$RUN" \
  'exec /usr/bin/python3 -B -u code/run_cherry13_serial.py run >>run.log 2>&1'
```

看到 `CHECKING` 或 `RUNNING` 后可以断开 SSH。重新登录后：

```bash
RUN="$HOME/edadb-bench/cherry13-v3-01"
cat "$RUN/status"
tail -n 15 "$RUN/run.log"
find "$RUN" -name verified.tsv | wc -l
```

- `run.log` 每分钟记录当前步骤，`tail -f "$RUN/run.log"` 可持续查看；Ctrl+C 仅结束跟踪。每个 `verified.tsv` 表示一整轮合格，共 10 轮。
- 普通断线不需要重启。若机器重启或测试被终止，用 `tmux -L edadb-serial has-session -t compare` 检查会话。会话不存在且未完成时，排查日志、内存和磁盘后，**原样重跑启动命令**。已验证的轮次跳过，未完成轮次另建 `attempt-*` 从头测，失败文件保留。文件锁阻止同目录重复执行。
- `FAILED` 时停止，不能用部分样本替代完整结果。每轮开始要求可用内存 ≥32 GiB、剩余空间 SB12 ≥38 GiB、test10 ≥63 GiB；每个进程开始前另检查剩余空间 >32 GiB。

## 2. 结果在哪里

| 文件 | 含义 |
|---|---|
| `$RUN/summary.md` | 全部通过后按设计分别列五组完整读、写中位数、相对 DEF 耗时、输出大小；另列同库读取加速比和胜出轮数 |
| `$RUN/samples.tsv` | 单轮明细，`total_ns` 为完整命令；`roots_ns` 为 15 类对象合计，另有初始化、建表、事务提交、Net/Instance 等。子项不要再加到包含它的父项上 |
| `$RUN/manifest.json` | 主机、配置、准备时的 Git 提交和文件 SHA-256；工作区有未提交的读优化，版本以二进制摘要为准 |
| `$RUN/{sb12,test10}/轮号/attempt-*/` | 实际 DEF、数据库、进程日志和 GNU time 的 `.time`；峰值 RSS 是整个进程的最大值，原生读写共用一个进程 |

`PUBLISHED` 表示前三个文件已复制到 `results/cherry13-serial/<运行目录名>/`。脚本不提交或推送 Git。如果运行期间分支或 HEAD 变化，`COMPLETE_PENDING_PUBLISH` 表示测试已完成但尚未归档。先看 `$RUN/summary.md`；回到准备时的分支和原 HEAD 后执行：

```bash
/usr/bin/python3 -B "$RUN/code/run_cherry13_serial.py" publish
```

## 3. 测哪些版本

先完整跑 [Superblue12](superblue12-layers.md)（布局 DEF 155.14 MB），再跑 [ISPD19 test10](ispd19-test10-layers.md)（布线 DEF 1.81 GB）。CPU 2，DuckDB 1 线程，Release，开启阶段计时、关闭 core profiling，不清 OS 缓存，不设预热轮。

| 标记 | 完整读 | 完整写 |
|---|---|---|
| `native` | 原生 iEDA `def_init` | `def_save`，不额外加 fsync |
| `sqlite` | SQLite PK/FK，Ordered Scan | SQLite 关系表 |
| `baseline` | DuckDB Ordered，逐格 `GetValue` | DuckDB PK/FK，Appender v2 |
| `p0` | DuckDB Ordered，扁平列按类型直接取值 | 同上，独立新库 |
| `p3` | P0 + 直接比较父键、复用祖先键、连续下标免哈希查重 | 同上，独立新库 |

每轮 12 个串行进程：原生读写、原生重新导入验证、四个版本分别写库和读回、P0 与 P3 额外读同一轮的 `baseline.db`。轮换写库和同库读取顺序。两组表分开看：

- **完整读写**：各读自己写的文件，耗时比 = 同轮该实现 / 原生 DEF，取 5 个比值的中位数。P0–P3 未改写入逻辑，三版写时间用于检查波动，不能解释为读优化带来的写加速。
- **只比较 DuckDB 读优化**：三版读相同的 `baseline.db`，加速比 = 同轮旧读 / 新读，取中位数。不得把额外两次同库读再计入主表。
- [Tcl 计时](physical_roundtrip.tcl)：每个进程先加载 LEF（SB12 先 `tech.lef` 再 `cells.lef`；test10 仅合并的 `tech.lef`）。`edadb_write` 不计准备 iDB 的 DEF 导入，计新库初始化、建表、写数据和提交；`edadb_read` 计恢复和 iDB 后处理，不计校验导出。写入持久性与原生 DEF 不等价。
- [脚本](run_cherry13_serial.py)核对进程成功、完整计时、DuckDB 线程数、原生 DEF 摘要与重读、各版导出与原生逐字节一致、读取前后数据库摘要一致。它不是 iDB 指针关系或失败回滚回归。

## 4. 时间预算与重新准备

按 [cherry13 历史进程时间](results/relational-p0/processes.tsv)估算，而非相加报告中的读写命令时间。原 9 个进程已经包含 LEF、准备 iDB、导出与原生重开。新增 P3 写入按两版旧 DuckDB 写进程均值估计，两个 P3 读进程按既有完整读进程实测估计。

| 每轮 | 原 9 进程 | 新增 P3 写 + 两次读 | 预计进程合计 |
|---|---:|---:|---:|
| SB12 | 585 s | 94 + 2 × 46 s | 约 13 分钟 |
| test10 | 4,838 s | 1,074 + 2 × 233 s | 约 106 分钟 |

5 轮进程合计约 **9 小时 56 分钟**，另留文件摘要、逐字节校验、日志解析与机器负载余量。不是完成承诺；已有[读优化结果](relational-read.md)不是本次新跑分。

**仅另开新批次时**，从 iEDA 根目录用新目录名准备；已有运行包不要重复准备。`--rounds 1` 可先测两套设计各一轮（约 2–2.5 小时），不能当五轮结果。

```bash
cd ~/cs/arch/eda/iEDA-EDADB
BENCH=src/database/edadb/test/core_relational
RUN="$HOME/edadb-bench/cherry13-v3-02"
python3 -B "$BENCH/run_cherry13_serial.py" prepare "$RUN" --rounds 5 \
  --bundle "$HOME/edadb-bench/cherry13-v3-01" \
  --final "$HOME/edadb-bench/cherry13-v3-01/p3/iEDA"
```

以上用第一批的独立副本作输入，不依赖旧 `/tmp`。准备时还需要原分支中的[基线摘要](results/relational-p0/inputs.sha256)、[P3 摘要](results/relational-read/versions.tsv)和驱动脚本。启动时使用新 `RUN`，**不要再赋值为第一批目录**。
