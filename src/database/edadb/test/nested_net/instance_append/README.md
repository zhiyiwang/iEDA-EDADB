# Instance 批写：整库配对实验

问题：在普通 Net 已嵌套的同一个 DuckDB iEDA 程序中，只将 Instance 从逐行预编译 INSERT 换成 Appender，整次保存能省多少？[汇总与决策](../../../docs/performance/instance-appender-results.md)。

- **OFF/ON**：`IEDA_DUCKDB_INSTANCE_APPENDER=1` 才启用；不设或置 0 保持原 writer。与是否启用 Ordered 读取无关。SQLite 不编译这个分支。实验构建继承上轮普通 Net 的混合读写，两组共享同一个二进制；默认产品并未因此将普通 Net 改为嵌套。
- **数据与计时**：Sky130 GCD filler；轮换原生 DEF、SQLite 关系版、DuckDB OFF/ON。每个写命令从已加载的真实 iDB 写新文件，读取用新进程恢复并导出。计时沿用 Tcl 命令边界，不计 LEF 加载、验证导出或诊断；一轮预热，六轮正式，串行固定 CPU 2，DuckDB 单线程。非计时的逐字段核对用 SQL `EXCEPT ALL` 双向比较，NULL 和重复行也计入。
- **诊断**：另跑一轮预热、三轮正式的阶段计时；峰值 RSS 含先前加载 LEF 和输入的进程内存，不是 Appender 缓冲大小。调用次数在单独启动、加载探针的进程统计。另在同一 filler 上仅为一个 Instance 加可选 Halo/RouteHalo；再测重复 Instance 名称违反真实 PK 时的失败回滚。阶段计时、故障注入、纯文件对照都不混入正式计时。

从仓库根执行。下列已有构建目录可替换，普通 Net 实验的依赖及 `store.o`、SQL CLI 构建见[上级说明](../README.md)。需新输出目录、相同的 Release 构建/SDK；所有 DB 和大日志留在临时目录。

```bash
p=src/database/edadb/test/nested_net
w=$(mktemp -d /tmp/instance-appender.XXXXXXXX)
sdk=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
build=/tmp/edadb-sky130-duckdb-20261117/build
cli=/tmp/net-identity.WmD1Nx/duck-sql
python3 "$p/build_command.py" "$build" "$w/release" /tmp/net-first.hVmLU1vu/candidate/store.o --instance-appender
g++ -O3 -std=c++20 -I"$sdk" -fPIC -shared "$p/write_units/rebind_probe.cpp" -ldl -o "$w/probe.so"
python3 "$p/command_compare.py" "$w/release/iEDA" "$w/whole" "$cli" --instance-appender --rounds 6
python3 "$p/instance_append/diagnose.py" "$w/release/iEDA" "$w/probe.so" "$cli" "$w/diag"
python3 "$p/instance_append/summarize.py" "$w/whole/commands.tsv" "$w/diag/stages.tsv"
```

生产 adapter 已还原。`--instance-appender` 仅在临时混合构建中使用本目录冻结的 writer 和同名头文件，并从 core 的 `03b43ee` 提取头文件；仍需上述里程碑的 iEDA 源码、对象归档和 SDK。两份原型字节不变，`results/source.json` 中的生产路径和构建脚本 SHA 记录的是当时现场，不是当前部署位置。上级不带此参数的构建仅复现普通 Net 实验。
