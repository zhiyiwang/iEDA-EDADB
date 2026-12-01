# Sky130 全嵌套快照：执行单

只测 `/tmp/all-nested-snapshot-v1/iEDA`。二进制出现、旧 gate PASS、只读计划成功，都不等于放行。
收到负责人对**具体 SHA、candidate 正确性 gate、独占主机时段**的明确通知前，不运行 `timing` 或 `sync`，也不先跑 warmup。

## 准备和执行

从仓库根目录进入下列目录。前两条 Python 命令不启动产品，不需候选二进制：

```bash
cd src/database/edadb/test/all_nested
python3 -B bench.py plan --no-relational
python3 -B bench_test.py
```

可选探针自检：`BENCH_TEST_PROBES=1 python3 -B bench_test.py` 仅用 DuckDB v1.5.6 的
`duck-sql`、内存库和一次性小表编译、验证探针；不导入 DEF、不运行 iEDA、不产生性能证据。

**仅在放行后**，把以下变量设为负责人提供的值，不要从未经验证的可执行文件反推 SHA：

```bash
GATE=/absolute/path/to/candidate/manifest.json
SHA=approved_product_sha256
python3 -B bench.py timing --no-relational --gate "$GATE" --verified-sha256 "$SHA" --batch v1-a --released
# 主批结束，主机仍独占且诊断也已放行后，再另起一批：
python3 -B bench.py sync   --no-relational --gate "$GATE" --verified-sha256 "$SHA" --batch v1-sync-a --released
```

要求本机历史基准所用 CPU 2、另有每个布局条件一个物理准备核和一个协调核、Release 构建清单、既有共享锁、DuckDB v1.5.6 头/库、
参考清单记录的 SQL CLI、LEF/Tcl/DEF 均可用。脚本校验输入 SHA、候选 gate 的 binary/build 指纹、
两设计的默认布局与 Ordered/native SHA；三把共享锁中有一把忙就退出，不排队偷偷开跑。
批名必须新建。失败保留现场；修复后换新批名，不追加、不补齐旧批。

## 矩阵和时长

| 写布局 | `EDADB_DUCKDB_NESTED_ROOT` | 独立物理验收 |
|---|---|---|
| all | **unset**，不是显式根列表 | 15 根表；11 个含集合根有 STRUCT/LIST，4 个纯标量根保持扁平 |
| mixed | `iNetSD,iPinSD` | 31 张表；仅 Net、Pin 有嵌套载荷 |
| rel | **存在，值为空字符串** | 41 张表；无嵌套载荷 |

主批的 all/mixed 均完整交叉 `IEDA_EDADB_SNAPSHOT_TXN=single/split` × checkpoint **1/16 MiB**。
每种写入均为新进程、独占私有新目录、原先不存在的 DB/WAL，不测内存库、借用连接或覆盖既有数据库。
读始终不带写 selector、事务模式、checkpoint 设置或 `LD_PRELOAD`，用 Ordered 重开自己的已关闭文件。
测的是同一个 Sky130 GCD 的 `iPL_filler_result.def` 和 `iRT_result.def` 两份真实快照，不是两个独立设计规模。

| 批次 | 设计 × 条件 × 块 | 新 DB / iEDA 进程 | 预计独占时间 |
|---|---|---:|---:|
| **优先：all/mixed 主计时**，`--no-relational` | 2 × 8 × (1 预热 + 6 正式) | 112 / 338 | 约 10–16 分钟 |
| 独立 sync，`--no-relational` | 2 × 8 × 1 次 | 16 / 34 | 约 2–3 分钟 |
| 可选：同批增一个纯关系锚点 `split/16`，用 `--relational-anchor` 替换 `--no-relational` | 2 × 9，块数不变 | 126 / 380；18 / 38 | 另需一个准备核；主批预计多 1–3 分钟 |
| 完整纯关系矩阵，省略这两个开关 | 2 × 12，块数不变 | 168 / 506；24 / 50 | 主批约 13–20 分钟；独立诊断约 2–4 分钟（12 路准备吞吐未测） |
| **此次条件放行**：三布局，主批加 `--blocks 4`，诊断另开 | 2 × 12 × (1 + 4)；2 × 12 × 1 | 120 / 362；24 / 50 | 约 10–16 分钟；2–4 分钟 |

**串行参照**：[旧三路批](../nested_inline/results/formal/nested-inline-v2-formal-3way/manifest.json)为
36 个正式格 + 6 个预热，约 22.4 分钟，约 32 秒/份（写、读、独立导出三次启动）。
逐进程启动至命令释放的中位数：写 10.22 秒，读 10.20 秒；含退出 10.80/10.38 秒
（[原始时钟](../nested_inline/results/formal/nested-inline-v2-formal-3way/samples.tsv)）。
按此线性外推，96 个正式格加 16 个预热约 60 分钟，不是并行准备版的估时。

**新日程估算，未跑新产品**：同机上次[八进程写准备](../nested_inline/results/write-cost/threshold-audit.json)的
`/tmp/pin-layout-checkpoint-independent1/*-<block>-*/write.log` 最早创建至最后落盘，五波依次约
15.5、15.3、15.6、15.3、16.0 秒（含八次串行写）。预估读波 12–17 秒、并行验证波 12–18 秒，
每设计块约 40–52 秒，14 个设计块，加编译探针、两次 native 和输入哈希，主批按 10–16 分钟预约。
写波参照非本产品；读/校验波为推算，受 NUMA、缓存和主机负载影响。若只放行 4 个正式块，可显式
`--blocks 4`（另 1 个预热，80 DB / 242 个进程，主批 8–12 分钟），与 6 块批次不合并。
推荐 6 块优先方案含诊断预留约 25 分钟、至少 3 GiB 磁盘。
锚点只能比较本批 `split/16` 的两种布局，不是旧二进制性能；选项须在开批前确定。

## 证据和边界

- 每批先用同一新程序独立做两次原生 DEF→iDB→DEF，和固定 native oracle SHA 核对。每份新库均校验物理布局和干净关闭，再独立读出 DEF，与**同批 native 导出**字节 SHA 对照；不把 routed 的原始输入 SHA 当作导出 SHA。
- 一设计一块：预读 LEF、源 DEF；8 个写进程分别在独立物理核初始化，抵达 Tcl 命令前的管道屏障。父进程逐个确认就绪，用 SIGSTOP 停住整个进程，枚举并验证所有线程的亲和性均为 CPU 2。**全组就绪且锁核后**才依次 SIGCONT/GO；前一进程退出才放行下一个。然后预读各自的 DB，对新的 8 个读进程重复相同流程。新线程继承父线程亲和性，会话线程数检查为 1。
- 全部写、读计时窗口结束后，另起同数量 selector-free 验证进程，在准备核并行导出并核对布局；全部成功、退出后才进入下一块。准备核优先与 CPU 2 同 socket，并避开 CPU 2 的 SMT 兄弟；协调核单独保留。每块轮换四个条件和同条件布局，交替两个设计先后。预热、失败批和独立 sync 批不入主统计。
- 共同的写探针沿用 `../nested_inline/checkpoint_trial.cpp` 的连接注入：在写连接设置线程数时设置 checkpoint 并读回实际值；记录成功的显式 BEGIN/COMMIT，single 必须恰好一对、split 两对。**计时包含此轻量写探针**，不是完全未插桩的绝对产品速度。1/16 MiB 是阈值，不代表实际 checkpoint 次数。
- 主时钟为 GO 至正常进程退出，含最终关闭；另留同步 Tcl 命令时间。两者都不含 LEF 准备、写前 DEF 导入、原生导出或 SQL 校验，不能相加；RSS 为全进程峰值。保存每行 setup CPU、锁定线程数和单调时钟的 ready / 全波 barrier / release / exit；launch-to-exit **含屏障排队**，不是主时钟。每块对照在同设计、同操作、同一批内计算，不用历史数据补分母。
- `results/bench-timing-<批名>/` 保存 `samples.tsv`、`summary.json`（逐块比值和有符号差、中位数）、`report.md`、gate/build 副本及带指纹的 `manifest.json`。结果仅在状态 PASS 时可引用。DB、导出、逐进程日志、注入库和生成的 Tcl 保留在 `bench-work/bench-timing-<批名>/`，不进入版本管理。
- `results/bench-sync-<批名>/sync.tsv` 单列写进程从启动到关闭的 DB/WAL 各自成功 `fsync`、`fdatasync` 和合计；多线程依据 fd 指向的绝对路径归属。用独立 `commit_probe.cpp` 拦截 libc 调用，**不是块设备写数、直接 syscall 全覆盖或耗时样本**。同样并行准备、屏障后逐一执行写，之后并行做 selector-free 恢复及 native 校验，不并入主计时。
