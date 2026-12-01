# DuckDB 产品正确性门禁（不计时）

**唯一放行：start-one-final。** `/tmp/start-one-check-final/manifest.json` 的 SHA-256 为 `f8db334849656f3915173086117d76e3a1bb7ee7e8d2dd6dd9cbca7f27d747f2`。候选仅设 `EDADB_DUCKDB_THREADS=1`，不设块大小；在适配器执行 SQL SET 前实测对照 40、候选 1。16/16 例（新读旧、旧读新、新读新）均为原生 DEF 字节一致，恢复对象图一致，544 次表级多重集双向比较无差；所有库实测 262,144 字节块。两种注入均独立重开 34 表零行，重新写读与对照一致。Gibbs 交接收据见 `start-one-final/receipt.json`。

三个候选分别使用全新的目录。基线均为已验收的 `/tmp/pin-batch-duck-v1/iEDA`。脚本只给指定候选传 core 环境变量；SQL 用独立进程以只读方式重开库，从 `pragma_database_size()` 的目标库记录读实际块大小。仓库中的 `manifest.json.gz` 只含 JSON，不含数据库；可用 `gzip -dc ... | sha256sum` 核对原始门禁。

| 已排除的配置 | 保留结论 | 原始 manifest SHA-256 |
|---|---|---|
| v1 / 16 KiB | **FAIL**。16/16 新读旧成功；6 例新库写入进程 SIGSEGV，9 例完整通过。另 1 例 routed_irt 是共享对照库锁冲突，私有副本补验 34 表及 flush 全通过，未改原门禁。2/2 注入回滚通过。 | `1dee922d0ccfadf9b159e4a1a528595ab6a4249533ba3e55341614b62b050349` |
| v2 / 64 KiB | **FAIL**。15/16 完整通过；net_branches 正常产品读写、对象图及表差通过，但带观测的额外写入 SIGSEGV。第二批故障后独立重开 34 表全空，但新路径重试在 Tcl 写命令返回后 SIGSEGV；不放行。 | `54944b3233ccc9aec850262c002e367cbb372a75c3cc56b4a52fc01cd35dca6f` |

16 KiB 无探针复核见 `16k-v1/close-plain-stress.json`：同一产品、同一 1,025 Pin 压力 DEF，未设块变量时写读通过（262,144 字节）；设为 16,384 时两次均在 `PB_OK` 后以 -11 退出。普通 pin_branches 两次、pin_derived 三次无探针成功，故并非所有输入每次必现。`16k-v1/close-stack.txt` 是 pin_branches 的无 LD_PRELOAD 调试运行：SIGSEGV 位于进程退出时 DuckDB Close → checkpoint → 压缩方法选择；没有证据将根因归给大索引。

**原始反例（全部在 /tmp，保留输入、数据库与对应 WAL）：**

| 路径 | SHA-256 |
|---|---|
| `/tmp/storage-block-check-v1/pin_branches-16k.tar.gz` | `a3c849dffd5ff291a9a38740b21ee9fd9d3cc5c3065e129c0ef3cd99c3ea26b6` |
| `/tmp/storage-block-close-stress-v1/16k-plain-stress.tar.gz` | `2e4eb38cb5b35dafa565f0686553635838a7ac6c5ae2a56e9fe84b45c011fa19` |
| `/tmp/storage-block-check-v2/stress-retry-64k.tar.gz` | `45da8263abd823c5facbf278b1d4d117ce8a434b3b4c45b81fef67d06ce48f50` |

重验最终线程候选的命令（从仓库根运行，输出必须是新目录）：

```sh
python3 -B src/database/edadb/test/storage_block/check.py \
  --candidate /tmp/start-one-duck-final/iEDA --startup-threads 1 --unset-block-size \
  --candidate-sha256 6ff9eaa21928a4d6ff94195c4953b208933521644d67038615c3ad55b4dca344 \
  --out /tmp/start-one-check-repeat
```
