# 不动文件格式的下一步：在 open 时兑现已经请求的线程数

**选早配线程，不改变默认并行度。** 已接受的 Pin 版 DuckDB 执行完整读/写时，单线程是调用方明确指定的；但 `DbManagerImpl::connect` 先以默认配置构造 DuckDB，随后 adapter 才执行 `SET threads = 1` 并查实际设置。在这台 40 逻辑核主机上，即使 taskset 单核，实测每次 open 同步发起 **39 次成功的 pthread_create**，紧接着这个 SET 在调用线程上完成 **39 次 pthread_join**。下一次查询才是产品配置检查，尚未执行任何设计对象读写。不是断言引擎打开文件期间这些线程没有运行。

**最小改法：** 把显式单线程请求作为打开数据库的可选参数，从 adapter 传给 DuckDB，在已有的同一个 `DBConfig` 里设置 `options.maximum_threads = 1`；保留现有 SET、配置检查及错误传播。无请求时保持默认行为，别把 core 默认线程改成 1；若同时请求 block size，两个设置合并而不是互相覆盖。SQLite、DDL、事务、checkpoint、Ordered/Lookup 的 SQL 和 iDB 恢复不动。源入口：`core/include/edadb/backend/duckdb/DbManager4Duckdb.h` 的 `connect`、`idb/edadb_idb_init.cpp` 的 `configureBenchmarkConnection` / `initReadDb` / `initWriteDb`。本次只做了测试级外部原型，**没有改生产代码**。

## 已有热点和实测

Pin 版已有 [filler 三次 stage](../pin_batch/results/stages/stages.tsv) 中位数：读 init **47.94 ms**、Instance **40.25**、Net **34.93**、SpecialNet **19.45**，读阶段总命令 **169.55 ms**。写 init **62.68 ms**（不含 create）、建表语句 **18.89**、Instance **40.85**、Net **40.78**、SpecialNet **18.73**、Pin **8.41**；design commit **362.94 ms** 独立，不算进候选收益。不能将建表阶段、建表提交和 init 重复相加。曾经很贵的 Pin 已不是非提交第一热点。

冻结已验收 Pin 二进制 `e02b41406448fd11d882aa2fc7876d44d65830ea2b884faf7736683e04478d42`（父仓 `071d1e7fd` / core `03b43ee` 加工作区修改），不是并行研发中的小块文件候选。仅在构造函数参数为 null 且已请求单线程时传入 config；原 SET/查询仍运行。两个模式均加载相同探针，独立进程，CPU 17；每份输入仅两对短读诊断，filler 顺序 ABBA，routed BAAB。读前预读同一个已验收文件，两侧八个导出均匹配各自已验收的严格 DEF SHA。另用相同 DuckDB C++ CLI 比对 SET 后全部 159 行 `duckdb_settings()` 的 name/value，排序后 SHA 均为 `7c7c831edb4ba26bf7041d054a2a023d74af620b039bc0502d4830b3b6c23da2`。

| 设计 / 阶段 | 读写 init A → B ms | 完整 Tcl A → B ms | 解释 |
|---|---:|---:|---|
| filler 读 | 46.59 → 38.80 | 174.09 → 157.74 | 可直接定位到 init 的差 7.79 ms |
| routed 读 | 48.64 → 36.52 | 160.85 → 140.01 | init 差 12.12 ms |
| filler 写（仅一对） | 60.81 → 52.97 | 537.85 → 488.33 | 两个新库分别与已验收库比，34 表双向 EXCEPT ALL 和 catalog 差异均为零 |

[全部单次值](read_scout.tsv)。完整命令差包括 init 以外的波动，尤其写提交；**不要把整段差额归因给线程创建，不是正式产品加速比，也不是 checkpoint 收益**。如果没有显式请求 1 线程，这个候选没有上述收益。读写的其他热点不能仅凭耗时认定是无效工作。

## 不依赖线程设置的 reader 候选

DuckDB `DbTableOpSelect4Duckdb.h::travObjectPrimitive` 先调用 `fetchNull`，再对非 NULL 调用 `fetchColumn`。两者都 `chunk->GetValue(index,row)`；第一次只看有效位，不需要构造值。独立只读计数器按实际二进制 `fetchNull(int)` 的调用地址区分这次取值，每个都执行原实现，对 FLAT 列同时对照 validity bit；它不把 SQL、嵌套 payload 或引擎自己的 GetValue 混进计数。

| 完整产品读 | fetchNull 内的 GetValue | 其中 FLAT | 其中 NULL | validity 与原结果不符 |
|---|---:|---:|---:|---:|
| filler | 68,810 | 68,810 | 24,027 | 0 |
| routed | 47,074 | 47,074 | 14,875 | 0 |

**改动点只需 `DbStatement4Duckdb.h::fetchNull`**：保留 `validColumn`、失败状态与异常处理；仅对已支持的普通标量类型且为 FLAT 时读 `FlatVector::Validity(vec).RowIsValid(row)`；非 FLAT 或不确定的物理/逻辑类型回原实现。不删除 `fetchColumn` 的类型转换、溢出检查、NULL 错误，不改变 NULL inline 对象的分配语义或 Ordered 子游标。无须绕开 schema 验证或跳过 fromShadow。

用真实 `iInstSD` 已排序的 19 列 chunks 单独跑判空循环（CPU 18，每个样本 16 遍取平均、每路 3 个样本中位数，查询、排序、iDB 恢复均**不计入**）：filler 2,604 行、20,832 个 NULL，**3.578 → 0.105 ms/遍**；routed 1,460 行、11,680 个 NULL，**1.995 → 0.059 ms/遍**。这是 Instance 判空内核可省的毫秒量级，不是 40 ms Instance 整阶段可消除，更不是完整读加速。先做早配线程；若要对默认连接也有收益，再单独 A/B 这个 FLAT 快路。

## 复现与交付边界

仓库根目录，DuckDB 1.5.6 C++ SDK 与 `/tmp/pin-batch-check-v1` 保留时，使用新的输出目录：

```bash
p=src/database/edadb/test/storage_block
python3 -B "$p/read_scout.py" /tmp/my-open-scout --cpu 17
python3 -B "$p/read_scout_cells.py" /tmp/my-null-scout --cpu 18
d=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
g++-10 -std=c++17 -O2 "$p/read_scout_null.cpp" -I"$d" -L"$d" -Wl,-rpath,"$d" -lduckdb -o /tmp/my-null-scout/null-scan
for n in filler routed_irt; do taskset -c 18 /tmp/my-null-scout/null-scan /tmp/pin-batch-check-v1/$n/candidate.db; done
```

原始带指纹清单：`/tmp/read-scout-v1/manifest.json`、`/tmp/read-scout-cells-v1/manifest.json`；另有两份 `settings-*.jsonl`、两份 `*.null.tsv`。没有做新旧块大小交叉、Lookup/异常/并发/恢复或 16 输入全套复验，没有启动正式计时。落地前应在同一最终块大小上隔离验证，不把两项收益相加。
