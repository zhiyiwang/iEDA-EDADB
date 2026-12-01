# DuckDB Pin 产品验收（不计时）

门禁为 `/tmp/pin-batch-check-v1/manifest.json`，本目录保存其逐字节副本及两份注入日志。清单 SHA-256：`3479b6d2703d62e8c2c5fbd09580d11fb91c23639efef9978c5fba4d235ab546`。顶层 `control_sha256`、`candidate_sha256` 对应 A/B 二进制，`status` 为 `PASS`。

16/16 组：以已验收 Net-window B 的库作为本轮 A（不是上轮的 control.db）。候选产品用 Ordered 读回，导出与缓存原生 DEF 逐字节同 SHA；独立的 graph 程序读取候选库，校验活 iDB 指针、backlink/virtual 轨迹和导出。每组均比较目录与 34 表全部列，两向 `EXCEPT ALL` 均为零。每组非 Pin 的引擎 flush 序列与 A 相同，包括 Instance128 和 nested Net。指纹及表差分别见 `cache`、`cases`。

| 输入 | A 每条路径非空 flush 次数（Pin / Port / LayerShape / Rect） | B 每条路径非空 flush 次数 | B 单批各路径行数（先父后子） |
|---|---|---|---|
| filler | 56 / 56 / 56 / 56 | 1 / 1 / 1 / 1 | 56 / 56 / 56 / 56 |
| routed_irt | 56 / 56 / 56 / 56 | 1 / 1 / 1 / 1 | 56 / 56 / 56 / 56 |
| pin_branches | 56 / 56 / 56 / 56 | 1 / 1 / 1 / 1 | 56 / 58 / 59 / 59 |

两次故障均在同一 design 的 1,458 个 Instance 已 flush 后触发；探针先调用引擎再抛错。

- `first-child.log`：真实 pin_branches 的唯一一批，四表合计 232 行，Rect 成功后失败。
- `second-batch.log`：从 default_ipl 扩充出的合法 DEF 有 1,025 个 Pin，每个各有一个 Port、LayerShape 和 Rect。两轮完整的四表 flush 各 2,048 行，第二轮 Rect 成功后失败，尚余 4 行尾批。两次都由独立只读 DuckDB 进程重开失败库，34 表零行；另起正常产品进程写新路径，Ordered 导出吻合原生 DEF，34 表与 A 无差。

复现需保留清单中的构建、缓存及校验工具，使用全新的输出目录（不要覆盖现有门禁）。从仓库根运行：

```sh
python3 -B src/database/edadb/test/pin_batch/check.py --jobs 8 \
  --candidate-sha256 e02b41406448fd11d882aa2fc7876d44d65830ea2b884faf7736683e04478d42
```
