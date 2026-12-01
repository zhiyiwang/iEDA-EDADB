# DuckDB 嵌套快照：行、Shadow 和 iDB 的成本

问题不是“DuckDB 能多快执行 COUNT”，而是：**交付同一批完整字段和关系时，哪些工作是数据库读写，哪些是恢复或转换对象？** 生产代码、schema、约束、事务和默认读取 API 均未改；本实验显式选择 Ordered。

## 五个测量窗口

| 读 | 起点 → 终点 | 不在计时内 |
| --- | --- | --- |
| A 完整取列 | prepare，按根名字 PK 以 C collation 排序，执行，遍历全部结果，逐块 `DataChunk::Copy` 到自有输出缓冲 | 打开连接、写校验副本。不调用逐字段 ORM API，不构造 Shadow |
| B 完整 Shadow | 建立生产 OrderedCursor → 按同一 PK 顺序读完全部根及后代，保留其 Shadow，销毁游标 | 开库/建映射、最终按业务序交付、释放结果、将 Shadow 写回校验库 |
| C 最终 iDB | 在**完整设计**的生产读流程内计时 `readIdbInstance` / `readIdbNet`，含游标、Shadow、按 `_order_sd` 排序、关联对象与清理 | LEF、其他 root、读初始化、导出 DEF 和图断言 |

Instance 的 `iInstSD` 为 19 列；普通 Net 的 `iNetSD` 为 9 个标量加一个包含全部 7 条集合路径的 STRUCT。A 的 SELECT * 包含嵌套值，不是只推进游标。B、C 都消费相同库；C 在真实依赖已经建立时运行，三者是工作量对照，不是同一条调用栈的独占时间。

| 写 | 起点 → 终点 | 对照中固定了什么 |
| --- | --- | --- |
| D 预备列数据 → DataChunk | 从已有类型化列向量复制到新 chunk，`AppendDataChunk`、Flush、Close；计入 Appender 建立/销毁 | 输入预取和分批不计时；这是列数据已就绪时的参照，不是从真实 iDB 免费获得这些数据 |
| W 真实 iDB → Shadow → 数据库 | 从真实 DEF 构造好 iDB 后，直接调用未修改的 `writeIdbInstance` 和 `writeIdbNet`（含转换、绑定/编码、刷批和清理） | 两路线都在新文件建立同一套 15 张根表，只写相同的两个 family，Instance 在前；建表和数据共用一次事务，COMMIT、关库不在 family 时间内 |

D/W 按同一设计实际观测到的非空 Flush 批次执行；行序均为原 `_order_sd`。测批次的拦截器仅在独立诊断进程加载。D 不运行 ORM 反射和列名映射，也不声称复制已编码的向量等价于从对象中构造它们。D/W 差包含这些实现差异，不能全归为 Shadow 拷贝或当作可兑现的加速。

## 正确性和采样

- 每次 A、B、D、W 都提交、关闭文件，再由独立 SQL 进程验证 15 张表的建表 SQL；对两个目标表执行双向 `EXCEPT ALL` 比较完整行，含嵌套元素的顺序、NULL 和重复数。C 每次检查原生 DEF 字节摘要、原生引用轨迹和生产 iDB 图断言。这些验证均不计时。
- 两个真实输入：Sky130 GCD 的 `iPL_filler_result.def` 和 `iRT_result.def`（同一设计的两个阶段，不是容量放大）。每个输入预热 1 轮、正式 5 轮，五条路线轮换起点；cherry13，Xeon E5-2650 v3，绑定 CPU 2，DuckDB 1.5.6 连接设为 1 线程，不清页缓存，不覆盖 checkpoint 默认值。不同路线在新进程中运行；数据库内部缓存不保证逐页相同。
- 独立写诊断仅重跑 D：原批次 vs 最多 512 个根/批，交替先后顺序，每份输出再做双向全行核验。放大批次会同时减少非空 Flush、chunk 建立，以及 Instance 的 Appender 建立次数；不把收益归给其中单个函数。此实验**不实施生产 Net 的 1 MiB 逻辑字节上限，也不测峰值内存**，不能据此直接把生产阈值改成 512。
- 这组数不是新一轮完整 DEF / SQLite 比赛。宏观对照和持久化口径保留在[总报告 §15](../../../docs/performance/sky130-filler-results.md)。

## 复现与阅读顺序

从仓库根运行，`FREEZE` 指向里程碑干净构建的验收目录；其中的 `duckdb-roundtrip` 包含用 [verify_snapshot.py](../verify_snapshot.py) 生成的数据库及独立原生 DEF/对象图参照。生成文件放临时目录，不覆盖上一批：

```bash
TEST=src/database/edadb/test
REF=$TEST/all_nested/rw_reference
FREEZE=/tmp/ieda-nested-freeze.zUMVSvVZ
SDK=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
WORK=$(mktemp -d)
python3 "$TEST/ordered_paths/build_graph.py" "$FREEZE/full-duckdb" "$WORK/families" "$REF/families.cpp" &
g++-10 -std=c++17 -O3 -DNDEBUG -I"$SDK" "$REF/chunks.cpp" -L"$SDK" -Wl,-rpath,"$SDK" -lduckdb -o "$WORK/chunks" &
wait
python3 "$REF/run.py" --freeze "$FREEZE" --tools "$WORK" --work "$WORK/run" --out "$WORK/evidence" --rounds 5 --cpu 2
python3 "$REF/batches.py" --freeze "$FREEZE" --tools "$WORK" --work "$WORK/batches" --evidence "$WORK/evidence"
python3 "$REF/review.py" "$WORK/evidence"
```

1. 看[总报告](../../../docs/performance/sky130-filler-results.md)的结果，再看这里的 A/B/C 和 D/W 边界。
2. 看 [families.cpp](families.cpp) 的 B/W 与 [chunks.cpp](chunks.cpp) 的 A/D；C 直接复用里程碑已构建的 `graph`，不复制生产代码。
3. [run.py](run.py) 完成调度与内容核验；对 [evidence](evidence) 运行 `python3 review.py evidence` 即可从原始毫秒复算。差值和百分比先逐轮计算再取中位数，不使用预热样本。
