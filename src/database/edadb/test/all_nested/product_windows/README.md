# 真实 iDB：写窗口、Instance master 缓存、Net 读取诊断

从 `milestone/ieda-edadb-duckdb-nested-snapshot-v1` 的 DuckDB 全嵌套 Release 对照出发。两个真实 Sky130 输入各跑预热 1 轮、正式 6 轮。生产读 API、取值、schema、事务和持久性不变。比较 **完整设计的 RW**，不是只测 Appender。原生 DEF、SQLite 的三路基线仍见[总报告 §15](../../../docs/performance/sky130-filler-results.md)；不用不同批次推算配对加速。

| 比较 | 唯一要回答的问题 |
| --- | --- |
| W0 → WI | 在同一实验二进制中只把真实 Instance writer 的 Shadow 窗口从 128 放到 512；Net 仍是 64。 |
| WI → WIN | 再只把普通 Net 的生成写入从 64 放到最多 512 根/批；1 MiB 字节阈值不变。不是每批一定有 512 个 Net。 |
| Wold → Wnew | 用冻结产品与**无试验开关和 Net 桩点**的候选产品，对照上述两项合并后的整库结果。 |
| R0 → RC | 同一试验二进制、同一库，只有本次 Instance family 内是否复用上一个已解析 master 不同。检查真实整库 RW，不能把少查几次名字等同于更快。 |

写计时从预加载的真实 iDB 开始；读从同一份已验收的库恢复完整设计。诸进程并行加载 LEF/准备 iDB，全部就绪后只放行一个进程在 CPU 2 上运行，其余停止；每轮轮换起点和方向。两端都使用 1 个 DuckDB 线程、1 MiB checkpoint、独占新文件的单事务。写 RW 从产品 data 阶段中扣除最终 commit，仍包含同步的 Appender Flush；另存 Tcl 完整命令时间和整个进程的最大 RSS，后者不是 writer 分配量。每个写样本重新打开、核对全部 15 张表 DDL 和双向 EXCEPT ALL；每个读样本导出 DEF 对比原生摘要。

**独立 Net 诊断。** 不把逐根读时钟混入正式组；单列四趟（第一趟预热）。slot 0/1/2 是 Net 的三个顶层 LIST 的 `readPayloadSlot`：IO pin 名、Instance pin 引用和整个 Wire 子树。slot 3 含创建根及 `Net::fromShadow`，其中 slot 4 是 Pin 查找/挂接，slot 5 是 Wire 排序/生成及后代组装。4/5 是 3 的子区间，不能相加两次。未覆盖时间包含查询、根标量、排序、暂存与释放等，不给某个函数硬分摊。

**验收。** 优先选择两个输入均有稳定整库收益的改动；独立看 RSS、实际刷批大小、事务内可见性、故障后重开和重试。缓存若无稳定整库收益，不进入生产。`fault.cpp` 在 DuckDB 已经实际追加第二个非空批次**之后**抛错，可针对 Instance 或 Net；新库必须没有部分 schema 或数据。Tcl 快照入口只接受新路径：失败后保留现场，若有空库则独立重开核查，在新路径重试并校验完整设计；不要求覆盖已有文件。

**复现（仓库根，已有冻结构建目录）：**

```bash
S=src/database/edadb/test/all_nested
F=/tmp/ieda-nested-freeze.zUMVSvVZ
SDK=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
W=$(mktemp -d)
python3 -B "$S/product_windows/build.py" "$F" "$W/trial" --trial &
python3 -B "$S/product_windows/build.py" "$F" "$W/release" &
wait
g++-10 -shared -fPIC -std=c++17 -O2 -I"$SDK" "$S/bench_checkpoint.cpp" -ldl -o "$W/checkpoint.so"
g++-10 -shared -fPIC -std=c++17 -O2 -I"$SDK" "$S/product_windows/fault.cpp" -ldl -o "$W/fault.so"
python3 -B "$S/product_windows/pairs.py" --freeze "$F" --work "$W" --out "$W/paired"
python3 -B "$S/product_windows/check.py" "$F" "$W" "$W/gates"
python3 -B "$S/verify_snapshot.py" "$W/release/iEDA" "$W/release/graph" "$F/fixtures" "$W/regression" --jobs 8
python3 -B "$S/product_windows/review.py" "$W/paired" --export-phases
```

构建在私有目录复用固定 Release 配方，重编包含相关头文件的四个翻译单元、替换私有静态库成员，再重新链接产品和对象图校验程序。只有 trial 的源码副本包含缓存/计时器/实验开关。复算保存的样本无需服务器构建目录：`python3 review.py evidence`。
