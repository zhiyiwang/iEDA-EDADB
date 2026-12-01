# 保存 / 恢复：哪段时间包含数据库关闭？

**原 Tcl 不含最终关闭。** [原驱动](../../../../../scripts/edadb/performance/benchmark.tcl#L18)在同步命令返回时停止计时。成功的 [writer](../../../manager/builder/def_builder/def_write_edadb.cpp#L124) 提交设计事务后返回；[reader](../../../manager/builder/def_builder/def_read_edadb.cpp#L164) 完成 iDB 恢复后返回，builder 还会同步建 Net/Bus。二者的 adapter 析构函数均为 default。初始化中显式 `closeDatabase()` 是[配置失败路径](../../idb/edadb_idb_init.cpp#L128)，不是正常关闭。成功连接属于[函数静态单例](../../core/include/edadb/Singleton.h#L25)，其中 [Connection 和 DuckDB](../../core/include/edadb/backend/duckdb/DbManager4Duckdb.h#L19) 在退出时按成员声明的逆序析构。[flow_exit](../../../../interface/tcl/tcl_flow/tcl_flow.cpp#L42) 调用正常的 `exit(0)`。独立的 Pin 写诊断也观测到两份输入在 command 结束后才析构最终 Connection 和 DuckDB：[事件序列](io_baseline/edges.tsv#L15)。这些诊断时间不作为正式样本。

**每个设计、每对、每条路线一个新库、三个新进程**：保存、恢复、原 Tcl 导出校验。前两次各用两只独立的钟量同一次调用；两行 lane 指标不是两次独立采样。不为两种边界重复准备数据库。

| lane / 主指标 | 起止 | 刻意排除与验证 |
|---|---|---|
| `command` / Tcl ms | 复用 pin_batch 的 benchmark.tcl，保持原 `time_command` 函数和调用参数不变 | 不含 LEF、写前原生 DEF 解析、读后原生导出、最终关闭。计时后另起原 Tcl 读进程导出，与该设计的原生 SHA 严格比较。 |
| `completion` / release → exit ms | 在原 Tcl 已准备好、即将调用相同 `time_command` 时，父进程用单调钟计时并放行；Linux pidfd 可读时停止 | 含 IPC 放行、原命令、计时输出、flow_exit、引擎关闭及其余正常进程清理；**不是单独析构耗时，也不是断电持久性证明**。恢复不执行无关的 DEF 导出；该库随后由独立的原 Tcl 进程重新恢复、校验同一原生 SHA，不计入此窗口。 |

生成的 `completion.tcl` 保留原 timer 和调用参数，仅在调用前插入握手、去掉计时后的读回 DEF 导出。另记 `launch_to_exit_ms`、子进程峰值 RSS；第三个验证进程的时间不进入配对。没有 LD_PRELOAD、阶段计时、strace 或人为 checkpoint/fsync。两个独立时钟的差值也不能解释为纯 close。

**配对与分母。** 两份真实输入为 `filler` 和 `routed_irt`，沿用 pin_batch formal manifest 的 DEF/LEF/Tcl/原生导出 SHA；不拼历史样本。CPU 2、DuckDB 1 线程、Ordered、写新库时仅选嵌套 iNetSD。共用 pin_batch 独占锁。每输入预热 1 对，正式 6 对（3 AB、3 BA；另一个设计反向起步）。每进程启动前在计时外顺序读完相同的 LEF 和输入 DEF；恢复还读完**该路线自己的完整 DB**，不是给大库小库预读同样的固定字节数。每库退出后无 WAL，以独立只读连接查 `pragma_database_size()` 中该实体的实际 block_size、总/用/空块，并记文件字节数；与该路预期不符即失败。不把文件字节数当实际 IO 量。

`samples.tsv` 记录原始样本及文件；`pairs.tsv` 记录顺序、两路毫秒、A/B（加速比，分母 B）、B/A（以基线 A 归一）、(A−B)/A（耗时减少比例，分母 A）。write+read 在**同对同路同 lane**先相加；不含核验，不是跨进程连续实测墙钟。`summary.json` 只对六个正式配对取中位数，不用中位数相除。不同边界的时间绝不相加。

**本批次只比较启动线程数。** A 是已验收的 `/tmp/pin-batch-duck-v1/iEDA`；B 为 `/tmp/start-one-duck-final/iEDA`，只多传 `EDADB_DUCKDB_THREADS=1`。两边的会话仍设置并校验 1 线程；均不传 `EDADB_DUCKDB_BLOCK_SIZE`，每份库实测均须为 262144 字节块。16 KiB / 64 KiB 反例对应的旧产品不可充作候选。等同一二进制、环境及实际块大小的产品 gate PASS，并确认主机没有独立诊断/构建争用。正式失败保留现场，不发 PASS。

```bash
p=src/database/edadb/test/storage_block
python3 -B "$p/pairs_test.py"  # 仅 Tcl 替身及门禁/统计测试，不启动 iEDA
python3 -B "$p/pairs.py" /tmp/start-one-formal-final --gate /tmp/start-one-check-final/manifest.json --publish
```

对未来**另经产品验收**的处理，可用 `--candidate PATH` 与 `--same-binary` 给同一二进制两套环境，无需重编；纯物理块实验可设置 `--no-b-startup-one --a-block-size BYTES --b-block-size BYTES`。本次命令不用这些开关。必须提供覆盖两路实际处理的 PASS gate。完整 DB、验证导出和日志留在新 `/tmp` 批次目录；`--publish` 只在 PASS 后将清单、原始表、摘要及实际 Tcl 归档到 `results/formal/<批次名>/`，不覆盖历史。
