# SB12：DuckDB 流式读取与字符串复制

**只测独立 C++ 程序重放 [34 条 SELECT](../results/sb12-layers/paired/sql/1-duckdb.sql)**。每条查完再执行下一条；从第一条 `Prepare` 到最后一条结果处理完，含执行、取块和取列，不含开库、Shadow 和 iDB。复用同一份只读关系库，不是[整库报告](../superblue12-layers.md#sec-2-5)每轮新建的库。

cherry13，CPU 2，DuckDB 1.5.6 单线程，GCC 10 `-O3`。两批分别交替运行，每次一个新进程，不主动清缓存。耗时取中位数；降幅先按同轮 `1 − 候选耗时 / 本批基线耗时` 计算，再取中位数。**不跨批计算收益。**

| [第一批：取结果](../results/sb12-layers/streaming/fetch.tsv) | 耗时 | 相对 vector 降幅 | 更快轮数 |
|:---|---:|---:|---:|
| vector：物化结果，Fetch + 统一向量视图 | 4.374 s | 基线 | — |
| flat：物化结果，Fetch + 平坦列直读 | 4.406 s | −0.94% | 0/5 |
| scan_copy：扫描物化结果，禁止零复制 | 4.365 s | 0.18% | 3/5 |
| scan_allow：扫描物化结果，允许零复制 | 4.200 s | 3.95% | 5/5 |
| stream：流式结果，Fetch + 统一向量视图 | 3.926 s | **10.20%** | 5/5 |

[第一批](compare.cpp)都用 `GetString()`。**流式最快，但不能直接替换 [EDADB 的物化查询](../../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L230)**。[交错测试](interleave.cpp)在同一连接先读第 31 条查询的首块，再读完第 32 条子查询。恢复父查询时，[流式版本报错](../results/sb12-layers/streaming/interleave.txt)，只读了 2,048 条 Net；物化和 scan_allow 均读完 1,293,413 条。

| [第二批：流式取列](../results/sb12-layers/streaming/stream.tsv) | 耗时 | 相对 stream 降幅 | 更快轮数 |
|:---|---:|---:|---:|
| stream：Fetch + GetString | 3.923 s | 基线 | — |
| raw：FetchRaw + GetString | 3.923 s | 0.01% | 3/6 |
| view：Fetch + string_view | 3.632 s | **7.39%** | 6/6 |
| rawview：FetchRaw + string_view | 3.634 s | 7.38% | 6/6 |

[第二批](stream.cpp)的收益来自避免临时字符串复制，不是换用 `FetchRaw()`。性能版只消费指针和长度，不遍历文本字节；跨块保留文本仍需保证其生命周期。`post_execute_s` 包含流式执行推迟到取块时才做的工作，不是纯接口耗时。

## 核验与复现

每种方式先单独运行一次 `verify`，核对 7,485,660 行、56,551,710 个值和内容摘要。性能版定义 `SB12_DB_PERF`，核对行数、字段数、NULL 数和字符串总字节数，不算内容摘要；其 `digest` 列是初始值，不能用于校验。

从仓库根目录复算归档结果，无需数据库：

```bash
bench=src/database/edadb/test/core_relational
python3 -B "$bench/sb12_streaming/summarize.py"
```

重跑需使用 [SB12 关系库](../physical_roundtrip.sh) 输出的 `duckdb.db`、DuckDB 1.5.6 的头文件和动态库、SQLite 开发包、g++-10。两份 C++ 源码保留实验原件，只通过[脚本](run.sh)传入 DuckDB 参数。下例生成新目录，不覆盖归档。重新生成的数据库不保证文件哈希相同，需通过上述内容校验。

```bash
export DUCKDB_SDK="$HOME/cs/db/duckdb/sources/v1.5.6"
work=$(mktemp -d)
bash "$bench/sb12_streaming/run.sh" /path/to/duckdb.db "$work/replay"
```

[原实验输入指纹](../results/sb12-layers/streaming/inputs.sha256)按文件名记录。重跑输出包含本次输入指纹、两组 TSV 和交错测试记录。
