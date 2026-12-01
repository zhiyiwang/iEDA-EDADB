# DuckDB 写入慢因：三个隔离测试

[结论与计时边界](../../../docs/performance/duckdb-write-diagnosis.md)；本目录只做诊断，既不修改两个后端的生产实现，也不覆盖已验收的样本。需要 Linux x86-64、DuckDB C++ 1.5.6、SQLite 开发库，以及同一 Sky130 filler 的已验收快照与整库二进制。

```bash
p=src/database/edadb/test/nested_net/write_units
sdk=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
w=$(mktemp -d /tmp/net-unit.XXXXXXXX)
seed=/tmp/net-first.hVmLU1vu  # 或按上级 README 复现首次写入实验
net="$seed/formal/iPL_filler_result/8-nested-single.db"
design="$seed/whole/3-hybrid.db"
hybrid="$seed/hybrid/iEDA"
g++ -O3 -DNDEBUG -std=c++20 -I"$sdk" -I"$p/../frozen-codec" "$p/write_unit.cpp" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -lsqlite3 -o "$w/unit"
g++ -O3 -std=c++20 -I"$sdk" "$p/family_unit.cpp" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -o "$w/family"
g++ -O3 -std=c++20 -I"$sdk" -fPIC -shared "$p/rebind_probe.cpp" -ldl -o "$w/probe.so"
python3 "$p/whole.py" "$hybrid" "$w/whole"
python3 "$p/units.py" "$w/unit" "$net" "$design" "$w/units"
python3 "$p/families.py" "$w/family" "$w/probe.so" "$design" "$hybrid" "$w/families"
python3 "$p/summarize.py" "$p/results"
```

- **整库**：`whole.py` 校验既有二进制、输入和 Tcl 指纹，在新文件运行真实写命令。保存全部 15 个 root 耗时，最后一轮独立读回对照原生 DEF。`non_net_roots` 是小计，不可再与其中的 root 相加。
- **存储单元**：`write_unit.cpp` 直接复用既有 writer 内部写函数；种子文件和 Net 对象在计时前加载。分别测试 0/1/677 个真实 Net：SQLite 原两事务与单事务、DuckDB 单事务与构造时一线程；内存测试只保留同事务数的两条路线。另有同表同值的 Instance 文件写入。读回和验证不计时，SQLite 内存库不能关闭后重开，在关闭前验。SQLite 磁盘用 DELETE/FULL/FK ON，没有关闭同步。
- **参数单元**：`family_unit.cpp` 从 catalog 取 Instance 或 SpecialNet 完整关系 schema，复制真实行，按父表到子表测试；目标为内存库。五种写法分别隔离参数类型及逐行执行。rebind 探针只在**另起进程的计数诊断**加载（符号限定本机 DuckDB 1.5.6 ABI）；分别统计外部 INSERT Execute 与引擎内部 RebindPreparedStatement，不将挂探针后的时间作为结果。
- **证据**：`results/whole.tsv`、`units.tsv`、`families.tsv` 含预热行（round 0），`summary.tsv` 排除预热。`counters.tsv` 是计数而非时间；`physical.json` 为最终磁盘样本与两个关系库及产品库的逐值/重数比较。`*-empty.trace` 仅为额外空库系统调用验证，不混入样本。种子、编译产物和代码 SHA 见两个单元 manifest。
