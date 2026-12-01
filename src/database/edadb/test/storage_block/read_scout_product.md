# 线程数在产品 open 时生效：最终二进制验收 PASS

只验 `/tmp/start-one-duck-final/iEDA`，SHA-256 `6ff9eaa21928a4d6ff94195c4953b208933521644d67038615c3ad55b4dca344`。对照为已验收的 Pin 版 `/tmp/pin-batch-duck-v1/iEDA`（`e02b4140…`）。最终构建快照中保留 `EDADB_DUCKDB_THREADS`，没有 64 KiB 块参数。这里的结果来自真实二进制，不是先前替换构造参数的早配线程原型。

| 独立产品进程 / 选项 | 开库完成：创建/回收 | 连接构造完成：threads | 旧 SET 后：创建/回收 | 到进程退出：创建/回收 |
|---|---:|---:|---:|---:|
| Pin 版读/写，仅旧 benchmark 开关 | 39/0 | 40 | 39/39，threads=1 | 39/39 |
| 最终版读原库、写新库、重开读回，仅 `EDADB_DUCKDB_THREADS=1` | **0/0** | **1** | 无 SET | **0/0** |
| 最终版不设任何线程参数，读原库 | 39/0 | 40 | 无 SET | 39/39 |

- 比较的是**同一绝对库路径**下的实际产品连接。Pin 版执行旧 SET 后和最终版刚打开时，`duckdb_settings()` 的 **159 个名称及值全部相等**；读、写各独立比较。最终版无 flag 时，159 项也与 Pin 版未 SET 时一致。两边都没有设置块大小，独立重开两份新库均为 **262,144 字节/块**。
- “其他设定不变”指目标都是 1 线程的 A/B。与默认 40 线程相比，旧 SET 本身会改变三个报告项：`threads`、别名 `worker_threads`、派生的 `write_buffer_row_group_memory_limit`（502.1 MiB → 10.0 GiB）。新路径得到同样三个值，没有新增差异。
- 观察器只转发原 DuckDB 构造/SQL 及原 pthread 调用，不改参数、不设置线程；在产品自己的连接上发只读 `SELECT name,value FROM duckdb_settings()`。计数从目标 DuckDB 构造入口到退出，统计成功的 pthread create/join；未把设置读取或计数用于性能结论。
- filler 读原有嵌套 Net 库；写新库未设任何布局开关，保留默认 41 张关系表。两份库 41 表逐表双向 `EXCEPT ALL` 为零，最终库重开后 DEF 与已验收的原生摘要一致。本轮不替代 16 输入全套验收，也没有修改逐格 reader。

[归档证据](read_scout_product_results.json) 包含二进制/构建/脚本/日志指纹、各边界计数、159 项设置名、每份完整快照的 SHA-256 与相对差异、逐表行差。原始清单与日志在 `/tmp/start-one-product-observer-final/`；仓库归档不复制无关的主机设置值。复现使用新的输出目录：

```bash
python3 -B src/database/edadb/test/storage_block/read_scout_product.py /tmp/my-start-one-product --cpu 17
```
