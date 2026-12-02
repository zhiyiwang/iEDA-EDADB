# DuckDB 关系表批写：Ordered Scan 与嵌套快照之间的对照

配对标签：`milestone/ieda-edadb-duckdb-relational-appender-v1`，两仓分支：`perf/duckdb-relational-appender`，iEDA 固定 EDADB `116a805`。直接基于 Ordered Scan v1（iEDA `071d1e7fd` / EDADB `03b43ee`）；不改写嵌套版本的 Git 历史。

**只改写法，不改存法。** 旧 core 每行执行预编译 INSERT，新 core 对相同的表使用 Appender 批写。iEDA 只更新 core 指针；adapter 的读写源码、Ordered reader、41 张关系表、PK/FK、建表与 design 事务均不变。没有嵌套列，也没有关闭持久化。[core 实现入口](../../core/md/duckdb-relational-cpp-api-plan.md)

## 同批完整命令耗时

cherry13，Sky130 GCD filler（726,155 B），Release、CPU 2、DuckDB 单线程。每条路线热身一轮后交替串行测五轮；表为中位数，单位 ms。写入从已有 iDB 保存到新文件，包含建表和提交；读取恢复完整 iDB。LEF、写前原生解析、读后校验导出均在计时外。

| 路线 | 完整读 | 完整写 |
| --- | ---: | ---: |
| 原始 iEDA DEF 文本 | 72.459 | 8.539 |
| SQLite PK/FK，Ordered 读 | 126.603 | 450.903 |
| DuckDB PK/FK，Ordered 读，逐行 INSERT | 270.189 | 25,050.681 |
| DuckDB PK/FK，Ordered 读，Appender | 271.407 | 7,313.538 |

**五轮配对写加速中位数 3.414×**（每轮旧写时间除以新写时间）；读没有稳定变化。34,358 行从 34,358 次单行 INSERT 改为 6,962 次非空刷批，仍保存全部行。没有减少事务数；也没有超过同批 SQLite 写入。[原始样本](../../test/core_relational/results/20261130-7e35b3c1/formal/samples.tsv) · [逐轮比值](../../test/core_relational/results/20261130-7e35b3c1/formal/manifest.json) · [独立调用计数](../../test/core_relational/results/append-calls.json)

## 正确性和复核

- 冻结的是历史实测源码，不是从嵌套版关闭开关得到的结果。[构建清单](../../test/core_relational/results/20261130-7e35b3c1/build/build.json)记录全部生产头文件、源文件和实测二进制的 SHA-256。历史验收：41 表双向行差为零、真实重复键回滚后各表为空、15/15 DEF 导出逐字节一致。[逐表差异](../../test/core_relational/results/20261130-7e35b3c1/check/tables.tsv) · [回滚](../../test/core_relational/results/20261130-7e35b3c1/check/rollback.tsv) · [逐例回执](../../test/core_relational/results/20261130-7e35b3c1/cases/cases.tsv)
- 发布复核：core 的 `include/ src/ test/` 逐文件匹配历史验收清单，其中 67 个生产文件也与实测 iEDA 构建清单完全一致。独立 Release 构建通过 DuckDB Appender 契约/列映射（2/2）和 SQLite 插入/复用（2/2）。用指纹匹配的归档 iEDA 二进制重新写 filler，再用另一进程重开导出，与同轮原生 DEF 逐字节相同。上表沿用五轮历史实测，不拿单轮冒烟更新中位数。四路实验原始运行方法可从已有提交查阅：`git show 29fc39f93:src/database/edadb/test/core_relational/README.md`。
- 复跑单个 DuckDB 二进制：准备 Sky130 DEF/LEF 和本分支的 DuckDB Release 版 iEDA 后，从 iEDA 根目录执行下式。`run.sh` 分 cold/warm 两组；它适合本地往返验证，不等于上表的四路交替实验。

```bash
IEDA_BIN=/absolute/path/to/iEDA IEDA_EDADB_READ_MODE=ordered \
EDADB_BENCH_DUCKDB_THREADS=1 OUT_DIR="$(mktemp -d)" \
taskset -c 2 bash scripts/edadb/performance/run.sh scripts/design/sky130_gcd/result/iPL_filler_result.def
```
