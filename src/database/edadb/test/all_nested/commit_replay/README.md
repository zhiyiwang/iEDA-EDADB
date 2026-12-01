# DuckDB COMMIT：真实保存与普通文件配对重放

[结果看总报告 §19](../../../docs/performance/sky130-filler-results.md#19-duckdb-的-commit-慢在哪里)。这是诊断，不是新的读写基线。iEDA / core 源码起点为 `29fc39f93` / `3d0f7dc`，实际运行 §17 的工作区扩批版 Release；精确二进制、DuckDB 库和输入摘要见 [manifest.json](evidence/manifest.json)。Linux，DuckDB 1.5.6，独占新文件，`/dev/sdb3` ext4，同一设计建表与写入只提交一次，不放宽持久性。

**测试怎么做。** 三种设计各预热 1 轮，正式 6 轮，每份设计轮换三种方法的全部六种排列。各进程在不同核心准备输入，实际测量依次放行至 CPU 2，不互相抢盘。只计真实 SQL COMMIT 的开始至返回（重放取对应边界）；不是完整保存时间。

| 方法 | 保留什么，去掉什么 |
| --- | --- |
| 实际保存（db） | iEDA 写完整对象、15 张表；只在阶段、表 checkpoint 和文件系统调用边界计时；普通计时组不抓栈、不复制负载。 |
| 普通文件（raw） | 从已验收的新库写入过程捕获每次写的**实际字节**（含覆写），预先放进内存；保持主文件打开模式、写偏移、长度、顺序、两次 fsync 和开库到提交的间隔，不做 DuckDB 表处理。 |
| 保留间隔的普通文件（paced） | 额外按同一设计上一轮产品记录在写调用间等待（预热用捕获记录）。仅检验写入节奏是否改变同步等待；重放总耗时含人为等待，不能当产品性能。 |

在 filler 上，数据同步／新文件头同步分别是 **94.99／33.34 ms**，routed 为 **100.64／33.38 ms**（各自中位数）。paced 的两次同步合计分别为 143.60／133.49 ms，raw 为 137.54／137.84 ms。不同轮次有波动；这些是同步调用从进入到返回的墙钟，不能分辨文件系统、控制器或物理盘各占多久。两次同步的[调用栈](evidence/stacks.json)均含 `CommitTransaction` 和 `WriteHeader`。独立 `strace` 核对主文件与 WAL 路径，实测 pwrite 偏移、长度与 fsync 顺序匹配；本轮未出现 WAL 写。并非所有 DuckDB 提交都走这一路径。

**如何复核。** 在本目录执行 `python3 -B review.py evidence`。用 [events.tsv](evidence/events.tsv) 的单调时钟重算 [samples.tsv](evidence/samples.tsv) 的 63 组数据，排除 round 0。每个输出均在新进程与参考库比对全部表 DDL、双向 `EXCEPT ALL`；42 个普通文件重放另要求与对应捕获库 SHA-256 一致。未做断电测试。不要相加包容子区间的指标：COMMIT 内的表时间只扣实际表内 pwrite；线程 CPU 并不是另一段墙钟。

**独立的列诊断。** 每份设计另做 1＋3 轮：[columns.tsv](evidence/columns.tsv) 是 15 张表的线程 CPU。表 checkpoint 包含列 `WriteToDisk`，后者包含按调用点区分的“候选压缩分析扫描”和“实际压缩扫描”；两次扫描没有覆盖列状态构建、结束和块管理。调用点只在首次解析符号，避免逐列查符号严重放大 CPU。正式计时组不装这个探针。filler／routed 所有表的总 CPU 在独立诊断为 59.48／58.91 ms，在常规探针组为 55.97／55.58 ms；不要跨组精确相减。

**在 cherry13 复跑。** 需 Linux、可用 CPU 2 和足够的独立准备核心、匹配的 DuckDB C++ ABI、可跟踪自己的子进程。以下从 iEDA 根执行；`B`、`P`、`F` 是前两轮已验收产物，不是空路径：[B 构建说明](../product_windows/README.md)、[P 的测试驱动、小 DEF 和参考库](../save_cost/README.md)。如果临时目录已清理，先按对应说明再生成。将 `W` 建在要测的持久文件系统，不能放 tmpfs。

```bash
D=src/database/edadb/test/all_nested/commit_replay
B=/tmp/ieda-product-windows.I3AfKVgb
P=/tmp/ieda-save-cost.H35mXHAh
F=/tmp/ieda-nested-freeze.zUMVSvVZ
W=$(mktemp -d /tmp/ieda-commit-replay.XXXXXXXX)
findmnt -T "$W" -no SOURCE,FSTYPE
g++ -O2 -std=c++17 -shared -fPIC "$D/trace.cpp" -ldl -o "$W/trace.so"
g++ -O2 -std=c++17 -shared -fPIC "$D/columns.cpp" -ldl -o "$W/columns.so"
python3 -B "$D/run.py" capture "$W" "$B" "$P"
python3 -B "$D/run.py" bench "$W" "$B" "$P" "$F"
python3 -B "$D/columns.py" "$W" "$B" "$P" "$F"
python3 -B "$D/os_check.py" "$W" "$B" "$P" "$F"
python3 -B "$D/review.py" "$W"
```

### 跨机筛盘与完整保存

[三机结果 §20](../../../docs/performance/sky130-filler-results.md#20-换存储后pomelo-完整保存bean4-同机双盘对照)：本目录运行 `python3 -B volumes_review.py evidence/volumes`，复算完整保存、提交、两次同步及写对象时间。每轮开始前观察底层设备 2 秒（不是测量期间其他作业的精确流量）。bean4 仅重放，可用 Python 3.8；pomelo 和 cherry13 完整保存用原 `driver.tcl`、`bench_barrier`、`trace.so`、`checkpoint.so` 和相同 Release，未使用系统 DuckDB。

本轮 cherry13 临时包目录为 `/tmp/edadb-volumes-nQsj64jc`。`screen.tgz` 只含重放脚本、两份真实写入负载、调用顺序及摘要；`product.tgz` 包含 iEDA、DuckDB 1.5.6、探针、原 Tcl、Sky130 DEF/LEF 和已验收参考库，不依赖原机库搜索路径。两包 SHA-256 分别为 `181120c96864972ef6267811b4248ba3f8ad7d84e9da5ad68911fd1c5446cc7f` 和 `f5b0510566b0ef8f4a2a991b2dba0eddede2e2acebc8c8db38ee854a869715ad`。核验包和包内 `SHA256SUMS`，在目标持久盘新建私有目录后执行（目录和文件均不得与先前轮次重名）：

```bash
# PACK 指向已解包的 screen 或 product 目录；OUT 和可选的 SECOND 是事先建好的独立盘目录。
python3 -B "$PACK/volumes.py" screen "$PACK" "$OUT/screen-metrics" "$OUT" "$SECOND"  # 单盘则省略 "$SECOND"
python3 -B "$PACK/volumes.py" product "$PACK" "$OUT/product-metrics" "$OUT"
```

主机输出根：pomelo `/home/zhiyiwang/edadb-bench/commit-screen.GewSSsE8`；bean4 NVMe `/usr3/zhiyiwang/edadb-bench/commit-screen.x50112ya`，RAID `/home/zhiyiwang/edadb-raid-screen.CKsaMNJ1`；cherry13 `/tmp/ieda-vol-local.yY14YUbP`。逐轮 TSV、磁盘负载记录与挂载点已另存到 [evidence/volumes](evidence/volumes)，临时包和生成数据库不纳入仓库。

### pomelo 三路完整读写

三路为接入 EDADB 之前的原生 DEF、优化 SQLite PK/FK + Ordered、DuckDB 全嵌套 + Ordered。不含逐父 Lookup、DuckDB 关系表或 Parquet。与两次同步重放不同，这一轮的裁判是从原始 DEF 或实库恢复完整 iDB、从同一输入构建的 iDB 保存新文件。计时端点是原 Tcl 命令返回；读后导出 DEF、逐表比对以及进程退出均不计时。SQLite 保留 schema 与数据各自的提交，DuckDB 写入为单事务及 1 MiB checkpoint。原生采用原有 fclose，不额外强制持久化。

在 pomelo 的持久盘新目录运行：旧实验包 `product` 不变；追加包 `add` 只含已冻结的 `bin/native`、`bin/sqlite`、`lib/libsqlite3.so.0` 和原宏观测试的 `native.tcl`、`database.tcl`。无需安装服务。新脚本仅在两个驱动的读取计时结束后加 DEF 导出校验。每条路线在每个正式计时位置恰好出现两次。

```bash
# 从本轮 pomelo 工作目录执行；run-new 必须不存在
P=/home/zhiyiwang/edadb-bench/commit-screen.GewSSsE8/product
python3 -B pomelo_baselines.py "$P" add "$PWD/run-new"
# 汇总；第二个实参为含每条命令原始日志的目录，若在远端可直接使用同一目录
python3 -B pomelo_review.py run-new run-new
```

本轮远端目录：`/home/zhiyiwang/edadb-bench/sky130-baselines.HfEbHGVD/run`。本机复算：在本目录执行 `python3 -B pomelo_review.py evidence/pomelo-baselines`。预热、6 轮正式、3 轮阶段诊断分别留存，禁止拿一批的阶段值从另一批的总时间扣除。耗时比逐轮用相同设计、同一操作的原生 DEF 作分母，再取中位数。

### pomelo 列持久化与编码策略

[总报告 §22](../../../docs/performance/sky130-filler-results.md#22-pomeloduckdb-在-checkpoint-中花时间做什么)。两个**独立** A/B，每批都有自己的自动编码对照；不要跨批相减。只在写进程设置策略；两个阶段探针组均核实一次事务、15 表 checkpoint 和两次文件同步。保存和读取分别计完整 Tcl 命令；内容检查在计时外，要求新进程恢复并导出原生参考 DEF、15 表 DDL 和全部嵌套值双向一致。CPU 诊断按顶层字段归属；嵌套字段包含其后代，不把扫描、列和表相加。未预约独占窗口，不是断电测试。

复算：`python3 -B codec_review.py evidence/pomelo-codec/uncompressed` 以及 `python3 -B codec_review.py evidence/pomelo-codec/no_fsst`。对应 pomelo 原始目录是 `~/edadb-bench/checkpoint-columns.zEKlNz1T/{trial,selective,detail}`；最后一个仅作函数归因，不参与两次 A/B 的端到端汇总。

复跑时使用上一节的 product 包和带读写屏障的 `database.tcl`。在每个独立的新输出目录放以下库；`SDK` 为匹配 1.5.6 的 C++ 头目录，`D` 为本脚本目录：

```bash
g++ -std=c++17 -O2 -fPIC -shared -I"$SDK" "$D/../bench_checkpoint.cpp" -ldl -o "$OUT/codec.so"
g++ -std=c++17 -O2 -fPIC -shared -I"$SDK" "$D/fields.cpp" -ldl -o "$OUT/fields.so"
g++ -std=c++17 -O2 -fPIC -shared "$D/columns.cpp" -ldl -o "$OUT/columns.so"
python3 -B "$D/codec_trial.py" "$P" "$DRIVER" "$OUT" no_fsst
```

将末尾换为 `uncompressed` 可复跑另一批；附加 `probe-only` 只跑列级诊断。正式轮不用 fields/columns 探针。按字段的 `fsst_ns` 是 `StringFinalAnalyze` 的线程 CPU，不含其他评分或最终落盘编码。1.5.6 的 GLOBAL 指当前数据库实例：这些实验改动只存在于独占的新库写进程，不修改生产程序或已有数据库。

### cherry13 / pomelo：16 倍合成 routed GCD

从仓库根目录运行以下生成命令。种子由 SHA-256 固定，不能对其他 DEF 直接套用此脚本。同一字节输入用于两台机器；大文件、派生数据库不入库。

```bash
D=src/database/edadb/test/all_nested/commit_replay
WORK=$(mktemp -d /tmp/sky130-scale.XXXXXXXX)
python3 -B "$D/scale_routed.py" scripts/design/sky130_gcd/result/iRT_result.def 16 "$WORK/gcd_x16.def" > "$WORK/fixture.json"
```

每份副本给实例、普通网和信号 IO 加相同的 tile 前缀，修改连接端点，沿 X 轴平移放置及布线。共享两条供电网及两个供电 IO，复制其布线；保留 LEF、Via 定义、引脚局部形状与布线 RECT 偏移。行、轨道、GCell 与 DIEAREA 覆盖放大后的坐标。它测试对象规模和重复字符串，不是另一个芯片，也没有做 DRC/LVS。

复测前，使用 §21 的原生二进制对合成 DEF 运行 `def_init → def_save`，将原生导出的 SHA-256 单独写入 `$WORK/oracle.sha`。用相同输入和驱动运行：

```bash
python3 -B "$D/scale_trial.py" "$P" "$ADD" "$DRIVERS" "$CODEC_SO" "$WORK"
python3 -B "$D/scale_review.py" "$CHERRY_RUN" "$POMELO_RUN"
```

`P`、`ADD`、`DRIVERS` 分别为 §21 的产品包、SQLite/原生附加包、含两份带屏障和读后导出的 Tcl 的目录；`CODEC_SO` 为 §22 的测试配置库，四路均使用已有 Release 二进制。两机同时运行；机内并行准备四个进程，计时窗口逐个放至 CPU 2。每个组合 1 轮预热、4 轮平衡次序的正式样本（每路在每个位置各一次）、3 轮独立阶段诊断。每次写新文件，读在新进程进行；测试热缓存，不丢弃系统页缓存。DEF 导出、哈希、SQLite 完整性/外键检查、DuckDB 15 表 DDL 和双向行差比对均在计时外。复算脚本若找到原始日志，会按哈希和每个计时字段逐条复核，否则检查轮次并从 TSV 重算。

完整四路测试结束后，再独立运行 `python3 -B "$D/scale_commit.py" "$P" "$CODEC_SO" "$FIELDS_SO" "$WORK"`，只测 DuckDB 两种设置各 3 次。`FIELDS_SO` 使用 §22 可捕获 FSST 最终评分的版本。记录函数 CPU、提交内主文件实际写量和两个同步系统调用，写后逐表重开比对；不将这些带探针的时间混入正式样本。

本轮源文件：cherry13 `/tmp/sky130-scale.VE8DHdwW/gcd_x16.def`，pomelo `/home/zhiyiwang/edadb-bench/sky130-scale.I8gUllDH/gcd_x16.def`。各机原始日志在同目录下的 `run/`、`trace-*/`；仓库内只留[复算所需的小文件](evidence/scaled-routed)。即使临时目录被回收，也可用上述生成命令复现相同 SHA 的 DEF。

### cherry13 / pomelo：1 GB 与 10 GB 单设计容量试验

GB 指**输入 DEF 的十进制字节数**，不是数据库大小、多个文件之和或 iDB 的内存占用。以同一真实 routed GCD 为模板在 X/Y 两方向平铺，写出完整设计；各实例、普通网和 IO 有各自的名字，共用电源网。两机独立生成并比较整文件 SHA。此负载保留局部拓扑、放大对象数，不增加跨 tile 的复杂连通性，不是新的流片设计。

```bash
D=src/database/edadb/test/all_nested/commit_replay
SEED=scripts/design/sky130_gcd/result/iRT_result.def
WORK=$(mktemp -d /tmp/sky130-gb.XXXXXXXX)
python3 -B "$D/gb_fixture.py" "$SEED" "$WORK/gcd-1gb.def" 1000000000 --workers 24
python3 -B "$D/gb_fixture.py" "$SEED" "$WORK/gcd-10gb.def" 10000000000 --workers 24
python3 -B "$D/gb_trial.py" "$WORK" "$P" "$ADD" "$CODEC_SO"
python3 -B "$D/gb_report.py" "$WORK"
```

`P`、`ADD`、`CODEC_SO` 同上一节。两机并行，机内逐路独占计时进程，不清系统页缓存。每路先做 **1 次容量测量**，不报中位数。原生 DEF 既是基线，也是同机导出对照；DB 写新库、另一进程打开、读回完整 iDB、导出 DEF，核对精确 SHA 及四个 DEF 段的记录数。Tcl 命令不含准备输入和事后核验；另从同次运行拆出初始化、建表、对象操作及提交，未归属时间不补进对象操作。未核验的写命令即使已经计时，也不算通过。

运行前按 1 GB 峰值估算 10 GB 是否能容纳；运行时每秒检查可用内存、cgroup 上限和本进程换页，常规测量保留至少 12 GiB 或启动时可用内存的 1/6（取大者）。边缘情况可在初测全部结束后追加 `--sizes 10 --capacity`：按 tile 数估算，允许预测峰值超出试跑预算最多 10%，但不高于实际可用内存。试跑每秒执行相同的停机检查，保留至少 16 GiB 或启动时可用内存的 10%（取大者）；发生进程换页立即停止。没有完成时间时写原因，不外推。用 `gb_report.py <cherry13结果目录> <pomelo结果目录>` 复核两机 SHA、二进制身份与通过的分阶段时间；报告只需要各目录的 `config.json`、`trials.jsonl` 和（若有）`capacity.jsonl`。

### 单设计规模：10 MB、100 MB、1 GB、10 GB、20 GB

```bash
python3 -B "$D/gb_fixture.py" "$SEED" "$WORK/gcd-100mb.def" 100000000 --plan-only > "$WORK/layout-100mb.json"
python3 -B "$D/gb_fixture.py" "$SEED" "$WORK/gcd-20gb.def" 20000000000 --plan-only > "$WORK/layout-20gb.json"
python3 -B "$D/gb_followup.py" "$WORK" "$P" "$ADD" "$CODEC_SO" "$SEED" --workers 24
```

10 MB 使用 `evidence/scaled-routed` 的三个诊断轮次。后续脚本等待在跑的 1/10 GB 测试和容量复测交回机器，依次做 100 MB、仅补未实跑的 10 GB、20 GB。每个新增输入独立生成并散列，再逐路写库、另一进程重开、与同机原生参考对比。两机并行、机内串行。状态见 `followup-state.json`，追加回执见 `followup.jsonl`。没有通过校验的操作不报耗时；内存保护中止不是性能样本。运行 `gb_report.py <cherry13结果目录> <pomelo结果目录> --archive <输出目录>` 生成五档矩阵和可直接导入 Excel 的数据。当前上限是 20 GB。

对单独一次容量重试，执行 `python3 gb_report.py evidence/retry10g/pomelo --capacity-speedups 10`（从本目录运行）。输出 TSV；只读取该目录的容量配置与回执，不拿旧批次或其他主机的文本时间当分母。读、写加速比分别为原生 DEF 命令时间除以数据库对象操作时间；无完整校验的路线保留状态、数值留空。

<a id="bean4单一运行目录"></a>

### bean4：同一 10 GB 输入，单独作同机对照

- 工作目录：`/usr3/zhiyiwang/edadb-bench/sky130-10g.eOuBHtki`，本地 NVMe。系统 glibc 2.31，冻结的 iEDA 二进制需要 2.35；不重编、不改系统。独立目录包含原 `product/`、`add/`、选择性编码探针 `codec.so`、匹配的 `tcl8.6/` 及 `runtime/`。后者含 ELF loader 和在构建机上对这三种二进制与探针运行 `ldd` 解析出的系统共享库（按 SONAME 复制）。用私有 loader 的 `--list` 核实三个二进制的依赖均在实验目录解析。只有 iEDA 子进程使用这个运行时。
- 将旧批的 `config.json`、`trials.jsonl` 分别置为 `reference-config.json`、`reference-trials.jsonl`。只借用程序/输入哈希及 1 GB 峰值作大内存准入估计，**不借用其他机器的耗时**。新目录中执行 `numactl --interleave=0,1 python3 -B -u gb_single_host.py . --workers 24`。24 个 worker 仅生成输入，不并行跑正式对照；计时进程固定 CPU 2，DuckDB 1 线程、1 MiB checkpoint 阈值。
- 先在 `smoke/` 验证四条路线。全通过后在 `formal/` 生成目标 DEF，要求与原 10 GB 输入的字节数、SHA 和对象数完全一致；随后串行运行原生 DEF、DuckDB 自动、DuckDB 排除 FSST、SQLite。每秒检查换页与含 cgroup 上限的内存余量。每个数据库样本须重开并匹配本机原生 DEF 的导出哈希和对象计数。
- `tail -f run.log` 看阶段；`formal/<role>/monitor.jsonl` 是运行中心跳，不是正式耗时；每完成一条路线，`formal/speedups.tsv` 自动原子更新。只引用其中标为 `verified` 的行，不把 `smoke/speedups.tsv` 当成 10 GB 数据。
