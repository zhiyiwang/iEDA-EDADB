# Superblue12：PK/FK 读写分阶段计时

## 数据集与原生 iEDA 对照

下表及分层计时属于 **Appender v2、列向量优化前**的 SB12 基线。后续 [cherry13 五轮读写](results/cherry13-serial/cherry13-v3-01/summary.md)测到 P3；[P6–P13](ispd19-test10-layers.md#读取)针对带布线的 test10，未在 SB12 重测。

[ISPD 2015 Superblue12](superblue12.md#superblue12-数据集) 原始布局设计，含 1,287,037 个实例、1,293,413 条普通网、2 条特殊网和 5,908 个顶层引脚。输入为 `tech.lef`（75.12 kB）、`cells.lef`（3.79 MB）和 `floorplan.def`（155.14 MB），合计 **159.00 MB**。

| 实现（五轮中位数） | 完整读 | 完整写 |
|---|---:|---:|
| **原生 iEDA DEF 文本** | **41.59 s** | **5.85 s** |
| SQLite PK/FK，Ordered | 48.51 s | 43.91 s |
| DuckDB PK/FK，Ordered + Appender v2，1 线程 | 59.45 s | 52.51 s |

原生文本计时为 `def_init` 读取、`def_save` 写出，不额外调用 `fsync`。两份 LEF 均在计时前加载。[输入路径和配置](superblue12.md) · [五轮样本](superblue12-five-rounds-20261210.tsv) · [阶段明细](sb12-stages.tsv)

## 计时方法

每轮新建库、换进程重读。[Tcl](physical_roundtrip.tcl#L1) 记录完整命令时间，[C++ 计时器](../../idb/edadb_stage_timing.h#L15)记录各阶段。**括号内百分比 = 该项耗时 ÷ 同一后端、同轮的完整读或写耗时**，不是除以文本耗时。时间和百分比分别取中位数。

## 读取

另有 [P0 五机同库对照](relational-p0.md#superblue12布局-def15514-mb)及 [P1–P5 分步对照](relational-read.md)，不与下表跨批次计算加速比。

完整 `edadb_read` 按执行顺序分为开库、对象恢复和 iEDA 后处理。下文继续拆分耗时最多的**第 2 步**。验证用的 DEF 导出不计时。

| 执行顺序 | SQLite Ordered | DuckDB Ordered，1 线程 |
|---|---:|---:|
| 1. 开库、配置、注册表映射 | 0.43 ms（<0.01%） | 45.12 ms（0.08%） |
| **2. 查询、填充 Shadow、恢复 15 类 iDB 对象** | **31.62 s（64.8%）** | **40.21 s（67.6%）** |
| 3. iEDA 其余工作，含 buildNet、buildBus、log | 17.05 s（35.2%） | 19.44 s（32.4%） |
| **完整读** | **48.51 s（100%）** | **59.45 s（100%）** |

### 第 2 步：取数和对象恢复分别花多久？

第 2 步中，Row、Instance、Pin、Slot、普通 Net 五类占 15 类处理时间约 98.5%。下表列出这五类的两个主要操作：[从数据库填充 Shadow，再从 Shadow 恢复 iDB](../../../manager/builder/def_builder/def_read_edadb.cpp#L88)。中间的根对象排序单独计时，未并入两项。

以下两表的分母仍是**完整读，不是第 2 步**。使用[独立三轮数据](results/sb12-layers/idb-read.tsv)，固定 CPU 2，SQLite 完整读中位数 48.18 s，DuckDB 55.15 s。

| 执行顺序 | SQLite | DuckDB |
|---|---:|---:|
| **查询并取列，按父键匹配子记录，填入 Shadow** | **16.52 s（34.3%）** | **22.47 s（40.6%）** |
| 从内存创建 iDB 对象、关联 Pin、释放 Shadow，不再查询 | 14.34 s（29.9%） | 14.86 s（26.9%） |

### 只测数据库读取，不生成 Shadow

单独测试上一表第一项中的**查询和取列**：[独立程序](sb12_db_read.cpp#L117)重放 34 条 SELECT，不匹配父子对象、不生成 Shadow，不计开关库。各次 `read_bytes` 增量均为 0。

**括号内百分比 = 当前实验耗时 ÷ 同一后端、同轮的完整 `edadb_read` 耗时 × 100%。** 逐轮计算后取中位数。各行是独立实验，不是连续步骤，百分比不能相加。

| 读取方式 | 如何读取 | SQLite | DuckDB |
|---|---|---:|---:|
| **不取字段**（Cursor） | SQLite 逐行推进，DuckDB 逐块获取，只统计行数 | 8.23 s（17.1%） | 3.99 s（7.3%） |
| **按行取值**（Scalar） | 读完一行的所有字段再读下一行，逐格校验 | 12.83 s（26.6%） | 14.29 s（25.9%） |
| **按列取值**（Vector） | 每个结果块内，读完一列的所有值再读下一列，逐值校验 | 未测 | 4.59 s（8.3%） |

**平均每行、每个字段值花多久？** [每轮样本](results/sb12-layers/db-read.tsv)的 34 条查询共返回 7,485,660 行（tuple）、56,551,710 个字段值（含 NULL），平均每行 7.55 个值。

| 后端与读取方式 | 含查询 ns/行 | 含查询 ns/值 | 取值与校验增量 ns/行 | 取值与校验增量 ns/值 | 增量等效周期/值（2.30 GHz） |
|---|---:|---:|---:|---:|---:|
| SQLite 不取字段 | 1,100.1 | — | — | — | — |
| SQLite 按行取值 | 1,713.9 | 226.9 | 609.3 | **80.7** | ≈186 |
| DuckDB 不取字段 | 532.8 | — | — | — | — |
| DuckDB 按行取值 | 1,908.4 | 252.6 | 1,375.7 | **182.1** | ≈419 |
| DuckDB 按列取值 | 612.7 | 81.1 | 78.2 | **10.3** | ≈24 |

含查询耗时按行数或字段值数均摊；取值与校验增量先减去同后端、同轮“不取字段”的耗时，再均摊。均用原始耗时逐轮计算，取三轮中位数。

**每值增量等效周期 = 每值增量耗时（ns）× 2.30**，按 cherry13 的 Xeon E5-2650 v3 标称主频换算。实际频率和每周期执行的指令数都会变化，因此这不是实测周期数，也不能据此推算指令数。

DuckDB 不取字段时已需 532.8 ns/行，按列取值后为 612.7 ns/行。**这些均摊值适合比较同一批数据的处理速度**；增量包含判空、类型处理、字符串复制和摘要校验，不是一次 `GetValue` 调用的耗时。

以[SQLite 第 33 条查询](results/sb12-layers/sqlite-statements.tsv#L34)为例，一次读取全部 Net 的实例引脚引用：

```sql
SELECT "_order_sd", "instance_name", "pin_name", "iNetSD__net_name_sd"
FROM "iNetSD__instance_pin_list_sd_iNetPinRef"
ORDER BY "iNetSD__net_name_sd" COLLATE BINARY ASC, "_order_sd" COLLATE BINARY ASC;
```

| 操作 | [SQLite 接口](sb12_db_read.cpp#L140) | [DuckDB 接口](sb12_db_read.cpp#L117) |
|---|---|---|
| 准备与执行 | `sqlite3_prepare_v2`，第一次 `sqlite3_step` 开始执行 | `Prepare` → `Execute(params, false)`，参数列表为空 |
| 推进同一结果，不重新查询 | 每次 `sqlite3_step` 取一行，直到 `SQLITE_DONE` | 每次 `result->Fetch()` 取一个 DataChunk，直到无结果块 |
| 逐格取值 | `sqlite3_column_type` 判空，再用 `sqlite3_column_int64` 或 `sqlite3_column_text` 取值 | `chunk->GetValue(列, 行)`，判空后取类型化值 |
| 按块逐列取值 | 未测 | `ToUnifiedFormat` → `GetData<T>()`，按选择向量和有效位取值 |

#### DuckDB：DataChunk 已在内存里，为什么 Scalar 仍然慢？

**主要差别是每个值都要经过什么操作，而不只是先读行还是先读列。** `Fetch()` 返回的 `DataChunk` 已在内存中，但这不代表每次访问都命中 CPU 缓存。本次未测缓存命中率。

另做[三轮对照](results/sb12-layers/chunk-read.txt)：对上述 34 条查询返回的同一批结果块，[轮换四种读取方式](sb12_chunk/check.cpp#L138)。下表是**仅取值和校验**的耗时中位数，不含 SQL 执行和 `Fetch()`，四组摘要一致。

| 取值接口 | 按行遍历 | 按列遍历 |
|---|---:|---:|
| 逐格调用 `GetValue()`（Scalar） | 10.323 s | 9.098 s |
| 直接访问列向量（Vector） | **0.931 s** | **0.570 s** |

只把循环从按行改为按列，快 **1.13×**；保持按行遍历，改用列向量取值，快 **11.09×**。这是取值阶段的对照，不是完整 `edadb_read` 的加速比。

以同一个可空 `BIGINT` 列为例：

**[Scalar：每个值构造一次通用对象](sb12_db_read.cpp#L133)。** DuckDB 根据向量格式、有效位和列类型返回一个 `duckdb::Value`，调用方再判空、提取 C++ 整数。

```cpp
const auto cell = chunk->GetValue(col, row);
if (cell.IsNull()) digest.missing();
else digest.mix(cell.GetValue<int64_t>());
```

**[Vector：每个结果块只为该列准备一次访问方式](sb12_db_read.cpp#L70)。** 确认列类型后，直接读取整数数组。每行仍要通过选择向量定位元素、检查有效位并校验，但不再构造 `duckdb::Value`。

```cpp
duckdb::UnifiedVectorFormat column;
chunk->data[col].ToUnifiedFormat(chunk->size(), column);
const auto* values = column.GetData<int64_t>();
for (size_t row = 0; row < chunk->size(); ++row) {
    const auto index = column.sel->get_index(row);
    if (!column.validity.RowIsValid(index)) digest.missing();
    else digest.mix(values[index]);
}
```

参考：[DuckDB 1.5 向量格式](https://duckdb.org/docs/1.5/internals/vector#unified-vector-format) · [DuckDB 1.5.6 的 `Vector::GetValue` 实现](https://github.com/duckdb/duckdb/blob/v1.5.6/src/common/types/vector.cpp#L599-L617)

## 写入

完整 `edadb_write` 从[开新库、建表](../../idb/edadb_idb_init.cpp#L143)到[提交设计事务](../../../manager/builder/def_builder/def_write_edadb.cpp#L140)并返回。准备 iDB 的 DEF 导入和进程退出时关库不计时。下表为[五轮中位数](sb12-stages.tsv)。

| 执行顺序 | SQLite | DuckDB Appender v2，1 线程 |
|---|---:|---:|
| 1. 开库与配置 | 0.22 ms（<0.01%） | 65.45 ms（0.12%） |
| 2. 建表、创建约束并提交 | 87.85 ms（0.20%） | 55.78 ms（0.11%） |
| 3. 开始设计事务 | 0.013 ms（<0.01%） | 0.189 ms（<0.01%） |
| **4. 15 类对象转换、写入和尾批刷新** | **38.44 s（87.5%）** | **38.58 s（73.0%）** |
| **5. 提交设计事务** | **5.40 s（12.3%）** | **13.94 s（26.8%）** |
| **完整写** | **43.91 s（100%）** | **52.51 s（100%）** |

**两库最耗时的都是第 4 步，但速度差距主要在第 5 步。** 逐轮用 DuckDB 减 SQLite 再取中位数：完整写多 **8.83 s**，写对象多 **0.065 s**，提交多 **8.47 s**。五轮中 DuckDB 提交均较慢，写对象则各有快慢。各项中位数不能直接相加。

### 第 4 步：哪些对象最耗时？

按[15 类根对象](../../../manager/builder/def_builder/def_write_edadb.cpp#L156)拆分，每类包含其子表写入。括号仍以同轮**完整写**为分母。

| 写入对象（五轮中位数） | SQLite | DuckDB |
|---|---:|---:|
| **普通 Net 及其子集合** | **31.34 s（71.4%）** | **31.65 s（60.1%）** |
| Instance | 6.56 s（14.9%） | 6.27 s（11.9%） |
| 其余 13 类合计 | 0.58 s（1.3%） | 0.61 s（1.2%） |

### 第 4 步：从 iDB 对象到数据库，时间花在哪里？

这是按操作拆分**同一个第 4 步**，不能与上表相加。以[普通 Net](../../../manager/builder/def_builder/def_write_edadb.cpp#L709)为例，adapter 逐个调用 [`toShadow()`](../../../manager/builder/def_builder/def_write_edadb.cpp#L21)，[EDADB core](../../core/include/edadb.h#L389) 遍历字段与子集合，补上父键，再调用后端接口。

以下是[单次诊断](results/sb12-layers/diagnostic.tsv)，分母为该次完整写：SQLite **45.00 s**、DuckDB **52.78 s**。非空 `Flush` 直接计时，其余用第 4 步耗时乘以[各操作的采样比例](summarize_sb12_layers.py#L82)估算。

| 操作 | SQLite | DuckDB |
|---|---:|---:|
| adapter：生成 Shadow 等 | 4.78 s（10.6%） | 3.18 s（6.0%） |
| core：遍历对象、组织父子关系等 | 1.89 s（4.2%） | 1.73 s（3.3%） |
| 数据库：绑定字段 / 追加字段及行首尾操作 | 3.93 s（8.7%） | 5.49 s（10.4%） |
| **数据库：逐行 `step` / 非空 `Flush`** | **26.62 s（59.2%）** | **27.53 s（52.2%）** |
| SQLite：清绑定、重置和释放语句 | 1.65 s（3.7%） | — |

#### 只看数据库写入接口：每行、每个字段值花多久？

两库均写入 **7,485,361 行、56,551,411 个字段值**（含 NULL 和外键）。读取时额外查询了 [297 个 Via](results/sb12-layers/queries.tsv#L11) 和 [2 个 SpecialNet](results/sb12-layers/queries.tsv#L30) 的名字来恢复顺序，所以读比写多 299 行。

**传入字段（bind / append）。** 用[单次诊断](results/sb12-layers/diagnostic.tsv)的采样估计时间分别除以总行数和字段值数。与读实验相同，等效周期 = 未舍入的耗时（ns）× 2.30 GHz，不是硬件计数器实测值。

| 传入字段的操作 | 估计耗时（占完整写） | ns/行 | 等效周期/行 | ns/值 | 等效周期/值 |
|---|---:|---:|---:|---:|---:|
| [SQLite `sqlite3_bind_*`](../../core/include/edadb/backend/sqlite/DbStatement4Sqlite.h#L291) | 3.93 s（8.7%） | 525.2 | ≈1,208 | **69.5** | **≈160** |
| [DuckDB `BeginRow → Append → EndRow`](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L41) | 5.49 s（10.4%） | 733.6 | ≈1,687 | **97.1** | **≈223** |

SQLite 每个值绑定一次。DuckDB [探针](build_sb12_probe.py#L111)统计了 56,551,411 次字段追加和每行两次首尾操作，共 71,522,133 次。**97.1 ns 是写入一个值分摊的时间，不是单次 `Append` 的耗时**，不包含显式 `Flush`。

**执行写入。** 下表按总行数均摊，不含上面的字段传入、Shadow 转换和设计提交；不是脱离 iEDA 单独重放写入。

| 操作 | [SQLite 预编译 INSERT](../../core/include/edadb/backend/sqlite/DbTableOpInsert4Sqlite.h#L226) | [DuckDB Appender](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L41) |
|---|---:|---:|
| 执行写入，按总行数均摊 | 7,485,361 次 `sqlite3_step`：**3.56 µs/行** | 6,723 次非空 `Flush`：**3.68 µs/行** |
| 清理语句，按总行数均摊 | 0.22 µs/行 | — |

以[实例引脚引用](../../idb/edadb_idb_schema.h#L134)为例，前三列保存顺序、实例名和引脚名，最后一列是所属 Net 的外键：

```sql
INSERT INTO "iNetSD__instance_pin_list_sd_iNetPinRef"
    ("_order_sd", "instance_name", "pin_name", "iNetSD__net_name_sd")
VALUES (?, ?, ?, ?);
```

- **SQLite**：[生成并复用这条语句](../../core/include/edadb/backend/sqlite/SqlStatement4Sqlite.h#L157)，每行绑定 4 个值，执行一次 `step`，再清绑定、重置。
- **DuckDB**：不执行这条 INSERT。每张表用自己的 Appender，按上述列顺序追加。[同组各表累计 2,048 行或组结束](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L59)时先刷新父表，再刷新子表。仅此表就有 [476.71 万行](results/sb12-layers/queries.tsv#L33)，2,963 次非空刷新耗时 **18.62 s**（全部刷新时间的 **67.6%**，完整写的 **35.3%**）。

### 第 5 步：减少 Flush 能否解决提交慢？

**`Flush` 把缓冲行交给 DuckDB，`COMMIT` 才提交整个设计。** 在[独立三轮阈值实验](superblue12-flush-rows.tsv)中，阈值从 2,048 提到 32,768 行，非空刷新从 6,723 次降到 441 次，完整写从 **53.62 s 降至 47.28 s**，但提交仍需 **13.55 s**（原为 14.04 s）。

提交也不等于等待磁盘同步。[单次诊断](results/sb12-layers/diagnostic.tsv)中，DuckDB 设计提交用时 **14.53 s**，而[整个写进程](run_sb12_probe.sh#L21)的 `fsync` / `fdatasync` 合计仅 **3.81 s**。即使全部发生在提交内，仍有至少 **10.72 s** 不能用这两类调用解释；现有数据不能把这段时间归因于编码或索引维护。

## 复现

诊断版本：iEDA `d3570e08a`、core `95e5083`，SQLite 3.37.2、DuckDB 1.5.6。[输入指纹](results/sb12-layers/read-inputs.sha256) · [SQLite 计数说明](https://www.sqlite.org/c3ref/c_stmtstatus_counter.html) · [DuckDB 向量接口](https://duckdb.org/docs/1.5/internals/vector) · [Appender](https://duckdb.org/docs/1.5/data/appender)

公开对照：[SQLite 小对象读取](https://www.sqlite.org/fasterthanfs.html) · [DuckDB 结果导出](https://duckdb.org/2021/05/14/sql-on-pandas) · [VLDB 2017 结果传输论文](https://www.vldb.org/pvldb/vol10/p1022-muehleisen.pdf)。测试对象不同，不与本表换算。

<details>
<summary>复算或重跑 DuckDB 四组取值对照</summary>

从仓库根执行。仅复算不需要原始数据库。模式 0–3 依次为逐格按行、逐格按列、向量按行、向量按列。加速比以同轮模式 0 的耗时除以目标模式耗时，再取三轮中位数。

```bash
bench=src/database/edadb/test/core_relational
python3 "$bench/summarize_sb12_layers.py" chunks "$bench/results/sb12-layers"
```

重跑需 DuckDB 1.5.6 C++ SDK、SQLite 开发头文件及同一设计的 DuckDB 关系库。将 `DB` 指向下节生成的 `$run/diagnostic/run/duckdb.db`。原机为 cherry13，GCC 11.4、CPU 2、DuckDB 单线程。[原库指纹](results/sb12-layers/read-inputs.sha256)用于识别本批输入，重建库以程序检查的行数、字段数、NULL 数、字符串字节数和摘要为准。

```bash
bench=src/database/edadb/test/core_relational
work=$(mktemp -d)
cut -f3- "$bench/results/sb12-layers/queries.tsv" > "$work/queries.sql"
g++ -std=c++17 -O3 "$bench/sb12_chunk/check.cpp" -I"$DUCKDB_SDK" -L"$DUCKDB_SDK" \
    -Wl,-rpath,"$DUCKDB_SDK" -lduckdb -o "$work/check"
taskset -c 2 "$work/check" "$DB" "$work/queries.sql" > "$work/chunk-read.txt"
python3 "$bench/summarize_sb12_layers.py" chunks "$work"
```

</details>

<details>
<summary>cherry13 复算五轮数据、运行独立诊断</summary>

从仓库根执行，需保留原始日志和两个后端的 Release 构建目录。

```bash
bench=src/database/edadb/test/core_relational
base=/tmp/sb12-paired-20261210.xYKcoKyA
python3 "$bench/summarize_sb12_layers.py" baseline "$base" | cmp - "$bench/sb12-stages.tsv"
export SOURCE="$HOME/cs/arch/eda/data/mgc_superblue12" NATIVE_DEF="$base/1/native.def"
export SQLITE_BUILD=/tmp/ieda-nested-freeze.zUMVSvVZ/full-sqlite
export DUCKDB_BUILD=/tmp/ieda-nested-freeze.zUMVSvVZ/full-duckdb
export DUCKDB_SDK="$HOME/cs/db/duckdb/sources/v1.5.6"
export DUCKDB_BIN=/tmp/sb12-perf-20261210/duckdb/iEDA
run=$(mktemp -d)
TRACE_SYNC=1 bash "$bench/run_sb12_probe.sh" "$run/diagnostic"
CPU=2 bash "$bench/run_sb12_read_cost.sh" "$run/diagnostic/run" "$run/read-cost"
```

</details>
