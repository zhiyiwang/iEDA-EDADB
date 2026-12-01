# 新建快照：初始化、提交和关闭

问题只有两个：提前设置 1 线程能否缩短**完整保存**？保持产品 schema 和事务，装入很少数据与完整 Sky130 设计时，提交和关库在向哪些文件写、等多久？

- 基线是已经扩大 Instance/Net 写批次的 Release（不是最早的里程碑）。候选只有 [core 开库差异](early-open.diff)：仅在显式要求 1 线程时传给 DuckDB 构造函数；已有连接上的 SET、验证和 1 MiB checkpoint 完全相同。两者都是独占新文件、同一个事务、主库关闭后才返回。
- 正式组：两个真实 DEF，各 1 轮预热、6 轮 AB/BA 配对。预加载 LEF/DEF 后，逐进程放行到 CPU 2；各臂都记录相同的产品阶段，不加载 I/O 探针。裁判是完整 Tcl 保存时间，不仅看初始化。预定保留条件：两份设计各至少 5/6 轮更快、配对中位降幅均至少 2%。另外记录放行到进程退出，不把退出成本算成数据库提交。
- 诊断组：独立 1＋3 轮，在两份整库之外增加合法小设计（从 filler 提取文件头、die、第一条 Row 和第一个 Instance，不含 Net）。不是空事务；15 张表一致。对库文件和 WAL 记录 DuckDB 使用的 libc write/pwrite 的实际返回字节，以及 fsync/fdatasync 的进入到返回时间；这是进程观察的文件 I/O，不是物理设备流量。用产品阶段和最后一次连接析构、数据库析构的时间戳分出 init、COMMIT、最终 close；其余事件不硬归入这三段。构造函数耗时含其内部同步，不能再加一次。
- 每个整库样本退出后独立重开，与已验收原库逐表双向 EXCEPT ALL 并比对 DDL；小样本同样重开，并额外用原生 DEF 导出作对照。另取两种程序在两份完整设计上的最后一轮保存，分别用相应产品恢复为 iDB，对照原生 DEF 字节和 Pin 等引用轨迹，见[重开回执](evidence/reopen/checks.json)。新进程恢复不是断电测试。

复核保存的时间和 I/O：`python3 -B review.py evidence`（在本目录）。原始正式组和诊断组分目录，round 0 不进入汇总。

复现需要与 [写窗口实验](../product_windows/README.md) 一致的冻结 Release 产物、DuckDB 1.5.6 和两个真实设计。以其无探针扩批版为 late，在相同源码的临时副本将本目录 diff 应用于 core，按相同配方构建 early；run.py 核验构建快照除该头文件外完全相同，拒绝覆盖已存在的结果目录。示例从 iEDA 根目录运行：

```bash
S=src/database/edadb/test/all_nested
SDK=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
F=/tmp/ieda-nested-freeze.zUMVSvVZ
B=/tmp/ieda-product-windows.I3AfKVgb
W=$(mktemp -d)
# 以下 build.py 在含 early-open.diff 的源码副本中执行；B/release 是未应用该 diff 的基线
python3 -B "$S/product_windows/build.py" "$F" "$W/early"
g++ -std=c++17 -O2 -shared -fPIC "$S/save_cost/io_probe.cpp" "$S/cost_now_close.cpp" -ldl -o "$W/io.so"
g++-10 -std=c++17 -O2 -shared -fPIC -I"$SDK" "$S/init_cost_probe.cpp" -ldl -o "$W/init.so"
python3 -B "$S/save_cost/run.py" "$F" "$B" "$W" formal
python3 -B "$S/save_cost/run.py" "$F" "$B" "$W" diagnostic
python3 -B "$S/save_cost/run.py" "$F" "$B" "$W" reopen
python3 -B "$S/save_cost/review.py" "$W"
```
