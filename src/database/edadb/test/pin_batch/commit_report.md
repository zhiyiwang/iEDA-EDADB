# DuckDB design COMMIT 独立诊断 · 2026-11-30

同一 Sky130 GCD filler；控制 `/tmp/net-window-duck-v2/iEDA`（acbe8717），候选 `/tmp/pin-batch-duck-v1/iEDA`（e02b4140）。每版 3 次独立写入，新进程、新 DB，嵌套 iNetSD / Ordered / DuckDB threads=1。CPU 16、主机 cherry13、/tmp 为 ext4；与 CPU 2 正式计时共用互斥锁。持久性和 checkpoint 参数未变。以下**只用无 strace 的 6 个诊断样本**，不用于计算产品加速比。

| 范围 | stage 外层 ms | Query 墙钟 ms | 调用线程 CPU ms | fsync 次/墙钟 ms | fsync 内阻塞估计 ms | Query 运行队列 ms | 未归因 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| 控制 design | 332.514 | 332.412 | 87.860 | 3 / 246.754 | 244.208 | 0.057 | 0.006 |
| 候选 design | 328.968 | 328.844 | 88.295 | 3 / 242.960 | 240.523 | 0.045 | 0.005 |
| 控制 schema（对账） | 23.977 | 23.898 | 1.687 | 1 / 22.287 | 22.212 | 0 | ≈0 |
| 候选 schema（对账） | 32.336 | 32.267 | 1.670 | 1 / 30.671 | 30.613 | 0 | ≈0 |

各列独立取中位数，**不能横向相加**；每轮的未舍入收支见 `commit_results/samples.tsv`。两版 design 的三次 fsync 均为 **WAL → 主库 → 主库**；每个样本中第一次主库 fsync 最长（控制 134–184 ms，候选 184–200 ms，四舍五入）。每版每轮 fdatasync 均为 0 次、0 ms。这里解释等待发生在哪里，不以两组时间之差判断 Pin 改动的性能。

**计时与归属。** 探针使用同一 DuckDB C++ 头文件和 `RTLD_NEXT`；不替换结果、不跳过调用。仅对字符串重载的原始 `Connection::Query("COMMIT;")` 取调用前后的 `CLOCK_MONOTONIC` 和 `CLOCK_THREAD_CPUTIME_ID`，非 COMMIT 直接转发。按既有 `edadb_profile_boundary` 的单调时间和 TID 验证：每轮 `schema.commit` 和 `adapter.transaction.commit` 各包住一次同线程 Query，依序不交叠，且既有 EDADB_DETAIL 各报一次。建库的主库 fsync 在两窗口之外，未归入 design。每次写后用只读连接核对完整 DDL 与已验收 nested schema 一致。

- 同步探针**不按线程或 stage 开关过滤**，记录整个进程的调用起止、TID、返回码和调用前实际 `/proc/self/fd/<fd>` 目标；再按时间区间与 Query 关联。跨界事件使审计失败，不会静默丢弃。两版各另跑一次 `strace -ff -yy`：每个进程生命周期各观察到 40 个 TID，按每个 TID 的顺序、调用、FD、路径、返回码与探针完全一致；每版 5 次 fsync 均在调用线程（建库 1、schema 1、design 3），没有后台线程的 fsync/fdatasync。配置 1 个 DuckDB 线程不能代替这一校验。
- 每轮等式：Query 墙钟 = 调用线程 CPU + Query 运行队列 + 调用线程同步内阻塞估计 + 未归因。同步内阻塞估计 = 同步墙钟 − 同步内线程 CPU − 同步内可运行队列等待（`/proc/thread-self/schedstat` 第二列增量）；不把整个 fsync 墙钟当阻塞，也不重复加其中的 CPU。design 的每一次 fsync 均有自愿切换；耗时最长的那次每轮 77–131 次，且有约 2.2–2.4 ms 的线程 CPU。这里能归属到**同步调用内非运行、非排队时间**，不能进一步等同于介质服务时间。不同计数器并非原子快照；保留带符号的未归因量（schema 最小 −264 ns），不裁零，也不猜其他原因。
- 原始逐调用和时间戳在 `commit_results/events.tsv`，单位 ns；`commit_results/raw/` 保留独立进程日志、两组全线程 syscall 记录、构建/运行参数及 SHA。带 strace 的两轮仅用来审计，不能混入上表。Query 窗口含内部几个探针的开销，stage/整条 Tcl 命令不是 Query 时间。

**候选引擎路径。** 一次额外的 **无 LD_PRELOAD**、非计时 `strace -f -yy -k`；每条均由 `LocalFileSystem::FileSync` 进入 fsync。直接证据是 `commit_results/raw/candidate-stack.strace`：

| 调用（原始行） | 实际文件 | DuckDB 栈中的调用者 → 被调用者 |
|---|---|---|
| 建库（1） | 主库 | LoadDatabase → CreateNewDatabase，不是设计提交 |
| schema（21） | WAL | DuckTransaction::Commit → SingleFileStorageCommitState::FlushCommit → WriteAheadLog::Flush |
| design 1（53） | WAL | DuckTransactionManager::CommitTransaction → SingleFileCheckpointWriter::CreateCheckpoint（经 StorageManager）→ StorageManager::WALStartCheckpoint → WriteAheadLog::Flush |
| design 2（86） | 主库 | SingleFileCheckpointWriter::CreateCheckpoint → SingleFileBlockManager::WriteHeader+0x72e |
| design 3（118） | 主库 | 同一条 checkpoint 路径 → WriteHeader+0x7f8 |

同一 libduckdb.so 的反汇编中，`0x1f52239` 和 `0x1f52303` 都调用 FileHandle::Sync，两者之间有 DatabaseHeader::Write 和 ChecksumAndWrite；栈的两个返回地址恰好是 `0x1f5223e`、`0x1f52308`。因此候选这次 design 的 WAL 同步也属于 checkpoint 开始路径，不应与 schema 的常规 WAL FlushCommit 混同。未为控制单独取栈，不推断 checkpoint 的触发阈值，更不据此认为任何同步可移除。

**复现。** 在仓库根目录、正式计时空闲时运行，输出目录须不存在。需要 Linux procfs、同版 SDK/二进制及验收输入；后两种 strace 采集需要对自启动子进程的 ptrace 权限。Python 3.10+。

```sh
d=src/database/edadb/test/pin_batch
python3 -B "$d/commit_run.py" /tmp/commit-primary-new control candidate
python3 -B "$d/commit_run.py" /tmp/commit-kernel-new control candidate --trace
python3 -B "$d/commit_stack.py" /tmp/commit-stack-new
python3 -B "$d/commit_audit.py" /tmp/commit-primary-new /tmp/commit-kernel-new /tmp/commit-stack-new /tmp/commit-audit-new
objdump -dC --start-address=0x1f52236 --stop-address=0x1f52308 /home/zhiyiwang/cs/db/duckdb/sources/v1.5.6/libduckdb.so
```

本次对应的三个临时目录为 `/tmp/design-commit-primary-v1`、`/tmp/design-commit-kernel-v1`、`/tmp/design-commit-stack-v1`。归档原始文件和 TSV 的 SHA-256 见 `commit_results/audit.json`。
