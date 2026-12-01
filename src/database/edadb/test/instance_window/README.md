# Instance 有界写入（Sky130 GCD）

读[总报告第 7 节](../../docs/performance/sky130-filler-results.md)，然后看 [writer](../../../manager/builder/def_builder/def_write_edadb.cpp#L395) 和 [EDADB 的 insertVector](../../core/include/edadb.h#L409)。writer 每次将最多 128 个 Instance 转成 Shadow，原来和现在始终只用一笔 design 事务，DuckDB Appender 不进入 adapter。SQLite 保留逐行执行语义，也用这组 Shadow；需独立验证，不能从 DuckDB 推算其收益。

**如何重跑。** 在 cherry13 的仓库根目录操作，使用新输出路径。前置条件是保留[上一批已校验的程序和构建归档](../core_nested/README.md)；对照程序、DuckDB CLI、Tcl、DEF/LEF 的指纹在该批 manifest 中。构建只重编生产 writer，替换私有归档成员并重新链接，不覆盖基线或原构建目录。

```bash
p=src/database/edadb/test/instance_window
duck=/tmp/my-instance-duck
lite=/tmp/my-instance-sqlite
python3 "$p/build.py" duckdb "$duck"
python3 "$p/build.py" sqlite "$lite"
python3 "$p/check.py" "$duck/iEDA" /tmp/my-instance-check --jobs 8
python3 "$p/sqlite_check.py" "$lite/iEDA" /tmp/my-sqlite-check
python3 src/database/edadb/test/run_adapter_fault.py "$lite/iEDA" /tmp/my-sqlite-fault
python3 "$p/time_pairs.py" timing "$duck/iEDA" /tmp/my-instance-pairs
python3 "$p/time_pairs.py" stages "$duck/iEDA" /tmp/my-instance-stages
python3 "$p/sqlite_check.py" "$lite/iEDA" /tmp/my-sqlite-pairs --time-writes
python3 "$p/control_counts.py" /tmp/my-instance-check /tmp/my-control-flushes
python3 "$p/sqlite_check.py" "$lite/iEDA" /tmp/my-sqlite-stages --stage-writes
```

缺少缓存对照库时给 `check.py` 加 `--fresh-control`。验收可并行；正式样本、阶段诊断和 SQLite 配对依次运行，不重叠。正式读写计整个 Tcl 命令，LEF 加载、写前 DEF 解析及读后导出校验不在时间内；RSS 是进程峰值，不是批缓冲区大小。后一项 SQLite 对照只测写，不测读取性能。
