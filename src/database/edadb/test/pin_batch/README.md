# Pin：关系表批写与 design COMMIT 归因

先看[总报告的结论](../../docs/performance/sky130-filler-results.md#pin-batch)和[相对 A 的完整生产代码差异](results/production.diff)。A 是已验收的 Net 批写程序，B 只让**关系型 Pin** 的逐根生成共用一个已存在的 DuckDB AppendBatch。两边都保留普通 Net 嵌套、Instance 窗口、原生 PK/FK 和同一笔 design 事务。没有把 Pin 改成嵌套列。SQLite 的 backend 仍逐根执行。

在 cherry13 仓库根运行，需保留[上一轮的构建输入和验收缓存](../net_window/README.md)，输出使用不存在的目录：

```bash
p=src/database/edadb/test/pin_batch
python3 -B "$p/build.py"
python3 -B "$p/check.py" --candidate-sha256 "$(sha256sum /tmp/pin-batch-duck-v1/iEDA | cut -d' ' -f1)"
python3 -B "$p/pairs.py" timing /tmp/pin-batch-formal-v1
python3 -B "$p/pairs.py" stages /tmp/pin-batch-stages-v1
```

正式读写串行、固定 CPU 2，未加载探针；每个样本写新库，新进程读回后核验原生 DEF 摘要。阶段诊断与正式时间分开。另用 [commit_run.py](commit_run.py) 对原产品 SQL 调用独立观测，不能把 COMMIT 全段或 fsync 全段都解释成磁盘等待。SQLite 另跑 [41 表对照](../instance_window/sqlite_check.py) 和[同进程回滚重试](../run_adapter_fault.py)；这里不把 SQLite 当作 DuckDB 改动的 A/B 分母。
