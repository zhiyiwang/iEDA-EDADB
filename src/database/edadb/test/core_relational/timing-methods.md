# iEDA + EDADB：PK/FK 读写计时方法（M1–M9）

本文只说明**在哪里计时、计了什么、如何计算**。实验配置和实测结果见 [Superblue12](superblue12-layers.md) 和 [ISPD19 test10](ispd19-test10-layers.md)。

**两份报告使用相同的章节和计时边界。** 先用 [M1](#m1) 计原版完整命令，[M2](#m2) 拆分同一次运行。再用 [M9](#m9) 比较另跑的诊断版本：其中 [M3](#m3) 在 iEDA 内计对象恢复的三步，[M4](#m4) 在独立程序中计 SQL 重放。**M9 是对照方法，不是多出来的一段时间。**

| 计时内容 | 程序、方法与样本字段 | Superblue12 | ISPD19 test10 |
|:---|:---|:---|:---|
| 完整读写与原生文本对照 | 原版 Tcl，[M1](#m1)：`original.tsv` 的 `read_ns` / `write_ns` | [§1](superblue12-layers.md#sec-1) | [§1](ispd19-test10-layers.md#sec-1) |
| 完整读取中，adapter 和各类对象占多少 | 同次运行，[M1](#m1) 计总时间，[M2](#m2) 计阶段，见 `stages.tsv` | [§2.1](superblue12-layers.md#sec-2-1) | [§2.1](ispd19-test10-layers.md#sec-2-1) |
| adapter 返回后，三步后处理各用多久 | [M9 整库 R4 / R5](#m9-post)：`commands.tsv` 中对照 M1、M2 与 R5 三次直接计时 | [§2.2](superblue12-layers.md#sec-2-2) | [§2.2](ispd19-test10-layers.md#sec-2-2) |
| 读取 Shadow、排序和恢复 iDB | 诊断版 R5，[M3](#m3)：`families.tsv` 中 `case=r5` 的三段时间 | [§2.3](superblue12-layers.md#sec-2-3) | [§2.3](ispd19-test10-layers.md#sec-2-3) |
| 逐步恢复 Net 和 Instance | [M9 R 组](#m9-stops)：同类、不同停止点的 `window_ns` | [§2.4](superblue12-layers.md#sec-2-4) | [§2.4](ispd19-test10-layers.md#sec-2-4) |
| 不生成 Shadow，只查询和取字段 | [M4](#m4) 独立程序 + [M9 D 组](#m9-db)：`db.tsv` 的 `read_s`，含 `sql.tsv` 单条耗时 | [§2.5](superblue12-layers.md#sec-2-5) | [§2.5](ispd19-test10-layers.md#sec-2-5) |
| 读取和保留实例引脚引用 | [M9 N 组](#m9-pins)：只改 Net R2 中一处，用 `load_ns` 比较 | [§2.6.1](superblue12-layers.md#sec-2-6-1) | [§2.6.1](ispd19-test10-layers.md#sec-2-6-1) |
| 列向量直读是否缩短完整命令 | [M9 向量对照](#m9-vector)：M4 比整组 SQL，M1 比整条 `edadb_read`，分别计算 | [§2.6.2](superblue12-layers.md#sec-2-6-2) | [§2.6.2](ispd19-test10-layers.md#sec-2-6-2) |
| 诊断版与原版的完整读取差异 | [M9 核验](#m9-check)：三次独立运行都取 M1 | [§2.7](superblue12-layers.md#sec-2-7) | [§2.7](ispd19-test10-layers.md#sec-2-7) |
| 写入各阶段占比、两库写入差距 | [M2](#m2) 分段：先除以本库 M1，再单独比较同轮两库差值 | [§3.1](superblue12-layers.md#sec-3-1) · [§3.2](superblue12-layers.md#sec-3-2) | [§3.1](ispd19-test10-layers.md#sec-3-1) · [§3.2](ispd19-test10-layers.md#sec-3-2) |
| 核验样本并复算 | 同轮、同后端核对指纹、计数和分段加总，再复算配对结果 | [§4](superblue12-layers.md#sec-4) | [§4](ispd19-test10-layers.md#sec-4) |

**仅历史诊断使用**：[M5](#m5) 测已取回的数据块，[M6](#m6) 采样估时，[M7](#m7) 逐调用计时，[M8](#m8) 跟踪文件同步。两份报告本批均未用这些方法，不能用旧的接口计时拆本批的 `COMMIT`。

## 正式对照：同一次运行，外层计命令，内层计阶段

<a id="sb12-config" name="sb12-config"></a>

### 如何保持可比

- **构建**：[从头编译](build_sb12_clean.sh)两个 Release 后端，先建 `iir` 再建 `iEDA`。[诊断版](run_sb12_clean.sh)复用同批对应后端的编译参数、静态库和链接参数，只重编改动的单元并重新链接。
- **运行**：[同一调度脚本](run_sb12_clean.sh#L107) 用 [`taskset -c 2`](https://man7.org/linux/man-pages/man1/taskset.1.html) 固定逻辑 CPU，串行执行，不主动清缓存。每轮原版写新库，各读法复用同轮、同后端的库。配置与输入见 [SB12](superblue12-layers.md#experiment-setup) 和 [test10](ispd19-test10-layers.md#experiment-setup)。
- **统计**：同一次运行内拆分时间；不同版本按后端、轮次配对。先逐轮求和、求差或求比，再分别取中位数。只有计时范围相同的版本才比较快慢。

<a id="m1" name="m1"></a>

### M1 完整命令耗时

**对应实验**：[SB12 §1 完整读写](superblue12-layers.md#sec-1) · [test10 §1 完整读写](ispd19-test10-layers.md#sec-1)。

**原版 iEDA，不改 C++ 代码。** 两套设计都由 [`physical_roundtrip.sh`](physical_roundtrip.sh#L32) 启动 iEDA，执行同一份 [Tcl](physical_roundtrip.tcl#L8)。先加载 LEF：SB12 依次读 `tech.lef`、`cells.lef`；test10 只读合并的 `tech.lef`。[`timed`](physical_roundtrip.tcl#L1) 在目标命令前后各读一次时钟，算完差值再输出：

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

**如何入表？** `ELAPSED_US` 是命令耗时（µs），乘 1,000 写入 `original.tsv` 的 `read_ns` 或 `write_ns`，展示时除以 10⁹ 得秒。文本取 `route=native`，`reopened` 只做校验。[SB12 样本](results/sb12-layers/paired/original.tsv) · [test10 样本](results/ispd19-test10-layers/clean-paired/original.tsv)

<a id="m2" name="m2"></a>

### M2 阶段和对象耗时

**对应实验**：SB12 [§2.1 读取](superblue12-layers.md#sec-2-1)、[§3.1 写入](superblue12-layers.md#sec-3-1)、[§3.2 后端差距](superblue12-layers.md#sec-3-2)；test10 [§2.1 读取](ispd19-test10-layers.md#sec-2-1)、[§3.1 写入](ispd19-test10-layers.md#sec-3-1)、[§3.2 后端差距](ispd19-test10-layers.md#sec-3-2)。

**同一个 iEDA 进程，启用已有的 C++ 计时器。** [运行脚本](physical_roundtrip.sh#L21) 设置 `EDADB_STAGE_TIMING=1`，不必重新编译。每个阶段或对象类别读两次钟，不逐字段计时。阶段停表后集中输出，输出开销仍计入 M1。

三种计时器都用 [`steady_clock`](../../idb/edadb_stage_timing.h#L15)：构造时记 `start_ = Clock::now()`，离开作用域时在析构函数中算 `Clock::now() - start_`，换算为 ns。

| 计时器 | 在哪里创建，包住什么 | `edadb_stage_timing.h` 读钟位置 |
|---|---|---|
| `Session` | [`def_read_edadb.cpp:137`](../../../manager/builder/def_builder/def_read_edadb.cpp#L137) 的 `createDbFromEdadb`；[`def_write_edadb.cpp:67`](../../../manager/builder/def_builder/def_write_edadb.cpp#L67) 的 `writeDb2Edadb` | [`53: 开始`](../../idb/edadb_stage_timing.h#L53) → [`62: 结束`](../../idb/edadb_stage_timing.h#L62) |
| `ScopedTimer` | 读：[开库](../../../manager/builder/def_builder/def_read_edadb.cpp#L146)、[读对象](../../../manager/builder/def_builder/def_read_edadb.cpp#L166)；写：[开库](../../idb/edadb_idb_init.cpp#L147)、[建表事务](../../idb/edadb_idb_init.cpp#L161)、[设计事务](../../../manager/builder/def_builder/def_write_edadb.cpp#L92) | [`100: 开始`](../../idb/edadb_stage_timing.h#L100) → [`108: 累加`](../../idb/edadb_stage_timing.h#L108) |
| `DetailTimer` | `profileAdapterPhase` 包住单次调用，如 [读 Net](../../../manager/builder/def_builder/def_read_edadb.cpp#L221)、[写 Net](../../../manager/builder/def_builder/def_write_edadb.cpp#L201)、[提交设计事务](../../../manager/builder/def_builder/def_write_edadb.cpp#L140) | [`135: 开始`](../../idb/edadb_stage_timing.h#L135) → [`141: 累加并计次`](../../idb/edadb_stage_timing.h#L141) |

**例：一次计完全部普通网及子对象。** 在 `def_read_edadb.cpp` 中，[第 221 行](../../../manager/builder/def_builder/def_read_edadb.cpp#L221)的 [`CHECK_READ_PROFILE`](../../../manager/builder/def_builder/def_read_edadb.cpp#L186) 调用 `profileAdapterPhase`。它在[第 28 行](../../../manager/builder/def_builder/def_read_edadb.cpp#L28)创建 `DetailTimer`，再经[第 40 行](../../../manager/builder/def_builder/def_read_edadb.cpp#L40)执行 [`readIdbNet()`](../../../manager/builder/def_builder/def_read_edadb.cpp#L851)，返回时析构停表。`Session` 最后统一输出 [`EDADB_STAGE` 和 `EDADB_DETAIL`](../../idb/edadb_stage_timing.h#L72)。

**如何与 M1 对应？** [汇总脚本](summarize_sb12_layers.py#L34)把同一轮、同一后端的 M1 写入 `stages.tsv` 的 `total_ns`（[SB12](results/sb12-layers/paired/stages.tsv) · [test10](results/ispd19-test10-layers/clean-paired/stages.tsv)）。`mode=read` 对应 `read_ns`，`mode=write` 对应 `write_ns`。M2 的 `Session` 已包含在 M1 中。

- **读**：`Session = init_ns + roots_ns + inside_other_ns`。**写**：还包括 `schema_ns + begin_ns + commit_ns`。其中 `roots_ns` 是 15 类对象的计时之和，`inside_other_ns` 是会话内未归入这些阶段的差额。
- **会话外**：`outside_ns = total_ns − Session`。读时包括 [Builder 的准备、三步后处理和返回](../../../manager/builder/builder.cpp#L345)等。要知道三步各用多久，见 [M9 的 R5](#m9-post)。
- **阶段占比（§2.1、§3.1）**：同轮本库 `Net_ns / total_ns` 是 Net 占完整命令的比例；`Net_ns / roots_ns` 才是它占 15 类合计的比例。不要把 Net 再加到 15 类合计上。
- **差距占比（§1、§3.2）**：每轮先算两库差值，再除以同轮完整命令差值，最后取中位数。例如提交差距占比为 `(DuckDB.commit_ns − SQLite.commit_ns) / (DuckDB.total_ns − SQLite.total_ns)`，不是 DuckDB 自身提交占比。总差为零时比例无定义。

## 读取诊断：分别测对象恢复、整组查询和块内取值

<a id="m3" name="m3"></a>

### M3 读取 Shadow 与恢复 iDB

**对应实验**：[SB12 §2.3](superblue12-layers.md#sec-2-3) · [test10 §2.3](ispd19-test10-layers.md#sec-2-3)。两者都用 [M9 的 R5](#m9-post) 做完整读取，M3 在同一进程内拆分 Net 和 Instance。

**本次使用重新编译的 iEDA 诊断版 R5。** [构建脚本](build_sb12_probe.py#L435)在源码副本中加入计时，仍执行完整的 `edadb_read`。R5 和原版分别运行，不能把 R5 的三段时间从原版 M2 中扣除。

在 `def_read_edadb.cpp` 的 [`readShadowFamily` 有序读取分支](../../../manager/builder/def_builder/def_read_edadb.cpp#L100)，分别计读取、排序和恢复。以[普通 Net](../../../manager/builder/def_builder/def_read_edadb.cpp#L873) 为例，每段计的是**全部普通网**的耗时，不逐网计时。

**怎么计时？** 用 [C++ 单调时钟 `steady_clock`](sb12_stops.h#L27) 记录经过的时间，包含等待，不受系统日期调整影响。在[创建游标前](build_sb12_probe.py#L441)、[读完](build_sb12_probe.py#L452)、[排完序](build_sb12_probe.py#L458)和[恢复完成](build_sb12_probe.py#L464)各读一次钟。相邻时刻相减，[换算为纳秒并输出 `M9_STOP`](sb12_stops.h#L102)。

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

**计时范围**：在 `families.tsv`（[SB12](results/sb12-layers/paired/families.tsv) · [test10](results/ispd19-test10-layers/clean-paired/families.tsv)）中选 `case=r5`、`family=Net` 或 `Instance`。`window_ns = load_ns + sort_ns + restore_ns`，三段占比以此为分母。M2 的 `root_ns` 计整个类别的处理函数，还包括三段外的准备和清理。不要用 R3 − R2 代替直接计得的 `sort_ns`。

<a id="m4" name="m4"></a>

### M4 独立重放 SELECT

**对应实验**：[SB12 §2.5](superblue12-layers.md#sec-2-5) · [test10 §2.5](ispd19-test10-layers.md#sec-2-5)。M4 计相同查询清单的执行时间，[M9 D 组](#m9-db)改变读取方式；性能版与带摘要的校验版分开运行。

**独立 C++ 程序，不启动 iEDA。** [编译性能版和校验版](run_sb12_clean.sh#L52)，[分开运行](run_sb12_paired.py#L91)。性能版逐条重放同后端的 SELECT（[SB12 34 条](results/sb12-layers/paired/sql/1-duckdb.sql)、[test10 36 条](results/ispd19-test10-layers/clean-paired/sql/1-duckdb.sql)），核对行数，不算字段摘要，不生成 Shadow 或 iDB。每条 SQL 的计时已包含在整组耗时中。

1. [`sb12_db_read.cpp:278`](sb12_db_read.cpp#L278)：开库、配置后执行 `ready = Clock::now()`。
2. [逐条执行](sb12_db_read.cpp#L261)：SQLite 调 `sqlite3_prepare_v2 → sqlite3_step`；DuckDB 调 `Prepare → Execute → Fetch`。`cursor` 只数行，`scalar` 逐格用 [`sqlite3_column_*`](sb12_db_read.cpp#L188) 或 [`GetValue`](sb12_db_read.cpp#L162) 取值，`vector` 按块逐列[取值](sb12_db_read.cpp#L155)（仅 DuckDB）。每种模式单独运行。
3. [`sb12_db_read.cpp:295`](sb12_db_read.cpp#L295)：核对总行数后执行 `stop = Clock::now()`，[输出](sb12_db_read.cpp#L302) `read_s = duration<double>(stop - ready).count()`，单位秒。

[历史 test10 §2.4](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/ispd19-test10-layers.md#sec-2-4) 另有 [`file` 对照](sb12_db_read.cpp#L279)，只把数据库文件顺序读入缓冲区，不执行 SQL，本批不使用。

**如何折算每个值的代价？** 在 `db.tsv`（[SB12](results/sb12-layers/paired/db.tsv) · [test10](results/ispd19-test10-layers/clean-paired/db.tsv)）取同轮、同后端的 `scalar` 或 `vector`，计算 `(该版 read_s − cursor 的 read_s) × 10⁹ / cells`，单位 ns/值。`cells` 是查询返回的字段数，含 NULL，不是库内所有表的字段数。差值包含判空、取值、转换和计数等操作，不是单次 API 的延迟。

<a id="m5" name="m5"></a>

### M5 DuckDB 块内取值

**对应实验**：[历史 SB12 §2.3 DuckDB 块内取值对照](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-2-3) · [历史 test10 §2.5 DuckDB 块内取值对照](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/ispd19-test10-layers.md#sec-2-5)。

**独立 C++ 程序 [`check`](sb12_chunk/check.cpp#L165)，仅测 DuckDB，不启动 iEDA。** 与 M4 不同，SQL 执行和 [`Fetch()` 取回结果块](sb12_chunk/check.cpp#L197)都在计时区间外。每块只取一次，四种读法共用该块，分别计取值和校验。每块每种读法只计一次，不逐字段读钟。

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

**计时范围**：同一读法的各块耗时求和，除以处理的字段总数，得到块内取值和校验的平均耗时。不含执行 SQL 和取回结果块，不能从另一次运行的 M4 直接扣除。

## 接口诊断：哪些是估算，哪些是直接计时？

[SB12](run_sb12_probe.sh#L11) 和 [test10](run_test10_layers.py#L112) 的原混合诊断对高频操作采样（M6），同时对部分 DuckDB 接口逐次计时（M7）。仅 SB12 另做了基线、仅 M6、仅 M7 三组对照，分别见 [历史 §2.4 读取接口](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-2-4) 和 [历史 §3.2.2 写入接口](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-3-2-2)。这三组不启用 M8。

<a id="m6" name="m6"></a>

### M6 按操作采样估时

**对应实验**：

- SB12：[历史 §2.4 读取接口：M6、M7 与 M9 对照](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-2-4) 和 [历史 §3.2.2 写入接口：M6 与 M7 对照](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-3-2-2)，看 B 组和「M6 估算」列。[历史 §3.2 写入操作拆分](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-3-2) 中的 SQLite `step` 等也是采样估算。
- 历史 test10：[§2.3 读取操作拆分](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/ispd19-test10-layers.md#sec-2-3)（取列、组装等）、[§3.2 写入操作拆分](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/ispd19-test10-layers.md#sec-3-2)（绑定、追加等）。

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

**估算范围**：用本次 [M2](#m2) 的 `roots_ns` 乘以命中占比，不用整个 Tcl 命令作乘数。采样时线程也可能正在等待，估算的是这一操作占用的墙钟时间，不是 CPU 执行时间。

<a id="m7" name="m7"></a>

### M7 逐次计时

**对应实验**：

- SB12：[历史 §2.4 读取接口：M6、M7 与 M9 对照](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-2-4) 和 [历史 §3.2.2 写入接口：M6 与 M7 对照](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-3-2-2)，看 C 组和「M7 累计」列。[历史 §3.2 写入操作拆分](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-3-2) 的混合诊断只对 DuckDB 非空 `Flush` 逐次计时。
- 历史 test10：[§2.3 读取操作拆分](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/ispd19-test10-layers.md#sec-2-3)（DuckDB `Execute`、`Fetch`）、[§3.2 写入操作拆分](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/ispd19-test10-layers.md#sec-3-2)（DuckDB 非空 `Flush`）。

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

**为什么扣除子调用？** 例如 core 遍历期间调用了 SQLite，内层时间已记给 SQLite，[计时器](sb12_probe.h#L68)只把剩余时间记给 core，以免重复。[统一输出](sb12_probe.h#L89)避免逐次写日志，但读钟与记账仍有成本。探针开销要用[完整命令对照](#m6-m7)衡量。

<a id="m8" name="m8"></a>

### M8 跟踪文件同步

**对应实验**：[历史 SB12 §3.3 提交与文件同步](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-3-3) · [历史 test10 §3.3 提交与文件同步](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/ispd19-test10-layers.md#sec-3-3)。

**在 iEDA 写进程外运行 `strace`，不为 M8 额外改源码。** [SB12 用 `TRACE_SYNC=1`](run_sb12_probe.sh#L20)，[test10 写入诊断用 `trace=True`](run_test10_layers.py#L119)。两者都在启动诊断版 iEDA 前加 [`strace -f -qq --seccomp-bpf -e trace=fsync,fdatasync -yy -ttt -T`](run_test10_layers.py#L29)。跟踪和写日志可能扰动进程，未单独量化。

`-T` 记录每次系统调用从进入到返回的秒数。[`summarize_sb12_layers.py`](summarize_sb12_layers.py#L110) 提取成功返回行尾的 `= 0 <秒数>` [求和](summarize_sb12_layers.py#L113)，不取行首时间戳。多线程调用若重叠，累计值不等于实际停顿时间。

**不要把同步总时间当作提交时间。** M8 覆盖整个写进程；M2 的设计事务提交只包住 `commitTransaction()`。只有同步调用发生在这段区间内，才可能解释这次提交的耗时。

<a id="m9" name="m9"></a>

## M9 读取消融：在同一条路径上少做一步

**按报告顺序读：完整诊断 R5 → 单类 R → 独立 SQL D → 引脚引用 N → 完整读取验证。** [每轮](run_sb12_paired.py#L104)用原版写新库，再让各版在不同进程中读同一份库。以下是分析顺序，不是程序的执行顺序。比较时固定设计、后端、轮次和计时范围。

**R、D、N 不是连续的三段。** R 在 iEDA 中交织推进父子游标；D 独立重放 SQL；N 只改 Net R2 中的一处处理。R 减 D 不是 ORM 独占耗时，N 的时间不能再加到 R 上。

| 对照项 | [SB12 的 SQL](results/sb12-layers/paired/sql/1-duckdb.sql) | [test10 的 SQL](results/ispd19-test10-layers/clean-paired/sql/1-duckdb.sql) |
|:---|:---|:---|
| 全部 SELECT | 34 条 | 36 条 |
| Instance；单测到此停止 | 第 13 条 | 第 12 条 |
| 普通 Net 及其子表 | 第 31–34 条 | 第 29–36 条 |
| 其中：实例引脚引用 | 第 33 条 | 第 31 条 |
| 其中：普通网布线 | 第 34 条 Wire 无记录 | 第 32–36 条：Wire、Segment、ViaRef、虚拟点下标、Point |

复算入口：[SB12 §4](superblue12-layers.md#sec-4) · [test10 §4](ispd19-test10-layers.md#sec-4)。[历史 A/B/C 对照](#m9-probes)只用来评估 M6/M7 的代价，不属于本批五轮。

<a id="m9-post" name="m9-post"></a>

### 整库 R4 / R5：后处理用整条命令对照

**对应实验**：[SB12 §2.2](superblue12-layers.md#sec-2-2) · [test10 §2.2](ispd19-test10-layers.md#sec-2-2)。**R4、R5 是实验版本，`Session` 是 adapter 的计时器。** 两版都恢复 15 类对象，都在 [`createDbFromEdadb()` 返回时](../../../manager/builder/def_builder/def_read_edadb.cpp#L175)停止 [`Session`](../../idb/edadb_stage_timing.h#L62)。之后 [Builder 才判断是否提前返回](build_sb12_probe.py#L472)，因此“R5 adapter 内”不含三步后处理。

下面按调用顺序标出两个计时范围（伪代码，仅比较 R4 和 R5）：

```text
Tcl 开始计时，调用 edadb_read                    ← M1 开始
    buildDefFromEdadb()
        准备 iDB 设计
        createDbFromEdadb()
            Session timing("read")              ← M2：adapter 开始
            initReadDb()                        // 开库、初始化表映射
            createDbByEdadb()                   // 读取并恢复 15 类对象
            return true                         ← Session 析构，adapter 停表（command_ns）

        if (mode != "r5") return _def_service   ← R4：跳过后处理，返回
        buildNet()                              // R5：处理网和引脚
        buildBus()                              // R5：组织总线
        log()                                   // R5：输出设计统计
        return _def_service                     ← R5：完成后处理，返回
edadb_read 返回 Tcl                             ← M1 停表（total_ns）
```

**后处理怎么测？** 整库 R4 和单类 R4 取自同一进程，但前者计完整命令，后者只计目标类。这里用两种方法核对：

- **消融**：用 `commands.tsv`（[SB12](results/sb12-layers/paired/commands.tsv) · [test10](results/ispd19-test10-layers/clean-paired/commands.tsv)）的 `total_ns` 算 R5 − R4。它来自 [M1](#m1) 的 Tcl 微秒数乘 1,000，不是 C++ 的 `command_ns`，也不减单类 `window_ns`。
- **直接计时**：R5 用 [`post()`](sb12_stops.h#L134) 分别在三个调用前后读钟。同轮先加 `buildNet_ns + buildBus_ns + log_ns`，多轮时再取中位数。

**整条命令怎样核对？** §2.2 的 adapter 外 = `total_ns − command_ns`。在 `commands.tsv` 中，用 `command_ns − init_ns − roots_ns` 求 adapter 内其余时间。下面是[汇总脚本](summarize_sb12_stops.py#L25)进一步拆细的 `summary.tsv`：`full.r5` 用三段之和替换整个类别，三段外的时间转入 `inside_other`；`outside` 也已扣除三步后处理。**不要把这两个剩余量当成 §2.2 的原始分段。**

| 同一条 `edadb_read` 内 | 消融构建的无探针版 baseline | 诊断 R5 |
|---|---|---|
| 数据库初始化 | M2 的 `init`，含 helper 设置 | 同左 |
| Instance、普通 Net | M2 分别记录完整对象族 | 每类分为读入、排序、恢复 |
| 其余 13 类 | 其余根计时合计 | 同左 |
| `inside_other` | M2 命令减初始化与 15 类耗时 | 另含两类计时窗口以外的准备和清理 |
| 会话外时间 | M1 − `Session`，含三项后处理 | 三项后处理分别计时，剩余差额记为 `outside` |

每个进程内，各项之和等于该进程的 M1。`inside_other` 和 `outside` 是相减所得，不是独立计时。R5 − baseline 衡量诊断路径的整体净影响，不能当作某一个探针的代价。

<a id="m9-stops" name="m9-stops"></a>

### R0–R5：各版本的执行内容与区别

**对应实验**：[SB12 §2.4](superblue12-layers.md#sec-2-4) · [test10 §2.4](ispd19-test10-layers.md#sec-2-4)。R1 已填好 Shadow（临时 C++ 对象），每读完一条网就释放它；R2 则保留所有网的 Shadow。

以[普通 Net](../../../manager/builder/def_builder/def_read_edadb.cpp#L873) 为例，各版都遍历该设计的全部普通网及相应子表。以下每一行是一次独立运行，不是同一次运行的六段时间。

| 版本 | 执行内容 | 相比上一版增加或改变的操作 |
|---|---|---|
| R0 | 游标遍历，匹配父子键，分别统计网、引脚引用及布线记录数 | 基线：只取匹配所需的键，不填属性和子列表 |
| R1 | 取全部映射字段，填好网及其引脚引用、布线列表后逐条释放 | 取值、类型转换、填充对象、构造并释放列表 |
| R2 | 将全部 Shadow 保存在内存中的 `vector` 里 | 保留对象，不再逐条释放 |
| R3 | 用 `stable_sort` 按 `_order_sd` 排序全部 Shadow | 从网名顺序恢复到原设计顺序 |
| R4 | 调用 `fromShadow()` 恢复 iDB 对象 | 创建网、关联已有引脚、重建布线，逐条释放 Shadow |
| [R5](#m9-post) | 全部 15 类对象恢复后，执行 `buildNet()`、`buildBus()`、`log()` | 整库后处理 |

R0 在 C++ 中逐条计数，不执行 SQL `COUNT(*)`：每读完一条网就 [`++count`](sb12_stops.h#L80)，每匹配一条实例引脚或顶层引脚引用就分别 [`++refs`](build_sb12_probe.py#L415) 或 [`++io`](build_sb12_probe.py#L428)。

**读完一行不等于取出每个值。** 例如实例引脚引用（[SB12 第 33 条](results/sb12-layers/paired/sql/1-duckdb.sql#L33) / [test10 第 31 条](results/ispd19-test10-layers/clean-paired/sql/1-duckdb.sql#L31)）返回序号 `0`、实例 `U1`、引脚 `A`、所属网 `n1`。R0 只用 `n1` 判断归属；R1 还取出 `0`、`U1` 和 `A`，填入引脚列表。两版的 SQL 没变。

**test10 还要遍历布线。** [Net R0](build_sb12_probe.py#L383) 跳过网、Wire 和 Segment 的属性，仍为 Wire 和 Segment 创建临时对象，沿父键继续匹配下级记录。[叶子行计数后返回](build_sb12_probe.py#L403)，外层游标继续。R1 起恢复完整布线。每次测 Net 都[核对五类子记录数](results/ispd19-test10-layers/clean-paired/commands.tsv)，计数开销包含在诊断时间里。

**时间差怎么看？** R1 − R0 包括取值、填对象、建列表和释放，不只是取列。R2 − R1 比较全部保留与逐条释放，R2、R3 停表时列表还在内存中。R0–R4 比同一类对象的时间；R5 − R4 必须比两次**完整命令**的时间。

单测 Instance 时，只计全部实例（[SB12 第 13 条](results/sb12-layers/paired/sql/1-duckdb.sql#L13) / [test10 第 12 条](results/ispd19-test10-layers/clean-paired/sql/1-duckdb.sql#L12)），不读 Net。Instance 没有子表要匹配，R0 只逐行推进并计数。单测 Net 时，前 14 类已正常恢复，耗时不算入 Net。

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

无探针重链接版 `baseline` 只用 [M1](#m1) / [M2](#m2) 计时。新版在 [iEDA 有序读取分支](../../../manager/builder/def_builder/def_read_edadb.cpp#L100)的临时副本中[插入停止点](build_sb12_probe.py#L438)，旧版另写了读取循环。SQLite 用 [`sqlite3_step`](../../core/include/edadb/backend/sqlite/DbStatement4Sqlite.h#L384) 逐行推进，DuckDB 用 [`Fetch`](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L124) 取块后逐行推进。

[构建脚本](build_sb12_probe.py#L377)单独编译 `inst0` 和 `net0`，在 `readNext` 内跳过属性和列表填充。R1–R5 共用 `stages`，按 `SB12_STOP` [为每一类选择一次模板](sb12_stops.h#L113)。例如 `net2` 对 Instance 用 `Stop=4`，对 Net 用 `Stop=2`。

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

单类样本（[SB12](results/sb12-layers/paired/families.tsv) · [test10](results/ispd19-test10-layers/clean-paired/families.tsv)）中，`case` 是[运行参数](run_sb12_stops.py#L152)（`inst0`–`inst3`、`net0`–`net3`、`r4`、`r5`），`family` 是计时对象，`stage` 是该类的停止位置。看 Net R2 就选 `case=net2, family=Net, stage=2`。`r4` 和 `r5` 的 Net 都到 `stage=4`。

[单类时间](run_sb12_stops.py#L115) `window_ns = load_ns + sort_ns + restore_ns`，分别是读入、排序、恢复，未执行的段记 0。[网内引脚排序](../../idb/shadow/shadow_idb_net.h#L460)算在恢复中。`root_ns` 还含外层准备、退出和清理。[汇总表](summarize_sb12_stops.py#L210)的 R3、R4 行 `direct_s` 来自同一次 R4；看完整读取的分段用 `full.r5`。

[编译开关](build_sb12_probe.py#L211)只影响 R/N 诊断版（含 R5 和 vector），不改变 D 组：

- `perf` 默认不算字段哈希。R1、N1 对即将释放的对象用[编译器屏障](sb12_stops.h#L54)，R2、R3 只对整张列表用一次，R4、R5 正常恢复 iDB。
- `verify` 在计时内对[根对象](sb12_stops.h#L82)和[引脚引用](sb12_stops.h#L62)的部分字段计算摘要，运行后比较。两版均检查 SQL、行数、顺序和计时边界，完整读取还在计时后比对 DEF。两种模式的耗时不混算。

</details>

<a id="m9-db" name="m9-db"></a>

### D0–D4：独立程序重放，不启动 iEDA

**对应实验**：[SB12 §2.5](superblue12-layers.md#sec-2-5) · [test10 §2.5](ispd19-test10-layers.md#sec-2-5)。[M4](#m4) 的独立程序 [`sb12_db_read.cpp`](sb12_db_read.cpp#L214) 不生成 Shadow。编译两版：性能版关字段摘要，校验版开摘要。[运行参数](sb12_db_read.cpp#L286)选择取值方式，每次从第 1 条 SQL 开始。

| 阶段 / 参数 | SQLite 执行到哪里 | DuckDB 执行到哪里 |
|---|---|---|
| D0 `prepare` | `sqlite3_prepare_v2` 后释放语句，不调用 `step` | `Prepare` 后释放语句，不调用 `Execute` |
| D1 `cursor` | `sqlite3_step` 到 `SQLITE_DONE`，只数行 | `Execute(params, false)` 后反复 `Fetch`，只数结果块中的行 |
| D2 `nulls` | 逐格调用 `sqlite3_column_type`，统计 NULL | 逐格调用 `GetValue` 构造临时值，再用 `IsNull` 统计 NULL |
| D3 `borrowed` | 取值，文本用 `string_view` 引用 `sqlite3_column_text` 返回的字节 | 取值，文本用 `StringValue::Get` 引用临时值内的字符串 |
| D4 `scalar` | 同 D3，文本改为构造 `std::string` | 同 D3，文本改为 `GetValue<std::string>()` |
| `vector`（替代 D4） | 未测 | `ToUnifiedFormat` → `GetData<T>`，按块逐列取值，文本用 `GetString()` |

**计时。** 开库、配置之后[记起点](sb12_db_read.cpp#L278)，处理完所有语句、核对行数后[记终点](sb12_db_read.cpp#L295)。整组取 `db.tsv` 的 `read_s`（秒）。单条查询在 [`readQuery` 前后](sb12_db_read.cpp#L260)读钟，取 `sql.tsv` 的 `elapsed_ns`（纳秒），已包含在整组内。比如 [test10 第 33 条](results/ispd19-test10-layers/clean-paired/sql/1-duckdb.sql#L33)是 Segment，按 `backend`、`round`、`variant` 和 `query=33` 找[这次查询](results/ispd19-test10-layers/clean-paired/sql.tsv)，不是 SB12 的引脚引用。

- **性能版**：定义 [`SB12_DB_PERF`](sb12_db_read.cpp#L41)，不计算字段哈希。用空内联汇编让编译器保留取出的数值或字符串地址和长度；仍统计行数、NULL 数和文本字节数。D3 不逐字节读完借用的字符串。
- **校验版**：另跑 D3、D4、DuckDB 向量版，在取值时对数值和文本字节[计算摘要](sb12_db_read.cpp#L56)。同轮开摘要减关摘要是两个版本的耗时差，不是哈希函数的独占时间。[SB12 校验样本](results/sb12-layers/paired/db-verify.tsv) · [test10 校验样本](results/ispd19-test10-layers/clean-paired/db-verify.tsv)

**怎样解释差值？** D1 − D0 包含执行、排序（如有）及取完结果；D2 − D1 在 DuckDB 还包含逐格构造 `Value`；D3 − D2 包含取值和转换；D4 − D3 对比两种文本取法。D 的 `vector` 替代 D4，不接在 D4 后面。

**核对 SQL。** [重放前](run_sb12_paired.py#L140)核对 SQL 文件的 SHA-256；[各轮读前和读后](run_sb12_paired.py#L115)比较数据库文件的 SHA-256。[iEDA 诊断版](build_sb12_probe.py#L369)在 SQLite 准备语句前、DuckDB 执行语句前记录 SELECT；[逐条比较](run_sb12_stops.py#L78)同后端的文本、顺序和数量，保留重复语句。Instance 提前停止时 SB12 比前 13 条、test10 比前 12 条；其他带停止点的诊断版分别比全部 34、36 条。D0 不执行，D1 起核对每条行数；D3、D4 和列向量版另跑校验版核对字段摘要。

<a id="m9-pins" name="m9-pins"></a>

### N0–N2：只改变实例引脚引用的处理

**对应实验**：[SB12 §2.6.1](superblue12-layers.md#sec-2-6-1) · [test10 §2.6.1](ispd19-test10-layers.md#sec-2-6-1)。[Net R2](#m9-stops) 计全部普通网的读取和暂存。N 组只改变其中的 `NetPinRef`：它记录一条网连接哪个实例的哪个 Pin（如 `U1/A`）及其顺序，不是完整的 `IdbPin` 对象。

**为什么选这个子表？** SB12 普通网没有布线，实例引脚引用是最大的子集合。test10 的最大子表是 Point，仍测引脚引用是为了对照相同的代码路径，不能用它估算布线取值的代价。

三版都保留全部网的 Shadow，照常读取网属性、顶层引脚和已有布线，在网排序前停止。唯一的变化是按网名匹配实例引脚引用（SB12 第 33 条 / test10 第 31 条）后如何处理当前记录。

| 版本 | 执行内容 | 相比上一版增加或改变的操作 |
|---|---|---|
| N0（`pin0`） | 匹配网名后只计数（`++refs`），继续读下一行 | 基线：不取顺序号、实例名和引脚名 |
| N1（`pin1`） | 取出这三列，填入临时 [`NetPinRef`](../../idb/shadow/shadow_idb_net.h#L18)，随即释放 | 取值、填充并释放一条引用 |
| N2（`net2`） | 把这三列直接填入所属网的实例引脚 `vector` | 不再逐条释放引用，改为随网一起保留 |

例如，网 `n1` 连接了 `U1/A` 和 `U2/B`。N0 计数加 2；N1 逐条读出两个连接，读完一条就释放一条；N2 把两条都留在 `n1` 的列表中。**三版都保留 `n1`，只有 N2 保留这两个连接。**

**时间差怎么看？** N1 − N0 包括取值、构造和释放临时引用；N2 − N1 比较保留列表与逐条释放的耗时差。[三版计时](summarize_sb12_stops.py#L215)都覆盖全部 Net 的读取（`load_ns = window_ns`），不是单条 SQL 耗时。**N2 与 Net R2 是同一次运行，不能把两组增量相加。**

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

[提前返回](build_sb12_probe.py#L417)只退出单行处理函数，[外层](../../core/include/edadb/DbChildReadTraversal.h#L53)继续推进子游标，不再发 SQL。三版在 `families.tsv` 中均为 [`family=Net, stage=2`](sb12_stops.h#L121)，按表中的 `case` 区分。仅校验版在 N1、N2 中对三列[计算摘要](sb12_stops.h#L62)。

</details>

<a id="m9-vector" name="m9-vector"></a>

### R5 / vector：只换三列取值，验证完整读取

**对应实验**：[SB12 §2.6.2](superblue12-layers.md#sec-2-6-2) · [test10 §2.6.2](ispd19-test10-layers.md#sec-2-6-2)。两行都叫 `vector`，但改动范围不同，不能共用分母。

- **独立程序（M4）**：在 `db.tsv` 中比较 `variant=scalar` 与 `variant=vector` 的 `read_s`。向量版对全部结果列使用 `ToUnifiedFormat`，不恢复 iDB。
- **完整读取（M1）**：在 `commands.tsv` 中比较 `case=r5` 与 `case=vector` 的 `total_ns`。两版按行组装对象并执行后处理。仅 `stages-vector` 对引脚引用的顺序号、实例名、引脚名使用 [`FlatVector`](build_sb12_probe.py#L334)，仍判空、复制字符串，父键与布线列不改。遇到非平坦向量或类型不匹配就报错，不是通用后端。

[配对算法](summarize_sb12_stops.py#L108)：同轮、同程序算 `新版 − 旧版`（负数表示更快）和 `(旧版 − 新版) / 旧版`（正数表示降幅），再分别取五轮中位数。[`Net.load`](summarize_sb12_stops.py#L251)只计 Net 读取与暂存，不是整条命令。

<a id="m9-check" name="m9-check"></a>

### 原版、baseline 与 R5：核对完整命令

**对应实验**：[SB12 §2.7](superblue12-layers.md#sec-2-7) · [test10 §2.7](ispd19-test10-layers.md#sec-2-7)。在同一轮、同一后端，三次独立运行都取 [M1](#m1) 的 `edadb_read`：

| 版本 | 取哪个字段 | 相比前一版的变化 |
|:---|:---|:---|
| 原版 | `original.tsv` 的 `read_ns` | 正式成绩 |
| `baseline` | `commands.tsv`，`case=baseline` 的 `total_ns` | 按诊断版的方式重编和重链接，不加停止点 |
| R5 | `commands.tsv`，`case=r5` 的 `total_ns` | 增加行数统计、SQL 记录和分段计时，仍执行完整后处理 |

[逐轮计算](summarize_sb12_stops.py#L219) `baseline − 原版`、`R5 − baseline` 和 `R5 − 原版`。这些是不同进程的净差，不能解释为某一条计时语句的代价。

<a id="m9-probes" name="m9-probes"></a>

### 历史 SB12 A / B / C：测探针本身的代价

[同一套 Release 配置](build_sb12_probe.py#L181)编译三版 iEDA。[Tcl](physical_roundtrip.tcl#L23) 加载两份 LEF 后计 `edadb_read`（M1），命令内部计阶段（M2），停表后导出 DEF。

- **A**：`--method baseline`，只开 [Ordered 和阶段计时](run_sb12_ablation.py#L29)，不插入接口探针。
- **B / C**：[在临时源码中](build_sb12_probe.py#L34)分别加 M6 采样或 M7 逐次读钟。用同轮 **B − A、C − A** 估算对完整读取的影响，不能拿 M7 的接口累计值减 M6 的估算值。

[历史 §2.4 还用独立程序核验取值探针](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/superblue12-layers.md#sec-2-4)。[同一份 C++ 编译三版](run_sb12_m9.sh#L24)，都运行 `scalar`。探针只包住 [SQLite](sb12_db_read.cpp#L185) 或 [DuckDB](sb12_db_read.cpp#L160) 的逐格取值与校验，不包住 `step` 或 `Fetch`：

- 取值与校验的净增量：**无探针 D4 − 无探针 D1**。
- 探针开销：**带探针 D4 − 无探针 D4**。M6 定义 `SB12_DB_PROBE`，M7 再定义 `SB12_DIRECT`。

<a id="m6-m7" name="m6-m7"></a>

## 如何判断 M6、M7 对性能的影响

- **看完整命令**：对同一后端、同一操作，轮换运行 A（无接口探针）、B（仅 M6）、C（仅 M7）。用 [M1 命令耗时](results/sb12-layers/methods/commands.tsv)逐轮计算 `(B / A − 1) × 100%` 和 `(C / A − 1) × 100%`。不能用 [M7 接口累计值减 M6 估算值](results/sb12-layers/methods/probes.tsv)代替。
- **看接口分布**：高频短操作优先采样，低频长操作可逐次计时核对。M6 只记录一个共享状态，不能区分多个并发执行线程；命中少时估算不稳定。M7 每次调用都要读钟，可能改变被测时间。
- **单测计时开销**：在同一循环中开关[阶段计时器](../../idb/edadb_stage_timing.h#L44)，或保持采样线程运行、只开关[操作标记](sb12_probe.h#L21)。对照组之差只反映所切换的操作，不代表整套探针的成本。

[历史单轮原始对照与微测](https://github.com/zhiyiwang/iEDA-EDADB/blob/cad270f63d40602e35fc3078eb543e51a67ab105/src/database/edadb/test/core_relational/timing-methods.md#m6-m7) · [Oracle ASH 状态采样](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-ACTIVE_SESSION_HISTORY.html) · [GNU gprof 采样误差](https://sourceware.org/binutils/docs/gprof/Sampling-Error.html) · [PostgreSQL 计时开销](https://www.postgresql.org/docs/17/pgtesttiming.html)
