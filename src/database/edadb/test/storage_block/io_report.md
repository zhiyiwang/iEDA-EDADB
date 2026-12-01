# DuckDB 主库/WAL 写请求归因（2026-11-30）

独立诊断，非正式计时。CPU 16，单个新进程写入一份新库并正常退出，DuckDB threads=1、Ordered、嵌套 iNetSD。按目标 FD 的真实路径合计写请求长度（B），不是 WAL 峰值、文件净增量或设备实际落盘字节；以下各样本的 syscall 返回字节均等于请求字节。

**最终版 start-one：filler 未见延后到 close 的写入或同步。** `/tmp/start-one-duck-final/iEDA`（SHA-256 `6ff9eaa21928a4d6ff94195c4953b208933521644d67038615c3ad55b4dca344`）开启 `EDADB_DUCKDB_THREADS=1`，不设块大小；只读打开确认块为 262,144 B。逐阶段写入字节、写入/同步/关闭次数均与 256 KiB 基线 filler 一致。全程跟踪到 1 个 TID；建库、schema、design 分别有 1、1、3 次 fsync，fdatasync 为 0。Tcl 计时结果输出至正常退出，唯一主库/WAL 调用是 DuckDB 析构中的 `close(main_fd)=0`（54 µs）。没有数据库写入或同步不等于退出零耗时：本次带探针从 Tcl 输出到 exit_group 约 20 ms，不作为性能样本。不外推到其他输入。

| 产品 / 输入 | 阶段 | WAL：请求 B / fsync 次 | 主库：请求 B / fsync 次 |
|---|---|---:|---:|
| 全部样本 | 建库 init | 0 / 0 | 12,288 / 1 |
| 全部样本 | schema.commit | 21,424 / 1 | 0 / 0 |
| **最终版** start-one 256 KiB，filler | design COMMIT | 49 / 1 | 11,800,576 / 2 |
| 同上 | 最终 close | 0 / 0 | 0 / 0 |
| 基线 256 KiB，filler 与 routed_irt 各自 | design COMMIT | 49 / 1 | 11,800,576 / 2 |
| 同上 | 最终 close | 0 / 0 | 0 / 0 |
| **负样本** v2 64 KiB，filler | design COMMIT | 1,455,662 / 1 | 0 / 0 |
| 同上 | 最终 close | 49 / 1 | 3,739,648 / 2 |
| **负样本** v2 64 KiB，routed_irt | design COMMIT | 1,329,453 / 1 | 0 / 0 |
| 同上 | 最终 close | 49 / 1 | 3,674,112 / 2 |
| **负样本** v1 16 KiB，仅 filler | design COMMIT | 1,455,662 / 1 | 0 / 0 |
| 同上 | 最终 close | 49 / 1 | 2,265,088 / 2 |

**64 KiB 负证据。** 旧 v2 二进制 SHA-256 为 `1ffc21f1a88d432eea7ed3734f329c504d85b43e49a5daad275a0ae7f02015e0`，与 build.json 一致。软件配置与基线相同，仅替换二进制并指定 `EDADB_DUCKDB_BLOCK_SIZE=65536`，只读打开两份产物均确认 65,536 B。基线在 design COMMIT 内写主库 45 个 256 KiB 块和一个 4 KiB header；v2 在 COMMIT 内只写 WAL 并同步。在最终 `DuckDB::~DuckDB` 内才有 49 B WAL 写和一次同步、主库块写（filler 57 个、routed_irt 56 个）、4 KiB header 写及两次主库同步；不是在 `Connection::~Connection` 内。两个最终析构均晚于 Tcl 输出 `EDADB_PERF edadb_write`。不能从命令变短推出工作消失。

基线两份各自全生命周期共 5 次 fsync；v2 两份各自 6 次（建库 1、schema 1、design 1、close 3）；均无 fdatasync。包括建库和 schema，主库/WAL 的请求字节合计：基线两份各为 11,812,864 / 21,473，v2 filler 为 3,751,936 / 1,477,135，v2 routed_irt 为 3,686,400 / 1,350,926。即主库请求减少、WAL 请求增加，同时主库同步从命令内移到命令外。每输入每配置仅 1 个 trace，不能用 strace 延时比较产品性能，也不代替兼容性验收。

**16 KiB 仅作负证据。** v1 filler 的关闭模式类似，但完整验收有 7/16 个 case 失败（见 `evidence/check/16k-v1/manifest.json`），一次成功 trace 不能覆盖这些反例。此样本不计入 v2 结论。

**证据口径。** `io_bound.cpp` 给已有 stage 回调以及两个动态析构函数的原调用加进/出标记；不绕过写入、析构、checkpoint 或同步。`strace -ff -yy -ttt -T` 从进程启动跟至退出，逐 TID 取 FD 路径、请求长度、返回值、偏移、耗时。按最内层边界分账，跨界调用拒绝归类；独立检查最终析构晚于 Tcl 计时输出，且收到了正常 exit_group。每份归档中：

- `summary.tsv` 按阶段和 WAL/main 分账，含零行；`events.tsv` 是每次目标 syscall，`edges.tsv` 是可对齐的边界。初始化期间也有临时 Connection 析构，与最终析构用边界区分。
- `*.strace.gz` 保留未删节的各 TID strace 文本（含空 TID，从 FD 路径而非 FD 编号识别文件）；`audit.json` 记录 SHA、DEF、命令、环境、TID 数及只读 `pragma_database_size()` 查得的实际块尺寸。全过程无其他 FD 同步时 `other_fd_sync=[]`。
- 时间仅用于定位，不当性能样本。未计页缓存回写、文件系统日志或设备写放大；这些指标不证明为何引擎选择某个 checkpoint 时机，亦不意味着可省略同步。

**复现**（从仓库根目录；需允许 strace 跟踪自启动的进程；使用新的输出目录，不使用正式 timing 锁）：

```sh
d=src/database/edadb/test/storage_block
python3 -B "$d/io_run.py" /tmp/io-start-one-repeat --binary /tmp/start-one-duck-final/iEDA --start-one --designs filler
python3 -B "$d/io_audit.py" /tmp/io-start-one-repeat /tmp/io-start-one-evidence
python3 -B "$d/io_run.py" /tmp/io-pin-repeat
python3 -B "$d/io_audit.py" /tmp/io-pin-repeat /tmp/io-pin-evidence
python3 -B "$d/io_run.py" /tmp/io-64k-repeat --binary /tmp/storage-block-duck-v2/iEDA --block-size 65536 --designs filler routed_irt
python3 -B "$d/io_audit.py" /tmp/io-64k-repeat /tmp/io-64k-evidence
```

最终版归档在 `io_start_one_final/`（原始库：`/tmp/storage-io-start-one-final/filler/design.db`）。基线、64 KiB 负证据、16 KiB 负证据分别归档在 `io_baseline/`、`io_v2_64k/`、`io_negative_16k/`。旧 v1 单例配置为 `--block-size 16384 --designs filler`。各次原始 trace 与库也在 `/tmp/storage-io-baseline-v1`、`/tmp/storage-io-64k-v2`、`/tmp/storage-io-16k-v1`。
