# DuckDB 普通 Net：从逐根 flush 到多根共用 DataChunk

先读[总报告第 8 节](../../docs/performance/sky130-filler-results.md#net-window)，再看 [Net writer](../../../manager/builder/def_builder/def_write_edadb.cpp#L760) → [逐个生成 Shadow](../../core/include/edadb.h#L381) → [DuckDB 编码、刷批及失败路径](../../core/include/edadb/backend/duckdb/DbTableOpInsert4Duckdb.h#L172)。这是**同一种嵌套格式的两种写法**，不是关系表与嵌套表的比较。

- A 是[已验收的 Instance 128 行窗口版](../instance_window/README.md)：普通 Net 每行 flush。B 保持相同的 Instance 写法、34 表、完整 design 事务和 Ordered reader。两边均限制 DuckDB 一线程。
- B 的 adapter 告诉 core 有多少个 Net、如何按原序填充第 i 个 Shadow；没有 DuckDB 类型、批大小或手动 flush。core 同步编码到列向量，随后释放这一根 Shadow。事务内有 64 根或已编码逻辑数据达到 1 MiB 就 flush，正常返回前刷完尾批。阈值在一根完整后检查；不是硬 RSS 上限，单个合法超大 Net 不拆分。单根插入仍同步可见；调用显式批写不能依赖未刷批的行在中途可见。SQLite 继续复用同一个逐根插入操作器。
- 只有所有权属于 Net 的子集合被内联；对已有对象的引用仍是标识。此次**没有改布局、对象恢复、数据库提交次数或持久性配置**，也未实现局部 UPDATE。

**在 cherry13 上复现。** 从仓库根运行；需要保留上一轮已记录指纹的 Release 构建输入、两个 Instance 窗口对照程序、DuckDB CLI、原生导出 oracle 及 fixture。构建脚本重编所有包含 core 头的生产翻译单元，私有链接，不覆盖对照。输出目录必须不存在；若已有验收产物，可跳过该步。

```bash
p=src/database/edadb/test/net_window
duck=/tmp/net-window-duck-v2/iEDA
lite=/tmp/net-window-sqlite-v2/iEDA
python3 "$p/build.py" both
digest=$(sha256sum "$duck" | cut -d' ' -f1)
python3 "$p/check.py" "$duck" /tmp/net-window-check-v1 --candidate-sha256 "$digest" --jobs 8
python3 src/database/edadb/test/instance_window/sqlite_check.py "$lite" /tmp/net-window-sqlite-check-v2
python3 src/database/edadb/test/run_adapter_fault.py "$lite" /tmp/net-window-sqlite-fault-v2
python3 "$p/conversion_fixture.py" /tmp/net-window-sqlite-v2/build.json /tmp/net-window-conversion-bin
python3 src/database/edadb/test/run_adapter_fault.py /tmp/net-window-conversion-bin/iEDA /tmp/net-window-conversion-check --conversion-fault
python3 "$p/time_pairs.py" timing "$duck" /tmp/net-window-formal-v1
python3 "$p/time_pairs.py" stages "$duck" /tmp/net-window-stages-v1
```

**怎么读证据。** `results/formal/samples.tsv` 是完整命令（毫秒）和整个进程的峰值 RSS（KiB）；每个设计先预热 1 对，再交替串行跑 6 对。读使用各自刚写的库，由新进程恢复 iDB；在计时外验证导出摘要。配对加速比取六个「A/B」的中位数，不是两列中位数相除。`results/stages/stages.tsv` 是另开的 filler 阶段计时。`results/duckdb-check.json` 是独立正确性运行：实际引擎 flush、双向行差、原生 DEF、活对象引用和跨批回滚；探针不进入正式时间。SQLite 的物理表、外键、导出和回滚另验，不从 DuckDB 推断。

单看批写的边界，不必运行整个 iEDA：运行 core 的 [DbDuckdbNestedRoot](../../core/test/duckdb/DbDuckdbNestedRoot.cpp#L236)。[Release 构建与 CTest 命令](results/core-release-command.txt)及[带泄漏检测的 Debug 命令](results/core-sanitizer-command.txt)分别对应 [Release 日志](results/core-release.ctest)与[内存检查日志](results/core-sanitizer.ctest)。DuckDB 共享库未插桩。SQLite 转换失败使用专门的测试 writer；普通生产程序不会把第二个 Net 变成空指针，不能直接用它运行 `--conversion-fault`。
