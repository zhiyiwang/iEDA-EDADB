# 已编码 DEF：保存一个新文件的实测对照

同一份原生 iEDA `def_save` 的 Sky130 GCD filler 输出，**726,155 B**，SHA-256 `b2a8ade6f7e74f620491f56914a34d8fb89dd3efe957e4dc3ec4a42d50104c5e`。cherry13，Xeon E5-2650 v3，写入及验证进程固定逻辑 CPU 2，同一 `/tmp`（ext4，`/dev/sdb3`，不是 tmpfs）。

## 主批次：预编码字节写入新文件

2026-11-30（上海）收到无构建负载窗口的 GO 后，复用首次批次的 writer、库、输入及脚本（SHA-256 均一致），未重新编译。主批 17:57:47–17:57:54，随后单独执行原生同步诊断，17:59:27 结束。`/usr/bin/time` 记录两个驱动墙钟分别为 **6.48 s、93.15 s**（合计约 1 分 40 秒）；这包括预热、启动及校验，不是单次保存耗时。

| 写路径 | 中位数 ms | 正式轮 min–max ms | 关闭后主文件 B |
| --- | ---: | ---: | ---: |
| 独占创建、完整 write、close | 0.634 | 0.565–0.739 | 726,155 |
| 同上，文件 fsync → close → 父目录 fsync、close | 38.626 | 29.785–59.169 | 726,155 |
| SQLite，新库单事务、单 BLOB | 82.408 | 77.468–94.644 | 733,184 |
| DuckDB，新库单事务、单 BLOB | 196.028 | 182.724–216.818 | 1,323,008 |

只统计本批正式 8 轮；无剔除。含预热在内 **36/36** 个独立读回的长度和哈希正确。[主批原始样本](results/main/samples.tsv) · [主批环境与指纹](results/main/manifest.json)。

## 首次批次（与 LTO 构建重叠，仅作诊断）

下表仅统计 2026-11-30 17:43:26–17:43:35（上海）的首次批次。该窗口与整库正式计时错开，但据实验协调者确认，与 LTO 编译重叠。DuckDB 第 4 轮为 730.878 ms，保留原值；仅凭时间重叠无法判定离群原因。

| 写路径 | 中位数 ms | 正式轮 min–max ms | 关闭后主文件 B |
| --- | ---: | ---: | ---: |
| 独占创建、完整 write、close | 0.715 | 0.569–0.790 | 726,155 |
| 同上，文件 fsync → close → 父目录 fsync、close | 50.949 | 44.556–62.537 | 726,155 |
| SQLite，新库单事务、单 BLOB | 98.501 | 92.740–105.103 | 733,184 |
| DuckDB，新库单事务、单 BLOB | 249.988 | 223.129–730.878 | 1,323,008 |

首次批次 36/36 个读回通过，与构建重叠的原始记录未修改：[首次样本](results/samples.tsv) · [首次环境与指纹](results/manifest.json)。不与主批混算。

## 预编码实验口径与复现

每路线 1 轮预热 + 8 轮正式，轮换顺序，各路线在每个位置各出现两次（正式轮）。每次独立进程先把输入完整读入内存，再取单调时钟；不计进程启动、读源、校验或清理。普通文件使用 `O_CREAT|O_EXCL`，循环处理短写。数据库使用私有新目录下未占用的唯一路径，从开库到连接和库关闭，含配置、`BEGIN → CREATE TABLE → bind/INSERT → COMMIT`。配置沿用 [write_units](../write_units/README.md)：SQLite DELETE/FULL、FK ON；DuckDB 1.5.6 默认开库、连接后 `SET threads=1`，不改 checkpoint 或同步策略，不另加 POSIX fsync。每个 writer 退出后新起 verifier：文件按字节读；SQLite 只读重开检查唯一一行 BLOB；DuckDB 独立 SQL 进程查询唯一一行的类型、`octet_length` 和 `sha256`。

**边界。** close 仅表示内核接受并关闭文件，不承诺掉电留存；fsync 路径显式同步文件内容和新目录项，不是断电试验。数据库时间也含建库、DDL、绑定及引擎关闭，不能拆算成纯刷盘时间。主文件大小不等于设备写入量；单机单输入、热缓存、未独占设备。这不是从 iDB 遍历/编码/恢复的完整 ORM，也不是任意实现的理论下界。**整库仍用同批原生 `def_save` 作写分母**；[既有整库样本](../first-write/commands.tsv) 的中位数为 8.516 ms，本批不重测、不替换，也不跨批配对。

**复现**（仓库根目录，Linux；先确认无并发构建、无整库正式计时）：

```bash
p=src/database/edadb/test/nested_net/save_floor
sdk=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
w=$(mktemp -d /tmp/save-floor.XXXXXXXX)
g++ -O3 -DNDEBUG -std=c++20 -I"$sdk" "$p/save.cpp" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -lsqlite3 -o "$w/save"
cli=/tmp/net-identity.WmD1Nx/duck-sql
# 若上述 CLI 已清理，用相同 SDK 构建：
# cli="$w/duck-sql"; g++ -O2 -std=c++17 -I"$sdk" "$p/../../net_identity/duck_sql.cpp" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -o "$cli"
input=/tmp/net-first.hVmLU1vu/whole/4-native-native.def
python3 "$p/run.py" "$w/save" "$cli" "$input" "$w/matrix"   # 仅预检，不创建样本
python3 "$p/run.py" "$w/save" "$cli" "$input" "$w/matrix" --window-confirmed
```

若输入临时文件已清理，可按[上级 README](../README.md) 重新导出原生 DEF；预检强制比对长度及 SHA-256。新一轮原始数据在 `$w/matrix`，不会覆盖本目录归档。

## 附加诊断：原生 def_save 后立即同步

仅在 GO 后、与其他样本串行执行：`python3 -B "$p/native_sync.py" "$w/native-sync" --window-confirmed`。使用既有原生二进制、同一输入、CPU 2 和新目录，每轮一个新进程和新输出。LEF、DEF 加载及同步助手启动握手均在计时前完成。每个原生进程退出后，由驱动独立检查输出长度和 SHA-256。

| 同一行的三个读数 | 中位数 ms | 正式轮 min–max ms | 边界 |
| --- | ---: | ---: | --- |
| `def_save_us` | 9.0315 | 8.905–109.307 | Tcl 调用原生 `def_save` 前 → 命令返回 |
| `posix_sync_ns` | 37.940 | 30.317–53.336 | 助手收到请求 → 重新打开刚保存的 DEF、fsync、close → 打开父目录、fsync、close；不含进程启动或 IPC |
| `save_to_sync_ack_us` | **49.527** | 41.916–166.456 | 同一次 Tcl 调用前 → 收到助手成功应答；直接计时，包含两段间的 IPC 和调度，不含进程退出或读回校验 |

**9/9** 个 DEF 的长度和 SHA-256 正确。轮 0 为预热，统计轮 1–8；保留第 6 轮（原生保存 109.307 ms、至应答 166.456 ms），原因未定位。三列分别统计，不相加，不与预编码样本合并；结果并非断电验证，也不替换原生正式分母。[逐轮同文件读数](results/native-sync/native-sync.tsv) · [诊断环境与指纹](results/native-sync/manifest.json)。
