# iEDA + EDADB：PK/FK 读写计时方法（M1–M9）

**M1–M8 说明怎么计时，M9 说明拿哪两次运行作对照。** 只有 M1、M2 来自同一轮正式读写。诊断另跑，不把诊断时间加回正式结果。

| 计时内容 | 程序与测法 | Superblue12 结果 |
|---|---|---|
| 完整读写命令、各阶段及各类对象的耗时 | 原版 iEDA：[M1](#m1) 在 Tcl 计命令，[M2](#m2) 在 C++ 计阶段与对象 | [§1 读写基线](superblue12-layers.md#sec-1) · [§2 读取](superblue12-layers.md#sec-2) · [§3 写入](superblue12-layers.md#sec-3) |
| 读取 Shadow、排序和恢复 iDB 对象的耗时 | 诊断版 iEDA：[M3](#m3) 在三段的边界读钟 | [§2.1 取数与恢复](superblue12-layers.md#sec-2-1) |
| SQL 查询与字段取值耗时（不生成 Shadow） | 独立 C++：[M4](#m4) 重放 SQL；[M5](#m5) 只计已取回的 DuckDB 数据块 | [§2.2 数据库读取](superblue12-layers.md#sec-2-2) · [§2.3 块内取值](superblue12-layers.md#sec-2-3) |
| 采样与逐次计时引入的额外开销 | 对照无探针版本与 [M6 采样](#m6)、[M7 逐次读钟](#m7) 版本 | [§2.4 读](superblue12-layers.md#sec-2-4) · [§3.2.2 写](superblue12-layers.md#sec-3-2-2) |
| 写进程中 `fsync` 和 `fdatasync` 的累计耗时 | [M8](#m8) 用 `strace` 跟踪整个写进程，范围比一次提交大 | [§3.3 提交与同步](superblue12-layers.md#sec-3-3) |
| 各读取步骤的增量耗时与完整读取的耗时变化 | [M9](#m9) 分别对照独立 SQL、iEDA 对象恢复、引脚引用和完整命令 | [§2.5 D / R](superblue12-layers.md#sec-2-5) · [§2.6 N / 完整读](superblue12-layers.md#sec-2-6) |

[ISPD19 test10](ispd19-test10-layers.md) 也使用 M1–M8；以下 M9 只测了 [Superblue12](datasets.md)。两份报告均为第 2 章读取、第 3 章写入。

## 正式对照：同一次运行，外层计命令，内层计阶段

<a id="m1" name="m1"></a>

### M1 完整命令耗时

**对应实验**：[SB12 §1 数据集与原生 iEDA 对照](superblue12-layers.md#sec-1) · [test10 §1.2 完整设计与原生 DEF 对照](ispd19-test10-layers.md#sec-1-2)。

**正式版 iEDA，计时在 Tcl 脚本里。** [SB12](physical_roundtrip.sh#L25) 和 [test10](run_test10_layers.py#L33) 都用 `-script physical_roundtrip.tcl` 启动 iEDA。[`timed`](physical_roundtrip.tcl#L1) 在每条命令前后各读一次时钟，算完差值才输出，不改 C++ 代码，也不逐行计时：

```tcl
set start [clock microseconds]
uplevel 1 $command
puts "ELAPSED_US\t$label\t[expr {[clock microseconds] - $start}]"
```

| 计时对象 | `physical_roundtrip.tcl` 调用位置 | 不计入 |
|---|---|---|
| 原生 DEF 读、写 | [`15: def_init`](physical_roundtrip.tcl#L15)、[`16: def_save`](physical_roundtrip.tcl#L16) 分别计时 | 预先加载 LEF |
| 数据库写 | [`20: edadb_write`](physical_roundtrip.tcl#L20)，含建表和提交 | 第 19 行导入 DEF、进程退出时关库 |
| 数据库读 | [`23: edadb_read`](physical_roundtrip.tcl#L23) | 第 24 行导出 DEF 验证 |

[历史批次 20261210，SQLite 第 1 轮](superblue12-five-rounds-20261210.tsv#L3)：`ELAPSED_US db_read 47912382` 即 **47.912382 s**。报表取两次 `clock microseconds` 的差，不取整个进程的耗时。

<a id="m2" name="m2"></a>

### M2 阶段和对象耗时

**对应实验**：SB12 [§2 读取](superblue12-layers.md#sec-2)、[§3 写入](superblue12-layers.md#sec-3)、[§3.1 按对象拆分写入时间](superblue12-layers.md#sec-3-1)；test10 [§2 读取](ispd19-test10-layers.md#sec-2)、[§2.1 按对象拆分读取时间](ispd19-test10-layers.md#sec-2-1)、[§3 写入](ispd19-test10-layers.md#sec-3)、[§3.1 按对象拆分写入时间](ispd19-test10-layers.md#sec-3-1)。

**同一个 iEDA 进程，启用已有的 C++ 计时器。** [运行脚本](physical_roundtrip.sh#L21) 设置 `EDADB_STAGE_TIMING=1`，不必重新编译。每个阶段或对象类别读两次钟，不逐字段计时。阶段停表后集中输出，输出开销仍计入 M1。

三种计时器都用 [`steady_clock`](../../idb/edadb_stage_timing.h#L15)：构造时记 `start_ = Clock::now()`，离开作用域时在析构函数中算 `Clock::now() - start_`，换算为 ns。

| 计时器 | 在哪里创建，包住什么 | `edadb_stage_timing.h` 读钟位置 |
|---|---|---|
| `Session` | [`def_read_edadb.cpp:137`](../../../manager/builder/def_builder/def_read_edadb.cpp#L137) 的 `createDbFromEdadb`；[`def_write_edadb.cpp:67`](../../../manager/builder/def_builder/def_write_edadb.cpp#L67) 的 `writeDb2Edadb` | [`53: 开始`](../../idb/edadb_stage_timing.h#L53) → [`62: 结束`](../../idb/edadb_stage_timing.h#L62) |
| `ScopedTimer` | 读：[开库](../../../manager/builder/def_builder/def_read_edadb.cpp#L146)、[读对象](../../../manager/builder/def_builder/def_read_edadb.cpp#L166)；写：[开库](../../idb/edadb_idb_init.cpp#L147)、[建表事务](../../idb/edadb_idb_init.cpp#L161)、[设计事务](../../../manager/builder/def_builder/def_write_edadb.cpp#L92) | [`100: 开始`](../../idb/edadb_stage_timing.h#L100) → [`108: 累加`](../../idb/edadb_stage_timing.h#L108) |
| `DetailTimer` | `profileAdapterPhase` 包住单次调用，如 [读 Net](../../../manager/builder/def_builder/def_read_edadb.cpp#L221)、[写 Net](../../../manager/builder/def_builder/def_write_edadb.cpp#L201)、[提交设计事务](../../../manager/builder/def_builder/def_write_edadb.cpp#L140) | [`135: 开始`](../../idb/edadb_stage_timing.h#L135) → [`141: 累加并计次`](../../idb/edadb_stage_timing.h#L141) |

**例：一次计完全部普通网及子对象。** 在 `def_read_edadb.cpp` 中，[第 221 行](../../../manager/builder/def_builder/def_read_edadb.cpp#L221)的 [`CHECK_READ_PROFILE`](../../../manager/builder/def_builder/def_read_edadb.cpp#L186) 调用 `profileAdapterPhase`。它在[第 28 行](../../../manager/builder/def_builder/def_read_edadb.cpp#L28)创建 `DetailTimer`，再经[第 40 行](../../../manager/builder/def_builder/def_read_edadb.cpp#L40)执行 [`readIdbNet()`](../../../manager/builder/def_builder/def_read_edadb.cpp#L851)，返回时析构停表。`Session` 最后统一输出 [`EDADB_STAGE` 和 `EDADB_DETAIL`](../../idb/edadb_stage_timing.h#L72)。

[历史批次 20261210，SQLite 第 1 轮](sb12-stages.tsv#L2)：`adapter.root.Net` 为 **20.719 s**，已含在 [15 类对象合计 `roots_ns`](summarize_sb12_layers.py#L34) 内。[iEDA 其余工作](summarize_sb12_layers.py#L41) = M1 − `Session.command` = **47.912382 − 31.444414133 ≈ 16.468 s**，包括 [`buildNet()`、`buildBus()`、`log()`](../../../manager/builder/builder.cpp#L374)。先逐轮求差和占比，再取中位数。

## 读取诊断：分别测对象恢复、整组查询和块内取值

<a id="m3" name="m3"></a>

### M3 读取 Shadow 与恢复 iDB

**对应实验**：[SB12 §2.1 取数与对象恢复](superblue12-layers.md#sec-2-1) · [SB12 §2.5 排序、恢复与后处理的直接计时](superblue12-layers.md#sec-2-5) · [test10 §2.2 普通 Net 恢复](ispd19-test10-layers.md#sec-2-2)。

**重新编译的 iEDA，仍执行完整的 `edadb_read`。** [运行脚本](run_sb12_read_cost.sh#L14) 用 `--split-read` 在源码副本中加计时，再用[同一个 Tcl 脚本](run_sb12_read_cost.sh#L28)读库。额外的读钟、记录行数和[输出 SELECT](build_sb12_probe.py#L68)会影响耗时，未单独量化。

在 `def_read_edadb.cpp` 的 [`readShadowFamily` 有序读取分支](../../../manager/builder/def_builder/def_read_edadb.cpp#L100)，分别计读取、排序和恢复。以[普通 Net](../../../manager/builder/def_builder/def_read_edadb.cpp#L873) 为例，每段计的是**全部普通网**的耗时，不逐网计时。

**怎么计时？** 使用 C++ 的单调时钟 [`std::chrono::steady_clock`](sb12_probe.h#L11)。它像秒表，读数只会前进或保持不变，不受系统日期和时间调整的影响。每段用 `Clock::now()` 取得起止时刻，计算**结束时刻 − 开始时刻**，再用 [`duration_cast`](sb12_probe.h#L61) 换算成纳秒写入 `SB_TIME` 日志。测得的是实际经过的时间，包含等待，不是 CPU 用时。

```text
① 读入 Shadow（shadow）
    起点 ← 读取时钟
    打开有序游标
    每读到一条网：
        按父键匹配子记录，填入该网的临时对象 Shadow
        暂存（原位置 _order_sd，Shadow）
    记录网的总数
    shadow 耗时 ← 读取时钟 − 起点

② 恢复网与网之间的顺序（order）
    起点 ← 读取时钟
    将暂存的网按 _order_sd 从小到大稳定排序
    order 耗时 ← 读取时钟 − 起点

③ 恢复每条网的内容（restore）
    起点 ← 读取时钟
    按排好的顺序逐条处理：
        在 iDB 中创建网，关联已有引脚，恢复该网的布线
        释放这条网的 Shadow
    restore 耗时 ← 读取时钟 − 起点
```

**为什么②要在③之前？** [有序游标按网名扫描](results/sb12-layers/queries.tsv#L31)，方便父子记录按键匹配；[写入时保存的 `_order_sd`](../../idb/shadow/shadow_idb_net.h#L371) 才表示网在原列表中的位置。[已有回归用例](../net_identity/README.md#L9)中，原顺序是 Z、A，按名字读出来却是 A、Z。[iDB 按创建顺序分配 ID](../../../data/design/db_design/IdbNet.cpp#L324)，若跳过②直接建网，Z 的 ID 就从 0 变为 1。事后只调整列表顺序，不能改回已分配的 ID。

③不再对整张网表排序。它在每条网内部，分别按保存的位置恢复[引脚引用](../../idb/shadow/shadow_idb_net.h#L460)和 [Wire](../../idb/shadow/shadow_idb_net.h#L487) 的顺序。这些局部排序计入③，不计入②。

[SB12 SQLite 第 1 轮](results/sb12-layers/idb-read.tsv#L2)：普通 Net 的[① 读取](build_sb12_probe.py#L53) **12.485 s**、[② 排序](build_sb12_probe.py#L62) **0.099 s**、[③ 恢复](build_sb12_probe.py#L66) **8.171 s**。[汇总脚本](summarize_sb12_layers.py#L139)把 Row、Instance、Pin、Slot、普通 Net 的同一阶段相加，例如五类的①合计 **16.521 s**。[后处理](../../../manager/builder/builder.cpp#L374)另行计时。

<a id="m4" name="m4"></a>

### M4 独立重放 SELECT

**对应实验**：[SB12 §2.2 不生成 Shadow 的数据库读取](superblue12-layers.md#sec-2-2) · [test10 §2.4 不生成 Shadow 的数据库读取](ispd19-test10-layers.md#sec-2-4)。[SB12 §2.5.1](superblue12-layers.md#sec-2-5-1) 用同一程序另跑五轮，增加判空、字符串取值对照和单条 SQL 计时，见 [M9 D 组](#m9-db)。

**独立 C++ 程序 `db-read`，不启动 iEDA。** [运行脚本](run_sb12_read_cost.sh#L16)编译 `sb12_db_read.cpp`，从 M3 日志[提取原 SQL](run_sb12_read_cost.sh#L31)，再[按模式重放](run_sb12_read_cost.sh#L51)。只在整组查询前后读钟（[SB12 34 条](results/sb12-layers/queries.tsv)、[test10 36 条](results/ispd19-test10-layers/paired/queries.tsv)）。取值模式包含校验，但省略了 Shadow 和 iDB 恢复，耗时不能替代完整读取。

1. [`sb12_db_read.cpp:278`](sb12_db_read.cpp#L278)：开库、配置后执行 `ready = Clock::now()`。
2. [逐条执行](sb12_db_read.cpp#L261)：[SQLite](sb12_db_read.cpp#L171) 调 `sqlite3_prepare_v2 → sqlite3_step`；[DuckDB](sb12_db_read.cpp#L142) 调 `Prepare → Execute → Fetch`。每种模式单独跑一遍：`cursor` 只数行，`scalar` 逐格调 [`sqlite3_column_*`](sb12_db_read.cpp#L188) 或 [`GetValue`](sb12_db_read.cpp#L162) 并校验，`vector` 按块逐列调 [`vectorColumn`](sb12_db_read.cpp#L155) 并校验（仅 DuckDB）。
3. [`sb12_db_read.cpp:295`](sb12_db_read.cpp#L295)：核对总行数后执行 `stop = Clock::now()`，[输出](sb12_db_read.cpp#L302) `read_s = duration<double>(stop - ready).count()`，单位秒。

test10 表中的 [`file` 对照](sb12_db_read.cpp#L279)用同一程序和计时边界，但第 2 步只把数据库文件顺序读入缓冲区，不执行 SQL。

[DuckDB 第 1 轮](results/sb12-layers/db-read.tsv#L6)：`cursor` 3.98163 s，`scalar` 14.54180 s，`vector` 4.56678 s。向量取值及校验增量为 **(4.56678 − 3.98163) s ÷ 56,551,710 ≈ 10.35 ns/值**，不是对每个值单独读钟。

<a id="m5" name="m5"></a>

### M5 DuckDB 块内取值

**对应实验**：[SB12 §2.3 DuckDB 块内取值对照](superblue12-layers.md#sec-2-3) · [test10 §2.5 DuckDB 块内取值对照](ispd19-test10-layers.md#sec-2-5)。

**独立 C++ 程序 [`check`](sb12_chunk/check.cpp#L165)，仅测 DuckDB，不启动 iEDA。** 与 M4 不同，SQL 执行和 [`Fetch()` 取回结果块](sb12_chunk/check.cpp#L197)都在计时区间外。每块只取一次，四种读法共用该块，分别计取值和校验。SB12 每轮 3,671 块 × 4 种读法，共计时 14,684 次，不逐字段读钟。[SB12 §4 复现](superblue12-layers.md#sec-4)

**四种读法有什么不同？** [取值接口](sb12_chunk/check.cpp#L138)有两种：逐格调用 `GetValue`，或直接访问列向量。每种接口又分别按行、按列遍历。按行是读完一行再换行；按列是读完一列再换列。这样能区分收益来自换接口，还是换遍历顺序。

```text
① 每条 SQL 执行一次，逐块取回结果（不计时）
    每取到一个结果块，轮换执行：逐格按行、逐格按列、向量按行、向量按列
        ② 只计当前读法扫描这一块的时间
            起点 ← 读取时钟
            按当前读法取出块内全部字段，判空并更新校验摘要
            本块耗时 ← 读取时钟 − 起点
        ③ 当前读法的累计耗时 ← 原累计耗时 + 本块耗时

全部查询结束后，核对四种读法的行数、字段数和摘要（不计时）
```

**怎么计时？** 在 [`scan` 调用前后](sb12_chunk/check.cpp#L203)读取[单调时钟](sb12_chunk/check.cpp#L15)，用 `std::chrono::duration<double>` 把差值换成秒。[轮换先后顺序](sb12_chunk/check.cpp#L202)是为了避免某种读法总是先读，其他读法总能利用它刚访问过的数据。

[SB12 第 1 轮](results/sb12-layers/chunk-read.txt#L3)：向量按列的 3,671 次扫描合计 **0.570343 s**，除以 56,551,710 个值，平均 **10.09 ns/值**。这是块内取值和校验的平均代价，不含 SQL 执行和取块，不能从另一次运行的 M4 直接扣除。

## 接口诊断：哪些是估算，哪些是直接计时？

[SB12](run_sb12_probe.sh#L11) 和 [test10](run_test10_layers.py#L112) 的原混合诊断对高频操作采样（M6），同时对部分 DuckDB 接口逐次计时（M7）。仅 SB12 另做了基线、仅 M6、仅 M7 三组对照，分别见 [§2.4 读取接口](superblue12-layers.md#sec-2-4) 和 [§3.2.2 写入接口](superblue12-layers.md#sec-3-2-2)。这三组不启用 M8。

<a id="m6" name="m6"></a>

### M6 按操作采样估时

**对应实验**：

- SB12：[§2.4 读取接口：M6、M7 与 M9 对照](superblue12-layers.md#sec-2-4) 和 [§3.2.2 写入接口：M6 与 M7 对照](superblue12-layers.md#sec-3-2-2)，看 B 组和「M6 估算」列。[§3.2 写入操作拆分](superblue12-layers.md#sec-3-2) 中的 SQLite `step` 等也是采样估算。
- test10：[§2.3 读取操作拆分](ispd19-test10-layers.md#sec-2-3)（取列、组装等）、[§3.2 写入操作拆分](ispd19-test10-layers.md#sec-3-2)（绑定、追加等）。

**重新编译的 iEDA，`--method m6` 只加采样探针。** [构建脚本](build_sb12_probe.py#L37)在[读对象](../../../manager/builder/def_builder/def_read_edadb.cpp#L196)或[写对象](../../../manager/builder/def_builder/def_write_edadb.cpp#L156)的入口启动采样线程。业务线程不逐次读钟，但切换标记、计数和唤醒采样线程仍有开销。

**读写各看哪些 `stage`？** 每个采样点只记当前操作，不重复计入外层。

- **读取**：[SQLite 的 `Step`](build_sb12_probe.py#L86) 推进一行；[DuckDB 的 `Statement`](build_sb12_probe.py#L100) 包含 Prepare、Execute、Fetch。两库都用 `Column` 标记取列和判空，DuckDB 还包括[父键比较](build_sb12_probe.py#L107)。
- **写入**：SQLite 是 `Bind` 绑定 → `Step` 执行 → `Reset` 清绑定和重置；DuckDB 用 [`Bind`](build_sb12_probe.py#L112) 记录行首尾和字段追加，用 [`Flush`](build_sb12_probe.py#L121) 记录显式刷新。
- **对象处理**：[`Core`](build_sb12_probe.py#L78) 主要是 EDADB 遍历和父子匹配；[`Adapter`](build_sb12_probe.py#L44) 主要是 iDB 与 Shadow 转换、排序和挂接。

以 [SQLite 写入一行时的 `Step`](../../core/include/edadb/backend/sqlite/DbStatement4Sqlite.h#L348) 为例：

```text
① 业务线程：每次调用计一次
    stage = Step
    previous = active.load()
    calls[stage]++
    active.store(stage)
    rc = sqlite3_step(stmt)
    active.store(previous)

② 采样线程：与①同时运行
    while not done:
        stage = active.load()
        hits[stage]++
        请求休眠 125–375 微秒

③ 汇总脚本：读取 SB_SAMPLE 日志
    step_seconds = (roots_ns / 1e9) × hits[Step] / total_hits
```

一次调用只让 [`calls[Step]`](sb12_probe.h#L21) 加 1，却可能被[采样线程](sb12_probe.h#L34)命中零次或多次。采样近似均匀时，命中比例才近似时间占比。[分母 `total_hits`](run_sb12_methods.py#L110) 是本次对象处理期间**所有有效阶段**的命中数之和。

**SB12 实例：** [SQLite 写入](results/sb12-layers/methods/probes.tsv#L7)调用 `Step` 7,485,361 次，命中 92,441 次。用 [M2 的对象写入总时间](results/sb12-layers/methods/commands.tsv#L4)估算：**40.7344 s × 92,441 ÷ 134,294 ≈ 28.039 s**。

<a id="m7" name="m7"></a>

### M7 逐次计时

**对应实验**：

- SB12：[§2.4 读取接口：M6、M7 与 M9 对照](superblue12-layers.md#sec-2-4) 和 [§3.2.2 写入接口：M6 与 M7 对照](superblue12-layers.md#sec-3-2-2)，看 C 组和「M7 累计」列。[§3.2 写入操作拆分](superblue12-layers.md#sec-3-2) 的混合诊断只对 DuckDB 非空 `Flush` 逐次计时。
- test10：[§2.3 读取操作拆分](ispd19-test10-layers.md#sec-2-3)（DuckDB `Execute`、`Fetch`）、[§3.2 写入操作拆分](ispd19-test10-layers.md#sec-3-2)（DuckDB 非空 `Flush`）。

**重新编译的 iEDA，`--method m7` 改为逐次计时，不启动采样线程。** [构建时启用 `SB12_DIRECT`](build_sb12_probe.py#L215)，在与 M6 相同的位置测量 [SQLite 的取列、绑定和 step](build_sb12_probe.py#L86)、[DuckDB 的查询、取列、追加](build_sb12_probe.py#L105)和[全部 Flush](build_sb12_probe.py#L121)。每次进入和退出都读一次单调时钟，调用越频繁，读钟和累计的次数越多。

```text
进入一个操作：
    子调用耗时清零，调用次数加一，记录单调时钟起点
退出这个操作：
    本次耗时 ← 当前时刻 − 起点
    该类累计耗时 += 本次耗时 − 子调用耗时
    若有上层操作，把本次耗时加到它的子调用耗时中
对象处理结束：
    每类只输出一次 SB_DIRECT：操作名、累计纳秒数、调用次数
```

**为什么扣除子调用？** 例如 core 遍历用了 10 ms，其中 6 ms 在调用 SQLite。若两处都记全时长，合计会变成 16 ms。[计时器](sb12_probe.h#L68)只给 core 记 4 ms，SQLite 记 6 ms。[统一输出](sb12_probe.h#L89)避免逐次写日志，但每次读钟与记账仍有代价。

**例：SB12 仅开 M7。** 同一位置的 SQLite 写入 [`step` 仍调用 7,485,361 次](results/sb12-layers/methods/probes.tsv#L25)，逐次累计 **26,396,907,950 ns ≈ 26.397 s**。这是另一个进程的结果，不能与 M6 的 28.039 s 相加，也不能把二者的差直接当成测量开销。

<a id="m8" name="m8"></a>

### M8 跟踪文件同步

**对应实验**：[SB12 §3.3 提交与文件同步](superblue12-layers.md#sec-3-3) · [test10 §3.3 提交与文件同步](ispd19-test10-layers.md#sec-3-3)。

**在 iEDA 写进程外运行 `strace`，不为 M8 额外改源码。** [SB12 用 `TRACE_SYNC=1`](run_sb12_probe.sh#L20)，[test10 写入诊断用 `trace=True`](run_test10_layers.py#L119)。两者都在启动诊断版 iEDA 前加 [`strace -f -qq --seccomp-bpf -e trace=fsync,fdatasync -yy -ttt -T`](run_test10_layers.py#L29)。跟踪和写日志可能扰动进程，未单独量化。

`-T` 记录每次系统调用从进入到返回的秒数。[`summarize_sb12_layers.py`](summarize_sb12_layers.py#L110) 提取成功返回行尾的 `= 0 <秒数>` [求和](summarize_sb12_layers.py#L113)，不取行首时间戳。多线程调用若重叠，累计值不等于实际停顿时间。

例如 `fsync(8<…/duckdb.db>) = 0 <3.682398>` 计 **3.682398 s**。[整个写进程 5 次同步](results/sb12-layers/diagnostic.tsv#L135)共 **3.81 s**；[M2 的 14.53 s](results/sb12-layers/diagnostic.tsv#L86)只计设计事务的 `commitTransaction()`，两者范围不同。

<a id="m9" name="m9"></a>

## M9 读取消融：在同一条路径上少做一步

**先看原版完整读取，再用 R 定位，最后用 D 和 N 解释读入阶段。** 每个实验另起进程。只对同一后端、同轮、同计时范围求差；差值是改变处理方式的净影响，不是函数的独占时间。

**先对齐整条命令。** [同轮复测](run_sb12_paired.py#L96)固定 CPU 2，先用历史主表的程序写新库、读回，再用本轮同一个库跑 D、R 和 N。每轮比较三次完整的 `edadb_read`，都取 [M1](#m1)：[原程序](results/sb12-layers/paired/original.tsv) → [消融构建的无探针版 `baseline` 和完整诊断版 `r5`](results/sb12-layers/paired/commands.tsv)。三次是不同进程；只有同一次运行的分段才能核对总时间。[逐轮对照](superblue12-layers.md#sec-2-7)

| 对照 | 运行什么 | 取哪个时间 | 回答什么问题 |
|---|---|---|---|
| [A / B / C](#m9-probes) | 完整 iEDA，切换探针 | 命令 `total_ns` | [§2.4](superblue12-layers.md#sec-2-4) 探针让程序慢多少？ |
| [D0–D4](#m9-db) | 独立 C++，依次读完每条 SQL | 34 条合计 `read_s` | [§2.5.1](superblue12-layers.md#sec-2-5-1) 查询、判空、取值各增加多少？ |
| [R0–R4](#m9-stops) | iEDA，分别测 Instance 和普通 Net | 该类 `window_ns` | [§2.5.2](superblue12-layers.md#sec-2-5-2) 解码、保留、排序和恢复各增加多少？ |
| [Net R2 子实验：N0–N2](#m9-pins) | iEDA，只改实例引脚引用的处理 | Net 的 `load_ns` | [§2.6.1](superblue12-layers.md#sec-2-6-1) 慢在取值还是保留列表？ |
| [整库 R4 / R5](#m9-post) | iEDA，都恢复 15 类 | 命令 `total_ns` | [§2.5.3](superblue12-layers.md#sec-2-5-3) 后处理占多久？ |
| [R5 / vector](#m9-vector) | iEDA，两版都完成后处理 | 命令 `total_ns` | [§2.6.2](superblue12-layers.md#sec-2-6-2) 只改三列，完整读能省多少？ |

**D、R、N 不是先后相接的三段。** D 独立重放 SQL；R 在 iEDA 中交织推进父子游标；N 只改 Net R2 内部的一处处理。D 不从 R 中扣减，N 不再加到 R 上。[复现命令](superblue12-layers.md#sec-4)

<a id="m9-probes" name="m9-probes"></a>

### A / B / C：测探针本身的代价

[同一套 Release 配置](build_sb12_probe.py#L181)编译三版 iEDA。[Tcl](physical_roundtrip.tcl#L23) 加载两份 LEF 后计 `edadb_read`（M1），命令内部计阶段（M2），停表后导出 DEF。

- **A**：`--method baseline`，只开 [Ordered 和阶段计时](run_sb12_ablation.py#L29)，不插入接口探针。
- **B / C**：[在临时源码中](build_sb12_probe.py#L34)分别加 M6 采样或 M7 逐次读钟。用同轮 **B − A、C − A** 估算对完整读取的影响，不能拿 M7 的接口累计值减 M6 的估算值。

[§2.4 还用独立程序核验取值探针](superblue12-layers.md#sec-2-4)。[同一份 C++ 编译三版](run_sb12_m9.sh#L24)，都运行 `scalar`。探针只包住 [SQLite](sb12_db_read.cpp#L185) 或 [DuckDB](sb12_db_read.cpp#L160) 的逐格取值与校验，不包住 `step` 或 `Fetch`：

- 取值与校验的净增量：**无探针 D4 − 无探针 D1**。
- 探针开销：**带探针 D4 − 无探针 D4**。M6 定义 `SB12_DB_PROBE`，M7 再定义 `SB12_DIRECT`。

<a id="m9-db" name="m9-db"></a>

### D0–D4：独立程序重放，不启动 iEDA

[§2.5.1](superblue12-layers.md#sec-2-5-1) 使用 [M4](#m4) 的独立程序 [`sb12_db_read.cpp`](sb12_db_read.cpp#L214)，不生成 Shadow。编译两版：性能版关字段摘要，校验版开摘要。[运行参数](sb12_db_read.cpp#L286)选择取值方式，每次从第 1 条 SQL 开始。

| 阶段 / 参数 | SQLite 执行到哪里 | DuckDB 执行到哪里 |
|---|---|---|
| D0 `prepare` | `sqlite3_prepare_v2` 后释放语句，不调用 `step` | `Prepare` 后释放语句，不调用 `Execute` |
| D1 `cursor` | `sqlite3_step` 到 `SQLITE_DONE`，只数行 | `Execute(params, false)` 后反复 `Fetch`，只数结果块中的行 |
| D2 `nulls` | 逐格调用 `sqlite3_column_type`，统计 NULL | 逐格调用 `GetValue` 构造临时值，再用 `IsNull` 统计 NULL |
| D3 `borrowed` | 取值，文本用 `string_view` 引用 `sqlite3_column_text` 返回的字节 | 取值，文本用 `StringValue::Get` 引用临时值内的字符串 |
| D4 `scalar` | 同 D3，文本改为构造 `std::string` | 同 D3，文本改为 `GetValue<std::string>()` |
| `vector`（替代 D4） | 未测 | `ToUnifiedFormat` → `GetData<T>`，按块逐列取值，文本用 `GetString()` |

**计时。** 开库和配置之后[记起点](sb12_db_read.cpp#L278)，处理完 34 条语句、核对行数后[记终点](sb12_db_read.cpp#L295)。[逐条 SQL 的耗时](results/sb12-layers/paired/sql.tsv)已包含在 [`read_s`](results/sb12-layers/paired/db.tsv) 里。

- **性能版**：定义 [`SB12_DB_PERF`](sb12_db_read.cpp#L41)，不计算字段哈希。用空内联汇编让编译器保留取出的数值或字符串地址和长度；仍统计行数、NULL 数和文本字节数。D3 不逐字节读完借用的字符串。
- **校验版**：另跑 D3、D4、DuckDB 向量版，在取值时对数值和文本字节[计算摘要](sb12_db_read.cpp#L56)。[同轮开摘要 − 关摘要](results/sb12-layers/paired/db-verify.tsv)是两个版本的耗时差，不是哈希函数的独占时间。

**怎样解释差值？** D1 − D0 包含执行、排序（如有）及取完结果；D2 − D1 在 DuckDB 还包含逐格构造 `Value`；D3 − D2 包含取值和转换；D4 − D3 对比两种文本取法。D 的 `vector` 替代 D4，不接在 D4 后面。

**核对 SQL。** [重放前](run_sb12_paired.py#L125)核对 SQL 文件的 SHA-256；[各轮读前和读后](run_sb12_paired.py#L104)比较数据库文件的 SHA-256。[iEDA 诊断版](build_sb12_probe.py#L362)在 SQLite 准备语句前、DuckDB 执行语句前记录 SELECT；[逐条比较](run_sb12_stops.py#L75)同后端的文本、顺序和数量，保留重复语句。Instance 提前停止时比前 13 条，其余诊断版比 34 条。D0 不执行，D1 起核对每条行数；D3、D4 和列向量版另跑校验版核对字段摘要。

<a id="m9-stops" name="m9-stops"></a>

### R0–R5：各版本的执行内容与区别

**R1 已经填好了 Shadow（临时 C++ 对象）。R1 每读完一条网就释放它，R2 则把所有网的 Shadow 都保留在内存中。**

以 SB12 的[普通 Net](../../../manager/builder/def_builder/def_read_edadb.cpp#L873) 为例，各版都执行[第 31–34 条查询](results/sb12-layers/queries.tsv#L31)，读完 1,293,413 条网、5,908 条顶层引脚引用和 4,767,082 条实例引脚引用。Wire 表为空。下面每一行是一次独立运行，不是同一次运行中的六段时间。

| 版本 | 执行内容 | 相比上一版增加或改变的操作 |
|---|---|---|
| R0 | 游标遍历全部记录，按网名匹配父子键，分别统计网和引脚引用的条数 | 基线：只取匹配所需的键，不填充 Shadow |
| R1 | 读取全部映射字段，填充 Shadow 及其引脚列表，逐条释放 | 取值、类型转换、填充对象、构造并释放列表 |
| R2 | 将全部 Shadow 保存在内存中的 `vector` 里 | 保留对象，不再逐条释放 |
| R3 | 用 `stable_sort` 按 `_order_sd` 排序全部 Shadow | 从网名顺序恢复到原设计顺序 |
| R4 | 创建 iDB 对象，调用 `fromShadow()` 恢复属性和引脚关联 | 创建对象、赋值、关联已有引脚，逐条释放 Shadow |
| [R5](#m9-post) | 全部 15 类对象恢复后，执行 `buildNet()`、`buildBus()`、`log()` | 整库后处理 |

R0 在 C++ 中逐条计数，不执行 SQL `COUNT(*)`：每读完一条网就 [`++count`](sb12_stops.h#L74)，每匹配一条实例引脚或顶层引脚引用就分别 [`++refs`](build_sb12_probe.py#L387) 或 [`++io`](build_sb12_probe.py#L400)。

**读完一行不等于取出每个值。** 例如[第 33 条查询](results/sb12-layers/queries.tsv#L33)返回一行：序号 `0`、实例 `U1`、引脚 `A`、所属网 `n1`。R0 只用 `n1` 判断归属；R1 还取出 `0`、`U1` 和 `A`，把这条引用放进 `n1` 的引脚列表。两版的 SQL 没变，变的是 C++ 从结果中取哪些值、拿来做什么。

**时间差怎么看？** R1 − R0 包括取值、填对象、建列表和释放，不只是取列。R2 − R1 比较全部保留与逐条释放，R2、R3 停表时列表还在内存中。R0–R4 比同一类对象的时间；R5 − R4 必须比两次**完整命令**的时间。

单测 Instance 时，只计[第 13 条查询](results/sb12-layers/queries.tsv#L13)对应的 1,287,037 个实例，不读 Net。Instance 没有引脚子表要匹配，R0 只逐行推进并计数。单测 Net 时，前 14 类已正常恢复，耗时不算入 Net。

[R0–R4 五轮结果 §2.5.2](superblue12-layers.md#sec-2-5-2) · [原版与 R5 分段 §2.7](superblue12-layers.md#sec-2-7)

<details>
<summary>展开完整调用链和源码入口：从 edadb_read 到后处理</summary>

```text
edadb_read → DataManager::readDefFromEdadb → IdbBuilder::buildDefFromEdadb
├─ createDbFromEdadb → createDbByEdadb
│  ├─ readIdbInstance → readShadowFamily
│  ├─ ……
│  └─ readIdbNet → readShadowFamily
│     ├─ 逐条 readNext，直到返回 0
│     │  ├─ fetchStep → captureCurrentKey（有子表才保存父键）
│     │  └─ travObject
│     │     ├─ 读本行字段：SQLite 判空后取列，DuckDB 用 fetchNullableColumn
│     │     └─ 子表：compareKey → 处理匹配行（N0–N2）→ fetchStep
│     ├─ 读完本类：只匹配并计数 R0 / 逐条填好后释放 R1 / 全部保留 R2
│     ├─ stable_sort：按 _order_sd 恢复根顺序                    R3
│     └─ restoreRoot → fromShadow → 释放本条 Shadow，直到末条     R4
└─ 全部 15 类恢复后：buildNet → buildBus → log                  R5
```

源码入口：[Tcl](../../../../interface/tcl/tcl_idb/tcl_db_file.cpp#L531) → [DataManager](../../../../platform/data_manager/idm_edadb.cpp#L20) → [Builder](../../../manager/builder/builder.cpp#L345) → [15 类根对象](../../../manager/builder/def_builder/def_read_edadb.cpp#L207) → [有序读取](../../../manager/builder/def_builder/def_read_edadb.cpp#L88) → [SQLite](../../core/include/edadb/backend/sqlite/DbTableOpSelect4Sqlite.h#L477) / [DuckDB](../../core/include/edadb/backend/duckdb/DbTableOpSelect4Duckdb.h#L489)。

</details>

<details>
<summary>实验如何切换版本、停止计时和核对样本？</summary>

原版 `baseline` 只用 [M1](#m1) / [M2](#m2) 计时。新版在 [iEDA 有序读取分支](../../../manager/builder/def_builder/def_read_edadb.cpp#L100)的临时副本中[插入停止点](build_sb12_probe.py#L410)，旧版另写了读取循环。SQLite 用 [`sqlite3_step`](../../core/include/edadb/backend/sqlite/DbStatement4Sqlite.h#L384) 逐行推进，DuckDB 用 [`Fetch`](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L124) 取块后逐行推进。

[构建脚本](build_sb12_probe.py#L373)单独编译 `inst0` 和 `net0`，在 `readNext` 内跳过属性和列表填充。R1–R5 共用 `stages`，按 `SB12_STOP` [为每一类选择一次模板](sb12_stops.h#L105)。例如 `net2` 对 Instance 用 `Stop=4`，对 Net 用 `Stop=2`。

```text
开始计时，创建游标
逐条调用 readNext，直到本类读完：
    R0 只推进、匹配并计数；其他版本还填好当前 Shadow
    if constexpr (Stop <= 1) continue   // R0、R1：释放当前对象，继续下一条
    把当前 Shadow 移入列表

if constexpr (Stop <= 2) return 记录时间()   // R0、R1、R2
stable_sort(列表，按 _order_sd)
if constexpr (Stop == 3) return 记录时间()   // R3
逐条调用 restoreRoot 并释放 Shadow
return 记录时间()                            // R4；R5 也完成这一步，再做整库后处理
```

[五轮样本](results/sb12-layers/paired/families.tsv)中，`case` 是[运行参数](run_sb12_stops.py#L151)（`inst0`–`inst3`、`net0`–`net3`、`r4`、`r5`），`family` 是计时对象，`stage` 是该类的停止位置。看 Net R2 就选 `case=net2, family=Net, stage=2`。`r4` 和 `r5` 的 Net 都到 `stage=4`。

[单类时间](run_sb12_stops.py#L107) `window_ns = load_ns + sort_ns + restore_ns`，分别是读入、排序、恢复，未执行的段记 0。[网内引脚排序](../../idb/shadow/shadow_idb_net.h#L460)算在恢复中。`root_ns` 还含外层准备、退出和清理。[汇总表](summarize_sb12_stops.py#L203)的 R3、R4 行 `direct_s` 来自同一次 R4；看完整读取的分段用 `full.r5`。

[编译开关](build_sb12_probe.py#L211)只影响 R/N 诊断版（含 R5 和 vector），不改变 D 组：

- `perf` 默认不算字段哈希。R1、N1 对即将释放的对象用[编译器屏障](sb12_stops.h#L48)，R2、R3 只对整张列表用一次，R4、R5 正常恢复 iDB。
- `verify` 在计时内对[根对象](sb12_stops.h#L76)和[引脚引用](sb12_stops.h#L54)的部分字段计算摘要，运行后比较。两版均检查 SQL、行数、顺序和计时边界，完整读取还在计时后比对 DEF。两种模式的耗时不混算。

</details>

<a id="m9-pins" name="m9-pins"></a>

#### N0–N2：处理实例引脚引用时，各版本的执行内容与区别

**为什么单独测 N？** [Net R2](superblue12-layers.md#sec-2-5-2) 测的是整张网及其子集合。N 只改变其中最大的子集合，分辨差异来自读取三个字段，还是把引用存入列表。

**为什么选 `NetPinRef`？** [SB12 的 1,293,413 条普通网](results/sb12-layers/queries.tsv#L31)有 4,767,082 条实例引脚引用、5,908 条顶层引脚引用，Wire 表为空。实例引脚引用是其中最大的子集合。每条 `NetPinRef` 记录网连接了哪个实例的哪个 Pin（如 `U1/A`）及其顺序，不是完整的 `IdbPin` 对象。

N 是 [Net R2](#m9-stops) 的子实验。三版都保留全部网的 Shadow，照常读取网的属性和顶层引脚，在网排序前停止。唯一的区别是：按网名匹配[第 33 条查询](results/sb12-layers/queries.tsv#L33)返回的每条实例引脚引用后，怎么处理它？

| 版本 | 执行内容 | 相比上一版增加或改变的操作 |
|---|---|---|
| N0（`pin0`） | 匹配网名后只计数（`++refs`），继续读下一行 | 基线：不取顺序号、实例名和引脚名 |
| N1（`pin1`） | 取出这三列，填入临时 [`NetPinRef`](../../idb/shadow/shadow_idb_net.h#L18)，随即释放 | 取值、填充并释放一条引用 |
| N2（`net2`） | 把这三列直接填入所属网的实例引脚 `vector` | 不再逐条释放引用，改为随网一起保留 |

例如，网 `n1` 连接了 `U1/A` 和 `U2/B`。N0 计数加 2；N1 逐条读出两个连接，读完一条就释放一条；N2 把两条都留在 `n1` 的列表中。**三版都保留 `n1`，只有 N2 保留这两个连接。**

**时间差怎么看？** N1 − N0 包括取值、构造和释放临时引用；N2 − N1 比较保留列表与逐条释放的耗时差。[三版计时](summarize_sb12_stops.py#L209)都覆盖全部 Net 的读取（`load_ns = window_ns`），不是第 33 条 SQL 单独耗时。**N2 与 Net R2 是同一次运行，不能把两组增量相加。**

[N0–N2 五轮结果 §2.6.1](superblue12-layers.md#sec-2-6-1) · [三列直读的完整读取对照 §2.6.2](superblue12-layers.md#sec-2-6-2)

<details>
<summary>代码如何只改变一条引脚引用的处理？</summary>

```text
外层子游标：匹配网名 → 调用 readMatchedRow → 成功后 fetchStep
readMatchedRow：
    ++refs
    if constexpr (mode == 0) return 0                 // N0
    if constexpr (mode == 1) {
        readFetchedObject 取三列，填入临时 NetPinRef
        return 0                                      // N1：释放临时引用
    }
    fetchVectorRow 取三列，填入当前网的引用列表          // N2
    return 0
```

[提前返回](build_sb12_probe.py#L384)只退出单行处理函数，[外层](../../core/include/edadb/DbChildReadTraversal.h#L53)继续推进子游标，不再发 SQL。[三版样本](results/sb12-layers/paired/families.tsv)均为 [`family=Net, stage=2`](sb12_stops.h#L113)，按表中的 `case` 区分。仅校验版在 N1、N2 中对三列[计算摘要](sb12_stops.h#L54)。

</details>

<a id="m9-post" name="m9-post"></a>

### 整库 R4 / R5：后处理用整条命令对照

[§2.5.3](superblue12-layers.md#sec-2-5-3) 的 R4 与单类 R4 是**同一进程、不同计时范围**。两版都恢复 15 类对象；[在 Builder 中](build_sb12_probe.py#L444)，R4 直接返回，R5 继续执行 `buildNet → buildBus → log`。有两种测法：

- **消融**：用 [`commands.tsv`](results/sb12-layers/paired/commands.tsv) 的 `total_ns` 算 R5 − R4。它来自 [M1](#m1) 的 Tcl 微秒数乘 1,000，不是 C++ 的 `command_ns`，也不减单类 `window_ns`。
- **直接计时**：R5 用 [`post()`](sb12_stops.h#L126) 分别在三个调用前后读钟。同轮先加 `buildNet_ns + buildBus_ns + log_ns`，多轮时再取中位数。

**整条命令怎样对账？** 新版[按每轮原始纳秒数拆分](summarize_sb12_stops.py#L23)，`full.baseline` 和 `full.r5` 分别对应两个进程，不能混用：

| 同一条 `edadb_read` 内 | 消融构建的无探针版 baseline | 诊断 R5 |
|---|---|---|
| 数据库初始化 | M2 的 `init`，含 helper 设置 | 同左 |
| Instance、普通 Net | M2 分别记录完整对象族 | 每类分为读入、排序、恢复 |
| 其余 13 类 | 其余根计时合计 | 同左 |
| `inside_other` | M2 命令减初始化与 15 类耗时 | 另含两类计时窗口以外的准备和清理 |
| 后处理与 `outside` | M1 − M2，含三项后处理 | 分别实测三项；`outside` 只留扣除三项后的差额 |

同轮各项之和等于 M1；其中两项差额是扣减所得，不是独立计时。R5 − baseline 衡量诊断路径的整体净影响，不能当作某一个探针的代价。

<a id="m9-vector" name="m9-vector"></a>

### R5 / vector：只换三列取值，验证完整读取

[§2.6.2](superblue12-layers.md#sec-2-6-2) 比较 DuckDB 的两个完整诊断版。两者都走 R5、都按行组装。仅 `stages-vector` 对引脚引用的顺序号、实例名、引脚名使用 [`FlatVector`](build_sb12_probe.py#L323)，仍判空并复制字符串；父键不改。遇到非平坦向量或不匹配的列类型就报错，不是通用后端。**与 D 组的 `vector` 不同**：D 组按块逐列读取所有列，不恢复 iDB。

[配对算法](summarize_sb12_stops.py#L106)：从[完整命令样本](results/sb12-layers/paired/commands.tsv)取同轮 DuckDB 的 `r5` 和 `vector`。节省比例 = `(r5 − vector) / r5`。五轮分别算差值和比例，再各取中位数。[汇总 TSV](results/sb12-layers/paired/summary.tsv) 记「新版 − 旧版」，负数表示加快。

<a id="m6-m7" name="m6-m7"></a>

## 附录：SB12 原单轮探针对照

<details>
<summary>展开原始 M6 / M7 单轮读写数据；不参与 M9 五轮统计</summary>

以下保留原始单轮数据以便复算。读取的五轮配对结果见 [SB12 §2.4](superblue12-layers.md#sec-2-4)，不混用两批基线。

cherry13 固定 CPU 2，先 SQLite 后 DuckDB，各按 **A 基线（M1＋M2）→ B 加 M6 → C 加 M7** 串行一轮，不清系统缓存。三版都用[同一个 Tcl 脚本](run_sb12_methods.py#L47)写新库、换进程 Ordered 读取。DuckDB 单线程，Appender v2 阈值 2,048 行。6 份导出 DEF 均与原生写回的 SHA-256 一致。[SB12 §4 复现](superblue12-layers.md#sec-4)

### 完整命令：用同一后端、同一操作的 A 作分母

括号为 **(带探针的完整耗时 ÷ A 的完整耗时 − 1) × 100%**。单位秒，取 [`commands.tsv` 的 `total_ns`](results/sb12-layers/methods/commands.tsv) 换算。

| 完整命令 | A 不加细粒度探针 | B 加 M6 采样 | C 加 M7 逐次计时 |
|---|---:|---:|---:|
| SQLite 读 | 48.385 | 51.687（+6.82%） | 60.320（+24.67%） |
| SQLite 写 | 40.386 | 47.140（+16.72%） | 48.519（+20.14%） |
| DuckDB 读 | 54.623 | 57.099（+4.53%） | 61.406（+12.42%） |
| DuckDB 写 | 52.201 | 54.798（+4.97%） | 59.447（+13.88%） |

**本轮四项都是 M7 比 M6 慢，M6 也有代价。** 采样线程与业务线程共用 CPU 2。单轮差值还含其他阶段的波动，例如 SQLite 写入 B 比 A 多 6.75 s，其中 0.97 s 来自探针范围外的提交。不能把全部差值当作探针自身开销。

### 同一接口：两种方法各测到多少时间？

同一后端的 B、C [各类调用次数一致](run_sb12_methods.py#L106)。下表取自 [`probes.tsv`](results/sb12-layers/methods/probes.tsv)，只列主要操作。两列来自不同进程，**差值不是 M6 的采样误差**。

| 操作 | 每组调用次数 | M6 采样估算（s） | M7 逐次累计（s） |
|---|---:|---:|---:|
| SQLite 读：step | 7,485,692 | 8.979 | 9.194 |
| SQLite 读：取列 | 117,439,761 | 4.333 | 8.716 |
| SQLite 写：bind | 56,551,411 | 4.288 | 6.226 |
| SQLite 写：step | 7,485,361 | 28.039 | 26.397 |
| DuckDB 读：Prepare + Execute + Fetch | 3,771 | 4.320 | 4.127 |
| DuckDB 读：取列及键比较 | 68,619,656 | 15.133 | 18.622 |
| DuckDB 写：追加字段及行首尾 | 71,522,133 | 5.708 | 9.131 |
| DuckDB 写：全部 Flush（含空批） | 6,828 | 28.590 | 28.065 |

**怎么选？** 正式比较用 M1、M2。高频接口先用 M6 定位，例如 SQLite 取列若用 M7，约 1.17 亿次调用就要读钟约 2.35 亿次。对次数少、单次较长的操作再用 M7 核对，例如 DuckDB 的 6,828 次刷新。两种方法都指向相同的主要写入开销：SQLite 的 `step` 和 DuckDB 的 `Flush`。

</details>

## 补充核验：原混合诊断与计时开销

<details>
<summary>准确性核验：采样与直接计时的差异、计时开销微测及参考资料</summary>

如果采样时刻近似均匀覆盖执行区间，看到某个状态的概率就近似等于它占用的时间比例。休眠间隔加入变化可减少与程序循环同步的风险，但线程被抢占、等待 I/O 时标记仍可能不变。**适合定位耗时大项，不适合推算单次调用延迟**；当前只有一个共享标记，不能区分多个并发执行线程。

**为什么原报告的数字不同？** 原报告用另一批样本，每项都用该次运行的对象阶段耗时和命中数计算。例如：

- [SQLite 写 step](results/sb12-layers/diagnostic.tsv#L183)：38.878 s × 80,050 ÷ 116,912 ≈ **26.62 s**，占当次[完整写入](results/sb12-layers/diagnostic.tsv#L163) 45.00 s 的 **59.2%**。
- [DuckDB 读取列](results/sb12-layers/recheck.tsv#L20)：39.216 s × 47,418 ÷ 128,652 ≈ **14.45 s**。

以下各行在**同一次运行**中同时启用 M6、M7。原脚本使用[逐次输出的 M7](sb12_probe.h#L59)，[查询接口](build_sb12_probe.py#L105)分别计 Prepare、Execute、Fetch，[刷新](build_sb12_probe.py#L129)还区分空批和非空批。每次写日志在该次 M7 停表后，但仍在 M6 标记和 M1 命令内。

| DuckDB 操作 | 采样估计（M6） | 直接计时合计（M7） | 估计值相对直接计时 |
|---|---:|---:|---:|
| [读：Prepare + Execute + Fetch](results/sb12-layers/recheck.tsv#L19) | 4.202 s | 4.139 s | +1.53% |
| [写：全部 Flush](results/sb12-layers/diagnostic.tsv#L103)（6,723 次非空 + 105 次空） | 27.727 s | 27.533 s | +0.71% |

两种方法对这两项的判断接近，但**上表差值不是探针开销**。两者都在带探针的进程中，采样范围还包括计时器和日志等工作。不能据此推断所有类别误差都小于 2%，也不能把两列相加。

**cherry13 上的计时开销微测**（固定 CPU 2，`g++ -O3`，不执行 SQL）：

| 单独测什么 | 对照方式 | 新增耗时 |
|---|---|---:|
| [阶段计时](../../idb/edadb_stage_timing.h#L44) | 模拟一次读命令的 1 个 Session、2 个阶段、17 个明细，含统计输出；开关各 7 组，每组 2,000 次 | 中位数由 0.105 增至 11.688 µs，增加约 **11.58 µs/命令** |
| [高频状态标记](sb12_probe.h#L21) | 同一循环加或不加 `Scope(Column)`，两边均运行采样线程；8 组交替配对，每组 68,619,656 次 | 配对差中位数 **116.10 ms/组**，约 **1.69 ns/次** |

第二项只测计数和状态切换，不含采样线程本身的开销。衡量整条命令的变化，用同一后端的 **(带探针 M1 ÷ 不带探针 M1 − 1) × 100%**，而不是相减两种探针各自报出的接口时间。要判断差异是否稳定，还需轮换运行顺序并重复配对。

**其他系统怎样处理这个问题？** [Oracle ASH](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-ACTIVE_SESSION_HISTORY.html) 每秒采集活跃会话的运行或等待状态，与这里按状态采样的思路相似，但采样对象和间隔不同。[GNU gprof](https://sourceware.org/binutils/docs/gprof/Sampling-Error.html) 说明了低命中数的误差：短操作即使执行过，也可能一次都没采到。[PostgreSQL 的计时开销实验](https://www.postgresql.org/docs/17/pgtesttiming.html)中，同一条 10 万行计数查询从 9.8 ms 增至带 `EXPLAIN ANALYZE` 的 16.6 ms。这说明高频计时可能改变被测时间，不能把该增幅套用到 EDADB。

</details>
