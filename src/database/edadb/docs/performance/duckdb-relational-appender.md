# DuckDB 关系表批写：Ordered Scan 与嵌套快照之间的对照

两仓分支：`perf/duckdb-relational-appender`。本次配对标签：`milestone/ieda-edadb-duckdb-relational-appender-v2`（core `95e5083`，多个根对象共用写入批次＋DuckDB 标量单次取值）。下表是 **v1 历史基线**：`milestone/ieda-edadb-duckdb-relational-appender-v1`（iEDA `8349924ff` / core `116a805`），直接基于 Ordered Scan v1（iEDA `071d1e7fd` / core `03b43ee`）。

**v1 只改写法，不改存法。** 旧 core 每行执行预编译 INSERT，v1 对相同的表使用 Appender 批写。iEDA 在 v1 只更新 core 指针；v2 还修改 adapter 批写入口。两版均保留 41 张关系表、PK/FK、建表与 design 事务。没有嵌套列，也没有关闭持久化。[core 实现入口](../../core/md/duckdb-relational-cpp-api-plan.md)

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

## v2：让一次 Appender 刷批覆盖多个根对象

10 MB、100 MB 单设计的横向比较见[按规模列出的四路读写实测](../../test/core_relational/results/family-batch/scale/results.md)；1 GB 按要求停止，不作估算。

**对照的是两种 Appender，不是逐行 INSERT 对 Appender。** 冻结版调用一次 `insert(&shadow)` 就结束一个批次。一个只有一行的 Instance 也要单独刷；一个有多张子表的 Net 还会触发多次刷批。新版用 [`insertGenerated`](../../core/include/edadb.h) 接受一个根对象集合，每次只转换一个 Shadow，多个根的行共用 core [原有的有界批次](../../core/include/edadb/backend/duckdb/DbTableOpInsert4Duckdb.h)。父表仍先于子表刷出；这是批次边界的改变，不是把更多工作推到事务返回之后。SQLite 沿用逐根插入。

- [iEDA 写入口](../../../manager/builder/def_builder/def_write_edadb.cpp)：Instance、Pin、Net 保留原位置字段；SpecialNet 保留原转换参数。规模较小的其他类沿用原路径。读仍是 Ordered，schema、PK/FK、事务数不变。
- filler 写入同样的 41 张关系表、34,358 行，[旧版](../../test/core_relational/results/append-calls.json)与[新版](../../test/core_relational/results/family-batch/counts.json)非空刷批为 **6,962 → 111 次**。DuckDB [`FlushInternal` 源码](https://github.com/duckdb/duckdb/blob/v1.5.6/src/main/appender.cpp#L569-L581)说明 flush 会提交一批数据给 INSERT 执行，不等于事务 COMMIT。因此此改动能摊薄每批执行成本，不会消除列编码、PK/FK 检查和持久化。
- [正确性回执](../../test/core_relational/results/family-batch/correctness.json)：15/15 例新进程重开导出与原生 DEF 逐字节相同；filler 的表定义相同，41 张表逐表双向 `EXCEPT ALL` 均为空。重复键触发的三轮失败均返回错误，重开后没有部分写入；另用[失败后重试脚本](../../test/core_relational/failure_retry.tcl)验证同进程可以重新保存。失败时只关闭本次打开的 DuckDB 文件连接，不关闭借用的连接或内存库。
- 复测：运行 [compare_family.py](../../test/core_relational/compare_family.py)，传入 `--native` 原生、`--sqlite`、`--before` 冻结版、`--after` 新版四个二进制，以及 `--input DEF --out 新目录 --cpu 12 --warmups 1 --rounds 5`。各路线轮换顺序，独立进程、独立新库、热文件缓存；每轮的导出都与本轮原生 DEF 对照。读写为 Tcl 命令墙钟，建表和提交在写命令内，命令后的关库不在内。cherry13 同机有其他磁盘负载，本批与上表分开报告。

### 完整设计：读和写分别花了多久？

单位 **ms**。filler 为 Sky130 GCD 放置结果，726,155 字节，预热 1 轮、正式 5 轮取中位数；10 MB 为真实 routed 输入放大 16 倍生成的**一个合成设计**，10,229,331 字节，只做 1 轮四路对照，不作为稳定加速比。数据库读均为 Ordered，DuckDB 1 线程。[filler 样本](../../test/core_relational/results/family-batch/filler.tsv) · [10 MB 样本](../../test/core_relational/results/family-batch/10mb.tsv) · [二进制和输入指纹](../../test/core_relational/results/family-batch/filler.json) · [10 MB 指纹](../../test/core_relational/results/family-batch/10mb.json) · [源码和定向测试清单](../../test/core_relational/results/family-batch/source.json)

| 实现 | filler 读 | filler 写 | 10 MB 读 | 10 MB 写 |
| --- | ---: | ---: | ---: | ---: |
| 原生 iEDA DEF 文本 | 74.256 | 8.457 | 1,119.929 | 257.455 |
| SQLite PK/FK | 125.932 | 398.475 | 1,994.388 | 3,032.875 |
| DuckDB PK/FK，原 Appender | 268.517 | 7,197.441 | 2,680.743 | 85,537.495 |
| DuckDB PK/FK，多个对象共用批次 | 270.885 | 891.646 | 2,672.611 | 6,337.247 |

- filler：按上表写中位数计算 **8.07×**，耗时下降 **87.61%**；逐轮先求旧/新再取中位数为 **8.01×**，5/5 轮更快。10 MB 单轮写 **13.50×**，耗时下降 **92.59%**。读取没有一致方向的变化。
- **仍未超过 SQLite 或文本。** 新 DuckDB 写耗时是 SQLite 的 **2.24× / 2.09×**、原生文本的 **105.43× / 24.61×**（filler / 10 MB）。这些是完整写命令比，不是纯 INSERT 或等持久性保证的比较。

### 加速发生在哪里？

filler 另跑 1 轮，启用 `EDADB_STAGE_TIMING=1`，不与正式五轮合并。单位 ms；建表含 schema 提交，数据写入从 `write` 阶段扣除 design BEGIN 和 COMMIT，包含 Shadow 转换、插入、刷批和清理。[原始阶段时间](../../test/core_relational/results/family-batch/stages.tsv)

| DuckDB 阶段 | 原 Appender | 多个对象共用批次 |
| --- | ---: | ---: |
| 写：开库与初始化 | 66.750 | 63.908 |
| 写：建表、建索引及 schema 提交 | 50.462 | 51.045 |
| 写：design BEGIN | 0.181 | 0.182 |
| 写：数据写入，不含事务边界 | 6,582.984 | 267.816 |
| 写：design COMMIT | 624.342 | 640.295 |
| 读：初始化 | 48.460 | 48.487 |
| 读：查询和 iDB 恢复 | 216.573 | 215.853 |

数据写入减少约 **6.32 秒**：其中 Instance 从 3,105.029 降至 13.086 ms，Net 从 3,262.745 降至 220.025 ms（均为数据写入的子项，不再相加）。COMMIT 没有随刷批次数下降；在这一次诊断中占新版 adapter 写命令的 **62.6%**。下一步应单独测提交内部的处理和同步等待，而不是假定继续放大批次就能超过 SQLite。

### 100 MB：为什么多个对象共用批次后仍慢于 SQLite？

同一 100,396,389 字节 routed 合成设计、冻结的 SQLite 与新 DuckDB 二进制、CPU 12、Ordered 读。打开阶段计时后各跑一轮，每次用新文件保存，并在新进程恢复，导出与原生 DEF 指纹一致。下表为 **adapter 阶段墙钟秒数**，不是正式 Tcl 计时的重复样本。[阶段原始数据](../../test/core_relational/results/family-batch/scale/diagnostic-100mb.tsv)

| 阶段 | SQLite PK/FK | DuckDB PK/FK 多个对象共用批次 | DuckDB 多用 |
| --- | ---: | ---: | ---: |
| 写：初始化及建表（含 schema 提交） | 0.09 | 0.13 | 0.04 |
| 写：转换、插入、刷批及清理（不含 design BEGIN/COMMIT） | 23.89 | 40.49 | 16.60 |
| 写：design COMMIT | 2.65 | 13.76 | 11.11 |
| **完整写过程** | **26.63** | **54.38** | **27.75** |
| 读：查询并恢复 iDB，不含初始化 | 20.61 | 25.89 | 5.28 |
| **完整读过程** | **20.61** | **25.94** | **5.33** |

- **写差额约 60% 在数据写入、40% 在提交。** 普通 Net 写本身为 21.64 / 38.36 秒（SQLite / DuckDB），差 16.72 秒，已解释几乎全部数据写入差额；Instance 反而是 DuckDB 快 0.19 秒。Net 是数据写入的子项，不重复相加。
- **为什么 Appender 仍贵？** 当前限额按全部父子表合计的物理行数计算，达到限额就分别刷出活跃的表，并非每张表攒满一个批次。独立 DuckDB 探针单轮计得 14,119 次 `FlushInternal`，合计 34.84 秒墙钟、34.82 秒调用线程 CPU。这个函数构造并执行批 INSERT，不是磁盘同步。[DuckDB 1.5.6 源码](https://github.com/duckdb/duckdb/blob/v1.5.6/src/main/appender.cpp#L569-L581)；这些秒数包含真正的数据插入和约束处理，不是都能靠减少调用省掉。
- **COMMIT 也不等于等盘。** 同一探针轮 design COMMIT 15.75 秒、调用线程 CPU 12.64 秒，其中该线程 3 次 `fsync/fdatasync` 墙钟共 3.17 秒；checkpoint 6.21 秒为提交内的嵌套区间，不能再与同步耗时相加。[探针原始计数](../../test/core_relational/results/family-batch/scale/duckdb-probe-100mb.tsv)。探针轮单独验证 DEF，没有拿其时间与 SQLite 的另一轮直接相减。
- **读差额约 77% 在普通 Net 恢复**（16.76 / 20.87 秒，差 4.11 秒）。两边都走 Ordered；该批 DuckDB 对非空标量先判空再取列，两步都会取同一 DataChunk 单元。这 4.11 秒还包含 SQL 扫描和对象组装，不能全算作重复取值。

### 100 MB 完整读：每个标量只取一次

只改 DuckDB core 的标量解码：从同一个 `DataChunk` 单元取一次值，用它判 NULL 和赋值；不改 SQL、Ordered 游标、顺序字段或 adapter。在 cherry13 上新旧 Release 程序读同一个库，CPU 12、DuckDB 单线程、热缓存，各预热一次，交替运行三轮；只计完整 Tcl `edadb_read`，不计 LEF 或导出校验。

| 读取方式 | 第 1 轮 (s) | 第 2 轮 (s) | 第 3 轮 (s) | 中位数 (s) |
| --- | ---: | ---: | ---: | ---: |
| 先取值判空、再取值赋值 | 27.040 | 26.873 | 26.705 | 26.873 |
| 同一个值判空并赋值 | 25.066 | 24.792 | 25.487 | 25.066 |

中位数减少 **1.806 s（6.72%）**，是完整读取收益，不是 Net 独占时间。每次导出与同输入的原生规范 DEF 指纹一致；另用反序子表、多矩形用例核对原生 DEF、Pin 反向引用和虚拟点顺序。[原始微秒 TSV](../../test/core_relational/results/family-batch/read-100mb.tsv) 的第 0 轮为预热，不参与统计。

**复现单变量对照：** 在两个独立检出中使用相同 v2 源码、Release 配置、DuckDB 1.5.6。对照组仅将 core 的 `include/edadb/backend/duckdb/{DbStatement4Duckdb.h,DbTableOpSelect4Duckdb.h}` 换回 `116a805` 内容，再编译 iEDA；不要使用整个 v1 程序代替。使用[规模清单](../../test/core_relational/results/family-batch/scale/manifest.json)中的 100,396,389 字节 DEF，用同一 writer 建一个关系库；以同输入走原生 DEF 读写生成规范 DEF。然后运行：

```bash
bash src/database/edadb/test/core_relational/repeat_ordered_read.sh \
  "$BEFORE_BIN" "$AFTER_BIN" "$INPUT_DEF" "$DB" "$NATIVE_DEF" 12 "$NEW_OUT"
```

历史读对照的 SHA-256：旧 reader `e18c7614f2b1859a4a3bd9b9aa2232c7f2f8a2e44981e5a9a8eadd9f70edc90b`、新 reader `6c74788534e76a6a9fff65dbb708bc6b266a99e23337f5f88c9e56c6516fb2f5`、共用 DB `615f4b79cf7393b28c4f8918b5d6b7d462932790561773081d296f52257cc932`。历史[写实验源码清单](../../test/core_relational/results/family-batch/source.json)早于命名、注释及单次取值修改；保留原值，不用它标识最终源码或发布复测。

需要重新生成输入时，从 iEDA 提交 `66cda16b3` 的 `src/database/edadb/test/all_nested/commit_replay/` 取 `gb_fixture.py` 和同目录的 `scale_routed.py`，执行 `python3 gb_fixture.py iRT_result.def gcd-100mb.def 100000000`，用清单中的输入 SHA-256 验证；不需要编译嵌套后端。

### 10 MB 写：先验证哪些表值得延迟刷出

在原写程序记录普通 Net 各物理表的 `EndRow` 顺序和实际非空 `FlushInternal`。同一条轨迹共 **481,712 行**（不含其他 root family）；按生成库的真实 FK 自父到子重放。原策略逐表复算与实测一致。下表除第一行外都是**重放次数预测，不是写入时间**。

| 总缓冲行上限 | 满时刷哪些表（结束时均刷完） | Net 及其后代表合计非空刷批次数 |
| ---: | --- | ---: |
| 2,048 | 全部（现状） | 1,450 |
| 2,048 | 只选行最多的表，先刷必需父表 | 1,636 |
| 2,048 | 一并刷积满 256 行的表及所需父表，不足则选最多的 | 1,361 |
| 4,096 | 全部，父表先于子表 | 733 |

只选最大表并不划算：ViaRef 从 236 降至 94 次，但 Net 从 236 增至 431 次，Wire、Segment 也各从 236 增至 385 次。**下一步先只试显式事务总行数上限 2,048 → 4,096**，不改遍历、刷表顺序、约束、事务、无事务路径或 iEDA。用 10 MB、100 MB 同机配对测完整写、数据写、COMMIT、峰值 RSS，另验重开和一次已刷出后的失败回滚；次数下降不代表时间同比下降。若不能增加缓冲，再考虑同上限的选择性刷表。行数不是字节上限。

### v2 发布验收（不计性能）

- cherry13，2026-12-03：从最终 core 源码在独立 Release 目录构建并运行定向 CTest，SQLite 6/6，DuckDB 11/11。两套 iEDA 重编 core、映射初始化和 DEF adapter 的读写编译单元，用各自既有的 Release 依赖重新链接。
- 同一组 15 个 Sky130 fixture，各后端单独写库、新进程 Ordered 读取；SQLite 15/15、DuckDB 15/15 导出与同输入的原生 DEF **逐字节相同**。SQLite 注入插入失败；DuckDB 在新库写入时触发真实重复主键。两者均验证回滚后保留 schema、41 张设计表全空。DuckDB 另测“拒绝覆盖已有文件 → 同进程另存新文件 → 重开校验”；这不是在同进程里重新插入重复键。
- [最终验收回执](../../test/core_relational/results/family-batch/v2-verification.json)记录二进制、最终源码指纹及每个用例结果。复跑用 [verify_release.py](../../test/core_relational/verify_release.py)（`--sqlite --duckdb --duck-sql --fixtures --out`），另以 SQLite 程序运行 [run_adapter_fault.py](../../test/run_adapter_fault.py)。15 个输入可用 iEDA `29fc39f93` 的 `src/database/edadb/test/core_relational/fixtures.sh` 生成。`duck-sql` 从 `src/database/edadb/test/net_identity/duck_sql.cpp` 链接同版 DuckDB SDK。
