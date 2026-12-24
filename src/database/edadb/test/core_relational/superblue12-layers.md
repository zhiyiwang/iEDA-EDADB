# Superblue12：PK/FK 读写分阶段计时

## TODO: 20261221
1. 读取的 ieda 其余工作为什么绝对时间不一样？
2. duckdb scalar / vector 读的过程效率代价很大。有没有其他的从datachunck中取值的方法？直接读datachunk的接口 or 直接读数据？思考：duckdb tounifiedformat 的代价？直接访问数据的接口？
3. duckdb 列读取string时，返回的数据是什么？
4. duckdb write flush 做了什么？为什么这么慢？（io同步：写日志 or 写文件的代价?）flush  的内存和写disk的layout是否一致，可否？
5. 写持久化：参数配置



<a id="sec-1" name="sec-1"></a>

## 1 数据集与原生 iEDA 对照

**结论：** 按五轮中位数，完整读写都是原生 DEF 最快，SQLite 其次，DuckDB 最慢。

[ISPD 2015 Superblue12](superblue12.md#superblue12-数据集) 原始布局设计，含 1,287,037 个实例、1,293,413 条普通网、2 条特殊网和 5,908 个顶层引脚。输入为 `tech.lef`（75.12 kB）、`cells.lef`（3.79 MB）和 `floorplan.def`（155.14 MB），合计 **159.00 MB**。[与 test10 对照：设计阶段、布线覆盖率和嵌套深度](datasets.md)

下表为 cherry13 同机五轮的中位数。[M1](timing-methods.md#m1) 计完整命令，[M2](timing-methods.md#m2) 同时计内部阶段。其余实验用于解释耗时，不替换主表。[计时方法 M1–M9](timing-methods.md)

| 实现 | 完整读 | 完整写 |
|---|---:|---:|
| **原生 iEDA DEF 文本** | **41.59 s** | **5.85 s** |
| SQLite PK/FK，Ordered | 48.51 s | 43.91 s |
| DuckDB PK/FK，Ordered + Appender v2，1 线程 | 59.45 s | 52.51 s |

原生文本计时为 `def_init` 读取、`def_save` 写出，不额外调用 `fsync`。两份 LEF 均在计时前加载。[输入路径与加载命令](superblue12.md#如何让-ieda-加载-superblue12) · [运行配置](superblue12.md#superblue12-本批实验配置) · [五轮样本](superblue12-five-rounds-20261210.tsv) · [阶段明细](sb12-stages.tsv)

<a id="sec-2" name="sec-2"></a>

## 2 读取

**§1 主表批次：** 五轮配对中，DuckDB 完整读比 SQLite 多用 10.92 s，其中查询与对象恢复阶段多用 8.77 s。

**如何读第 2 章：** [§2.1–2.3](#sec-2-1) 分别测对象、SQL 和块内取值；[§2.4](#sec-2-4) 测探针开销。另跑的五轮消融先看 [§2.8 结论](#sec-2-8)，再查 [§2.5 各阶段](#sec-2-5)、[§2.6 三列直读](#sec-2-6) 和 [§2.7 完整读](#sec-2-7)。不同批次不相减。

完整 `edadb_read` 的前两步在 iEDA 内部计时 [M2](timing-methods.md#m2)，第 3 步用差值计算。验证用的 DEF 导出不计时。

| 执行顺序 | SQLite Ordered | DuckDB Ordered，1 线程 |
|---|---:|---:|
| 1. 开库、配置、注册表映射 | 0.43 ms（<0.01%） | 45.12 ms（0.08%） |
| **2. 查询、填充 Shadow、恢复 15 类 iDB 对象** | **31.62 s（64.8%）** | **40.21 s（67.6%）** |
| 3. iEDA 其余工作，含 buildNet、buildBus、log | 17.05 s（35.2%） | 19.44 s（32.4%） |
| **完整读** [M1](timing-methods.md#m1) | **48.51 s（100%）** | **59.45 s（100%）** |

[第 3 步 = 完整读取 − adapter 总时间](summarize_sb12_layers.py#L41)，包含调用前后的工作，不是三个函数的直接计时。两库走[同一段后处理代码](../../../manager/builder/builder.cpp#L374)。[独立三轮](results/sb12-layers/idb-read.tsv)中，单独计时的 `buildNet` 中位数为 15.68 / 16.12 s，包含[逐引脚坐标告警](../../../manager/builder/buildNet.cpp#L212)，这部分不在末尾的 `log()` 中。五轮主表未再细分，不能把第 3 步的差额归因于 SQL。

<a id="sec-2-1" name="sec-2-1"></a>

### 2.1 取数与对象恢复

**结论：** 五类对象合计，DuckDB 比 SQLite 多用 5.93 s 读取并填充 Shadow，转成 iDB 对象只多用 0.56 s。

第 2 步中，Row、Instance、Pin、Slot、普通 Net 五类占 15 类处理时间约 98.5%。下表按 [M3 的三个阶段](timing-methods.md#m3)分别汇总这五类对象的耗时。

下表是[固定 CPU 2 的独立三轮计时](results/sb12-layers/idb-read.tsv)。本表和下一张 SQL 重放表均以该实验同后端、同轮的**完整读**为分母，不用五轮基线。SQLite 完整读中位数 48.18 s，DuckDB 55.15 s。

| 执行顺序 | SQLite | DuckDB |
|---|---:|---:|
| **① 读入 Shadow：查询并取列，按父键匹配子记录** | **16.52 s（34.3%）** | **22.47 s（40.6%）** |
| ② 恢复根对象顺序：在内存中[按 `_order_sd` 稳定排序](../../../manager/builder/def_builder/def_read_edadb.cpp#L110) | 183.22 ms（0.38%） | 182.57 ms（0.33%） |
| ③ 恢复 iDB：创建对象、关联 Pin、释放 Shadow，不再查询 | 14.34 s（29.9%） | 14.86 s（26.9%） |

<a id="sec-2-2" name="sec-2-2"></a>

### 2.2 不生成 Shadow 的数据库读取

**结论：** DuckDB 取完结果块比 SQLite 取完行快，但逐格取值并校验后，总耗时反而更长。

[M4 独立程序](timing-methods.md#m4)重放 34 条 SELECT，不匹配父子对象、不生成 Shadow，不计开关库。这里是三轮诊断，另做的五轮分步对照见 [§2.5.1](#sec-2-5-1)。各次 `read_bytes` 增量均为 0。

**括号内百分比 = 当前实验耗时 ÷ 同一后端、同轮的完整 `edadb_read` 耗时 × 100%。** 逐轮计算后取中位数。各行是独立实验，不是连续步骤，百分比不能相加。

| 读取方式 | 如何读取 | SQLite | DuckDB |
|---|---|---:|---:|
| **不取字段**（Cursor） | SQLite 逐行推进，DuckDB 逐块获取，只统计行数 | 8.23 s（17.1%） | 3.99 s（7.3%） |
| **按行取值**（Scalar） | 读完一行的所有字段再读下一行，逐格校验 | 12.83 s（26.6%） | 14.29 s（25.9%） |
| **按列取值**（Vector） | 每个结果块内，读完一列的所有值再读下一列，逐值校验 | 未测 | 4.59 s（8.3%） |

**平均每行、每个字段值花多久？** 用[每轮重放样本](results/sb12-layers/db-read.tsv)计算。34 条查询共返回 7,485,660 行（tuple）、56,551,710 个字段值（含 NULL），平均每行 7.55 个值。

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

| 操作 | [SQLite 接口](sb12_db_read.cpp#L171) | [DuckDB 接口](sb12_db_read.cpp#L142) |
|---|---|---|
| 准备与执行 | `sqlite3_prepare_v2`，第一次 `sqlite3_step` 开始执行 | `Prepare` → `Execute(params, false)`，参数列表为空 |
| 推进同一结果，不重新查询 | 每次 `sqlite3_step` 取一行，直到 `SQLITE_DONE` | 每次 `result->Fetch()` 取一个 DataChunk，直到无结果块 |
| 逐格取值 | `sqlite3_column_type` 判空，再用 `sqlite3_column_int64` 或 `sqlite3_column_text` 取值 | `chunk->GetValue(列, 行)`，判空后取类型化值 |
| 按块逐列取值 | 未测 | `ToUnifiedFormat` → `GetData<T>()`，按选择向量和有效位取值 |

<a id="sec-2-3" name="sec-2-3"></a>

### 2.3 DuckDB 块内取值对照

**结论：** DuckDB 块内取值时，保持逐行遍历、改用列向量的加速比为 11.09×，只改遍历顺序为 1.13×。

`Fetch()` 返回的 `DataChunk` 已在内存中，但这不代表每次访问都命中 CPU 缓存。本次未测缓存命中率。

另做[三轮对照](results/sb12-layers/chunk-read.txt) [M5](timing-methods.md#m5)：对上述 34 条查询返回的同一批结果块，[轮换四种读取方式](sb12_chunk/check.cpp#L201)。下表是**仅取值和校验**的耗时中位数，不含 SQL 执行和 `Fetch()`，四组摘要一致。

| 取值接口 | 按行遍历 | 按列遍历 |
|---|---:|---:|
| 逐格调用 `GetValue()`（Scalar） | 10.323 s | 9.098 s |
| 直接访问列向量（Vector） | **0.931 s** | **0.570 s** |

这是取值阶段的对照，不是完整 `edadb_read` 的加速比。

以同一个可空 `BIGINT` 列为例：

**[Scalar：每个值构造一次通用对象](sb12_db_read.cpp#L162)。** DuckDB 根据向量格式、有效位和列类型返回一个 `duckdb::Value`，调用方再判空、提取 C++ 整数。

```cpp
const auto cell = chunk->GetValue(col, row);
if (cell.IsNull()) digest.missing();
else digest.mix(cell.GetValue<int64_t>());
```

**[Vector：每个结果块只为该列准备一次访问方式](sb12_db_read.cpp#L105)。** 确认列类型后，直接[读取整数数组](sb12_db_read.cpp#L95)。每行仍要通过选择向量定位元素、检查有效位并校验，但不再构造 `duckdb::Value`。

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

<a id="sec-2-4" name="sec-2-4"></a>

### 2.4 读取接口：M6、M7 与 M9 对照

**结论：** M6 使 SQLite、DuckDB 完整读耗时分别增加 6.16%、3.54%，低于 M7 的 25.27%、11.64%。

**探针让完整读慢了多少？** 同一份库读 5 轮。A 只用 [M1](timing-methods.md#m1) 在 Tcl 命令前后计时、[M2](timing-methods.md#m2) 记录内部阶段；B 另加 [M6 采样](timing-methods.md#m6)，C 另加 [M7 逐次计时](timing-methods.md#m7)。[M9 对照](timing-methods.md#m9-probes)比较 B − A、C − A，不是再加一个探针。

[完整读样本](results/sb12-layers/m9/commands.tsv) · [配对统计](results/sb12-layers/m9/summary.tsv)。单位 s。耗时、差值和增幅均先逐轮计算，再分别取中位数。增幅分母为**同轮、同后端的 A**，不是 §1 的历史主表。

| 完整 `edadb_read` | A 无接口探针 | B 加 M6 | B − A | C 加 M7 | C − A |
|---|---:|---:|---:|---:|---:|
| SQLite | 48.29 | 51.27 | **+2.97（+6.16%）** | 60.39 | **+12.18（+25.27%）** |
| DuckDB | 55.14 | 57.14 | **+1.96（+3.54%）** | 61.66 | **+6.42（+11.64%）** |

只看第 2 步的 15 类对象，B / C 相对 A 分别增加 **3.10 / 12.20 s**（SQLite）、**2.18 / 6.95 s**（DuckDB）。完整命令还受后处理波动影响。

**探针测到的接口时间是多少？** [同一批 B、C 样本](results/sb12-layers/m9/probes.tsv)中，两版调用次数一致。M6 用第 2 步耗时 × 命中比例估算；M7 累计接口耗时，扣除嵌套调用。下表不是探针本身的开销。

| 接口 | 每轮调用次数 | M6 估算（s） | M7 累计（s） |
|---|---:|---:|---:|
| SQLite `step` | 7,485,692 | 8.93 | 9.19 |
| SQLite 取列 | 117,439,761 | 4.32 | 8.80 |
| DuckDB `Prepare + Execute + Fetch` | 3,771 | 4.32 | 4.09 |
| DuckDB 取列及键比较 | 68,619,656 | 15.17 | 18.91 |

SQLite 仅取列就要让 M7 读钟约 2.35 亿次。**不把 M7 当成真值**：它改变了被测循环，且两库的取列接口都不是每个结果字段只调用一次。

**独立程序：只给取值和校验加探针。** [本批重放样本](results/sb12-layers/m9/db.tsv)中，D1 只数行，D4 逐格取值并校验 5,655.17 万个字段。前三列对照取值及校验耗时，后两列是探针让 D4 多花的时间。这里不匹配父键，不与上表 iEDA 的取列次数对齐，也不混用 [§2.5.1](#sec-2-5-1) 另一批的 D1、D4。

| 后端 | M9 无探针 D4 − D1 | M6 估算 | M7 累计 | 加 M6 相对 D4 | 加 M7 相对 D4 |
|---|---:|---:|---:|---:|---:|
| SQLite | **4.53 s** | 5.29 s | 6.96 s | +1.25 s（+9.93%） | +5.25 s（+41.77%） |
| DuckDB | **10.27 s** | 10.79 s | 13.13 s | +0.96 s（+6.75%） | +5.65 s（+39.73%） |

在两库的取值实验中，M6 估算都比 M7 累计更接近无探针差值。M9 也包含新增循环和校验的影响，并非接口独占时间。正式比较用 A，定位高频操作优先用 M6，再用 M9 核验。

<a id="sec-2-5" name="sec-2-5"></a>

### 2.5 从查询到恢复 iDB：Instance 与普通 Net

**结论：** DuckDB 取完结果比 SQLite 快，但逐格取出并转换字段后反而更慢。在 iEDA 中，差距主要出现在填充 Shadow 时，普通 Net 尤其明显。

[本批 M9](timing-methods.md#m9) 在 cherry13 串行跑五轮。R/N 在原读取函数副本中设停止点，使用 `perf` 模式，**关闭字段摘要**；D 独立重放，仍校验取值结果。表中是五轮中位数，括号是同轮相邻版本耗时差的中位数。**不能累加各行，也不能用两个中位数相减代替配对差值。** [汇总与波动范围](results/sb12-layers/stops-perf/summary.tsv) · [完整读与分段](#sec-2-7)

<a id="sec-2-5-1" name="sec-2-5-1"></a>

#### 2.5.1 D0–D4：独立程序重放 34 条查询

**结论：** 只取完结果，DuckDB 用 3.19 s，SQLite 用 5.73 s。逐格取值并校验后，DuckDB 用 10.77 s，SQLite 用 8.93 s。DuckDB 改为按块逐列读取全部字段后降至 **3.58 s**，这不是完整 iEDA 读取时间。

[独立 C++ 程序](timing-methods.md#m9-db)不构造 Shadow 或 iDB。重放同一后端 Ordered Scan 捕获的 34 条 SELECT，[逐条核对](run_sb12_stops.py#L75)文本、顺序、字段和排序条件。D0 不执行查询；D1 起每次读完 7,485,660 行。计整组 `read_s`，不含开关库。[55 次样本](results/sb12-layers/stops-perf/db.tsv) · [逐条 SQL](results/sb12-layers/stops-perf/sql.tsv)

| 读取阶段（运行参数） | SQLite | DuckDB |
|---|---:|---:|
| D0 `prepare`：准备并释放语句 | 1.16 ms | 13.92 ms |
| D1 `cursor`：取完行或结果块，只数行 | **5.73 s**（+5.72 s） | **3.19 s**（+3.18 s） |
| D2 `nulls`：逐格判空 | 6.97 s（+1.24 s） | 6.48 s（+3.29 s） |
| D3 `borrowed`：取值并校验，按引用读文本 | 8.84 s（+1.87 s） | 7.25 s（+0.77 s） |
| D4 `scalar`：取值并校验，文本转为 `std::string` | **8.93 s**（+0.09 s） | **10.77 s**（+3.44 s） |
| `vector`：替代 D4，按块逐列取值并校验 | — | **3.58 s**（比 D4 少 7.16 s） |

DuckDB 在 D2 已通过 `GetValue` 构造临时值，增量不只是 NULL 判断。D3、D4 和列向量版的字段摘要一致。

<a id="sec-2-5-2" name="sec-2-5-2"></a>

#### 2.5.2 R0–R4：在 iEDA 内分别恢复 Instance 和普通 Net

**结论：** 读完全部普通网后，对比只匹配计数与逐网填充、释放 Shadow（R1 − R0），SQLite 增加 **1.96 s**，DuckDB 增加 **5.26 s**。这部分还包含子列表的构造和释放。

每行是一次独立运行，只计目标类的 `window_ns`，单位秒。单测 Net 时，前 14 类照常恢复但不计入。[停止点](timing-methods.md#m9-stops) · [210 条对象计时](results/sb12-layers/stops-perf/families.tsv)

| 读取到哪一步 | SQLite Instance | DuckDB Instance | SQLite Net | DuckDB Net |
|---|---:|---:|---:|---:|
| R0 游标遍历并计数，Net 还匹配父子键 | 1.21 | 0.72 | 6.23 | 4.74 |
| R1 取值并填充 Shadow，逐条释放 | 2.63（+1.42） | 3.54（+2.82） | 8.19（+1.96） | 10.04（**+5.26**） |
| R2 保留全部 Shadow，排序前停止（[Net 子实验](#sec-2-6-1)） | 2.82（+0.19） | 3.72（+0.18） | 8.66（+0.51） | 10.56（+0.45） |
| R3 按 `_order_sd` 排序 | 2.91（+0.10） | 3.85（+0.17） | 8.94（+0.17） | 10.59（−0.01） |
| R4 调用 `fromShadow()` 恢复 iDB 对象和引用 | **8.14**（+5.22） | **9.64**（+5.76） | **15.66**（+6.78） | **17.65**（+7.05） |

DuckDB Net 的 R3 − R2 在 −0.53 至 +0.40 s 之间波动，不能据此说排序使读取变快。看 [R5 同次分段计时](#sec-2-7)，两库排序都约 0.10 s。

<a id="sec-2-5-3" name="sec-2-5-3"></a>

#### 2.5.3 整库 R4 与 R5：恢复全部对象后还要多久？

**结论：** 两库后处理均约 15 s，其中 `buildNet()` 占约 14 s。它影响完整读取时间，但两库在这一步的差距较小。

两版都恢复 15 类对象。R4 在后处理前返回，R5 继续执行 `buildNet → buildBus → log`。这里比较[完整 Tcl 命令](timing-methods.md#m9-post)的 `total_ns`，不是单类时间。[三个函数的直接计时](results/sb12-layers/stops-perf/commands.tsv)仅用于核对，不重复相加。

| 后端（秒） | R4 无后处理 | R5 完整读 | 配对 R5 − R4 | R5 直接计三项合计 | 其中 `buildNet` |
|---|---:|---:|---:|---:|---:|
| SQLite | 24.20 | 39.20 | +14.85 | 14.78 | 14.07 |
| DuckDB | 27.80 | 42.65 | +14.81 | 15.13 | 14.36 |

<a id="sec-2-5-4" name="sec-2-5-4"></a>

#### 2.5.4 D 组和 R 组如何对应？

**结论：** 两组都显示，读普通网时，从推进游标到取出字段，DuckDB 增加的耗时更多。D 组用于核对趋势，不能用 R 减 D 算 ORM 开销。

| 对象与查询 | SQLite D4 − D1 | DuckDB D4 − D1 | SQLite R1 − R0 | DuckDB R1 − R0 |
|---|---:|---:|---:|---:|
| [Instance：第 13 条](results/sb12-layers/queries.tsv#L13) | 1.01 s | 2.05 s | 1.42 s | 2.82 s |
| [普通 Net 及子表：第 31–34 条](results/sb12-layers/queries.tsv#L31) | 2.15 s | 5.31 s | 1.96 s | 5.26 s |

[D 组](results/sb12-layers/stops-perf/sql.tsv)每轮先合计对应查询再求差。D1 只数行，D4 校验全部列；[R 组](results/sb12-layers/stops-perf/families.tsv)的 Net R0 已取出父键并匹配，R1 还要填充和释放带列表的 Shadow。

<a id="sec-2-6" name="sec-2-6"></a>

### 2.6 普通 Net：取引脚引用，还是存入列表更慢？

**结论：** 两库主要差在取出三个字段并构造、释放临时引用，不在保留列表。只改 DuckDB 这三列的取值方式，完整读取五轮都更快，配对耗时降低 **6.11%**。

<a id="sec-2-6-1" name="sec-2-6-1"></a>

#### 2.6.1 Net R2 子实验：只改变实例引脚引用的处理（N0–N2）

SB12 普通网没有 Wire，但有 4,767,082 条 [`NetPinRef`](timing-methods.md#m9-pins)，记录哪个实例的哪个 Pin 连到这条网以及连接顺序。三版都读完并保留所有网，只改变[第 33 条查询](results/sb12-layers/queries.tsv#L33)匹配网名后的处理。下表计[全部普通网的读入时间](results/sb12-layers/stops-perf/families.tsv)，不含根排序和 iDB 恢复。

| 实例引脚引用的处理方式 | SQLite | DuckDB |
|---|---:|---:|
| N0 匹配后只计数 `++refs` | 7.29 s | 6.50 s |
| N1 取顺序号、实例名、引脚名，填入临时引用后立即释放 | 8.34 s（+1.05 s） | 10.07 s（**+3.53 s**） |
| N2 直接填入所属网的列表并保留，即 [Net R2](#sec-2-5-2) | 8.66 s（+0.43 s） | 10.56 s（+0.47 s） |

每轮先算各库的增量，再算 DuckDB 减 SQLite，最后取中位数：**N1 − N0 多用 2.54 s，N2 − N1 只多用 0.07 s**。前者不能进一步拆成纯数据库取值与字符串构造。N2 和 Net R2 是同一组样本，不能把两组增量相加。

<a id="sec-2-6-2" name="sec-2-6-2"></a>

#### 2.6.2 R5 与 vector：只改三列，完整读能否变快？

[两个完整诊断版](timing-methods.md#m9-vector)都按行组装对象。只把实例引脚引用的顺序号、实例名、引脚名从 `GetValue` 改为直接读 `FlatVector`。父键、SQL、判空、字符串复制和对象恢复不变。与 [D 组](#sec-2-5-1)的全列独立重放不同。

| DuckDB 同批五轮 | R5 逐格取值 | 三列直接取值 | 配对节省 | 更快轮数 |
|---|---:|---:|---:|---:|
| 读完普通 Net 的 Shadow | 10.44 s | 7.69 s | 2.78 s（26.68%） | 5/5 |
| **完整 `edadb_read`** | **42.65 s** | **40.05 s** | **2.60 s（6.11%）** | **5/5** |

[五轮完整读](results/sb12-layers/stops-perf/commands.tsv)分别节省 2.60、2.27、2.72、2.55、3.09 s。每轮用节省时间除以同轮 R5 耗时，再取中位数。**与同轮 SQLite R5 比，三列直读后 DuckDB 仍慢 0.84 s（2.14%），五轮均未反超。** 这是 SB12 诊断版，不是生产后端或布线设计的成绩。

<a id="sec-2-7" name="sec-2-7"></a>

### 2.7 完整读：原版与诊断版的五轮对照

**结论：** 本批原版 DuckDB 比 SQLite 多用 **3.29 s**（同轮差值中位数）。其中 Instance 和普通 Net 合计多用 3.12 s。以下只解释本批读取，不与 §1 的另一批读写成绩相减。

| 完整命令及其中的阶段（秒） | SQLite | DuckDB |
|---|---:|---:|
| **原版 baseline（只开 M1/M2）** | **39.34** | **42.77** |
| 其中 Instance / Net | 8.16 / 15.80 | 9.56 / 17.69 |
| **诊断 R5（包含后处理）** | **39.20** | **42.65** |
| 配对 R5 − baseline | −0.21 | −0.10 |

诊断版与原版的差值有正有负，不代表计时能加速。评估三列直读只与同样带诊断的 R5 比。

**R5 在同一次完整读里直接计时**，读入包括查询、匹配、取值和保存。各行分别取中位数，不要求加和等于完整读。

| R5 内部操作 | SQLite | DuckDB |
|---|---:|---:|
| 初始化 | 0.41 ms | 40.76 ms |
| Instance 读入 / 排序 / 恢复 | 2.826 / 0.087 / 5.229 s | 3.733 / 0.083 / 5.786 s |
| Net 读入 / 排序 / 恢复 | 8.801 / 0.097 / 6.869 s | 10.435 / 0.099 / 6.979 s |
| 其余 13 类 | 0.363 s | 0.426 s |
| `buildNet` / `buildBus` / `log` | 14.072 / 0.678 / 0.029 s | 14.356 / 0.723 / 0.029 s |
| 以上分段以外的差额 | 0.010 s | 0.011 s |

**核验：** [135 次 iEDA 读取](results/sb12-layers/stops-perf/commands.tsv)中，85 次核对同后端全部 34 条 SELECT，40 次 Instance 提前停止核对前 13 条，10 次原版不采集 SQL。25 次完整读取导出的 DEF 均与[原生 iEDA 写回](results/sb12-layers/read-inputs.sha256)的 SHA-256 一致。每轮单独核对时间边界和对象数量。[复现与复算](#sec-4)

历史样本单独保留：[旧五轮（含字段摘要）](results/sb12-layers/stops/summary.tsv) · [新版单轮预检](results/sb12-layers/rn-perf/summary.tsv)。均不参与本批统计。

<a id="sec-2-8" name="sec-2-8"></a>

### 2.8 读取消融结论：DuckDB 慢在哪里？

**SB12 上，DuckDB 更早取完查询结果，但逐格取值并填充 Shadow 时失去了优势。** 在 iEDA 诊断版中，仅将实例引脚引用的顺序号、实例名和引脚名改为直接读取列向量，DuckDB 完整读取从 **42.65 s 降至 40.05 s**，五轮均更快，配对耗时降低 **6.11%**。与同轮 SQLite R5 相比仍慢 **2.14%**。[完整读取对照](#sec-2-6-2)

| 实验 | 五轮结果说明了什么？ |
|---|---|
| [D：数据库取值](#sec-2-5-1) | 只数行时，DuckDB 用 3.19 s，SQLite 用 5.73 s。逐格取值并校验后，DuckDB 用 10.77 s，SQLite 用 8.93 s。DuckDB 按列取值只需 3.58 s，但这一步不生成 iDB 对象。 |
| [R：恢复对象](#sec-2-7) | 普通 Net 读入 Shadow，DuckDB 用 10.44 s，SQLite 用 8.80 s；之后两库排序都约 0.10 s，恢复 iDB 都约 7 s。差距主要出现在排序前。 |
| [N：处理实例引脚引用](#sec-2-6-1) | 取出三个字段、构造并释放临时引用，DuckDB 比 SQLite 多用 2.54 s；改为保留引用列表的增量只多 0.07 s。前者包含字符串构造，不能全部算作数据库接口耗时。 |

**下一步建议：** 优先验证将列向量取值扩展到 Instance 等其他字段的收益，暂不改 Shadow 排序和引脚列表。两库的 `buildNet()` 都耗时约 14 s，值得单独分析，但它不是两库读时差距的主要来源。

<a id="sec-3" name="sec-3"></a>

## 3 写入

**结论：** 两库最耗时的阶段都是写对象，但 DuckDB 完整写多用的 8.83 s 主要来自提交（多 8.47 s）。

完整 `edadb_write` 从[开新库、建表](../../idb/edadb_idb_init.cpp#L143)到[提交设计事务](../../../manager/builder/def_builder/def_write_edadb.cpp#L140)并返回。准备 iDB 的 DEF 导入和进程退出时关库不计时。下表为[五轮中位数](sb12-stages.tsv)，第 1–5 步均为阶段计时 [M2](timing-methods.md#m2)。

| 执行顺序 | SQLite | DuckDB Appender v2，1 线程 |
|---|---:|---:|
| 1. 开库与配置 | 0.22 ms（<0.01%） | 65.45 ms（0.12%） |
| 2. 建表、创建约束并提交 | 87.85 ms（0.20%） | 55.78 ms（0.11%） |
| 3. 开始设计事务 | 0.013 ms（<0.01%） | 0.189 ms（<0.01%） |
| **4. 15 类对象转换、写入和尾批刷新** | **38.44 s（87.5%）** | **38.58 s（73.0%）** |
| **5. 提交设计事务** | **5.40 s（12.3%）** | **13.94 s（26.8%）** |
| **完整写** [M1](timing-methods.md#m1) | **43.91 s（100%）** | **52.51 s（100%）** |

上述差值按同轮 DuckDB 减 SQLite 后取中位数。五轮中 DuckDB 提交均较慢，写对象则各有快慢，配对差值中位数为 **+0.065 s**。各项中位数不能直接相加。

<a id="sec-3-1" name="sec-3-1"></a>

### 3.1 按对象拆分写入时间

**结论：** 普通 Net 及其子集合占完整写入时间的 71.4%（SQLite）和 60.1%（DuckDB）。

第 4 步按 [M2](timing-methods.md#m2) 对[15 类根对象](../../../manager/builder/def_builder/def_write_edadb.cpp#L156)分别计时，每类包含其子表写入。括号仍以同轮**完整写**为分母。

| 写入对象（五轮中位数） | SQLite | DuckDB |
|---|---:|---:|
| **普通 Net 及其子集合** | **31.34 s（71.4%）** | **31.65 s（60.1%）** |
| Instance | 6.56 s（14.9%） | 6.27 s（11.9%） |
| 其余 13 类合计 | 0.58 s（1.3%） | 0.61 s（1.2%） |

<a id="sec-3-2" name="sec-3-2"></a>

### 3.2 写入操作拆分

**结论：** 单次诊断中，SQLite 的逐行 `step` 和 DuckDB 的非空 `Flush` 各占完整写入时间的一半以上。

这是按操作拆分**同一个第 4 步**，不能与上表相加。以[普通 Net](../../../manager/builder/def_builder/def_write_edadb.cpp#L727)为例，adapter 逐个调用 [`toShadow()`](../../../manager/builder/def_builder/def_write_edadb.cpp#L27)，[EDADB core](../../core/include/edadb.h#L389) 遍历字段与子集合，补上父键，再调用后端接口。

以下是[原混合诊断](results/sb12-layers/diagnostic.tsv)，分母为该次完整写：SQLite **45.00 s**、DuckDB **52.78 s**。表中只有 DuckDB 非空 `Flush` 采用逐次计时，其他项均为采样估算，不能精确加总。两库分别启用同一种探针的结果见 [§3.2.2 写入接口：M6 与 M7 对照](#sec-3-2-2)。

| 操作 | SQLite | DuckDB |
|---|---:|---:|
| adapter：生成 Shadow 等 | 4.78 s（10.6%） | 3.18 s（6.0%） |
| core：遍历对象、组织父子关系等 | 1.89 s（4.2%） | 1.73 s（3.3%） |
| 数据库：绑定字段 / 追加字段及行首尾操作 | 3.93 s（8.7%） | 5.49 s（10.4%） |
| **数据库：逐行 `step` / 非空 `Flush`** | **26.62 s（59.2%）** [估算 M6](timing-methods.md#m6) | **27.53 s（52.2%）** [实测 M7](timing-methods.md#m7) |
| SQLite：清绑定、重置和释放语句 | 1.65 s（3.7%） | — |

#### 3.2.1 每行和每个字段的写入代价

**结论：** 按总行数均摊，SQLite 的 `step` 用 3.56 µs/行，DuckDB 的非空 `Flush` 用 3.68 µs/行。

两库均写入 **7,485,361 行、56,551,411 个字段值**（含 NULL 和外键）。读取时额外查询了 [297 个 Via](results/sb12-layers/queries.tsv#L11) 和 [2 个 SpecialNet](results/sb12-layers/queries.tsv#L30) 的名字来恢复顺序，所以读比写多 299 行。

**传入字段（bind / append）。** 用[单次诊断](results/sb12-layers/diagnostic.tsv)的采样估计时间分别除以总行数和字段值数。与读实验相同，等效周期 = 未舍入的耗时（ns）× 2.30 GHz，不是硬件计数器实测值。

| 传入字段的操作 | 估计耗时（占完整写） | ns/行 | 等效周期/行 | ns/值 | 等效周期/值 |
|---|---:|---:|---:|---:|---:|
| [SQLite `sqlite3_bind_*`](../../core/include/edadb/backend/sqlite/DbStatement4Sqlite.h#L291) | 3.93 s（8.7%） | 525.2 | ≈1,208 | **69.5** | **≈160** |
| DuckDB [`BeginRow`](../../core/include/edadb/backend/duckdb/DbTableOpInsert4Duckdb.h#L187) → [`Append`](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L41) → [`EndRow`](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L83) | 5.49 s（10.4%） | 733.6 | ≈1,687 | **97.1** | **≈223** |

SQLite 每个值绑定一次。DuckDB [探针](build_sb12_probe.py#L112)统计了 56,551,411 次字段追加和每行两次首尾操作，共 71,522,133 次。**97.1 ns 是写入一个值分摊的时间，不是单次 `Append` 的耗时**，不包含显式 `Flush`。

**执行写入。** 下表将 SQLite 的采样估计和 DuckDB 的非空刷新实测分别按总行数均摊，不含字段传入、Shadow 转换和设计提交；不是脱离 iEDA 单独重放写入。

| 操作 | [SQLite 执行 step](../../core/include/edadb/backend/sqlite/DbStatement4Sqlite.h#L348) | [DuckDB Appender 刷新](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L62) |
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
- **DuckDB**：不执行这条 INSERT。每张表用自己的 Appender，按上述列顺序追加。[同组各表累计 2,048 行或组结束](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L81)时[先刷新父表，再刷新子表](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L59)。仅此表就有 [476.71 万行](results/sb12-layers/queries.tsv#L33)，[2,963 次非空刷新](results/sb12-layers/diagnostic.tsv#L133)耗时 **18.62 s**（全部刷新时间的 **67.6%**，完整写的 **35.3%**）。

<a id="sec-3-2-2" name="sec-3-2-2"></a>

#### 3.2.2 写入接口：M6 与 M7 对照

**结论：** M6 和 M7 均显示 SQLite 耗时最多的写接口是 `step`，DuckDB 是 `Flush`。

**A 是[独立单轮基线](timing-methods.md#m6-m7)**：只计 `edadb_write` 完整命令（[M1](timing-methods.md#m1)）和内部阶段（[M2](timing-methods.md#m2)），不用主表的五轮中位数。

B 在 A 的基础上加 [M6 采样](timing-methods.md#m6)，按第 4 步耗时 × 操作命中比例估算；C 加 [M7 逐次计时](timing-methods.md#m7)，累计每次调用的耗时，扣除嵌套调用。本轮不与 §3.2 开头的混合诊断相加。[实验配置](#sec-4)

**[完整写入（秒）](results/sb12-layers/methods/commands.tsv)**。括号为同一后端相对 A 的耗时增幅。末列只计第 4 步的 15 类对象，已包含在完整写入中。

| 命令 | A 单轮基线 | B 加 [M6](timing-methods.md#m6) | C 加 [M7](timing-methods.md#m7) | 其中：对象阶段 A / B / C |
|---|---:|---:|---:|---:|
| SQLite 写 | 40.386 | 47.140（+16.72%） | 48.519（+20.14%） | 34.948 / 40.734 / 42.927 |
| DuckDB 写 | 52.201 | 54.798（+4.97%） | 59.447（+13.88%） | 37.533 / 40.626 / 44.886 |

**[写入接口（秒）](results/sb12-layers/methods/probes.tsv)**。B、C 两组的调用次数相同。末列为 (M6 ÷ M7 − 1) × 100%，不是采样误差。

| 操作 | 每组调用次数 | [M6 估算](timing-methods.md#m6)（s） | [M7 累计](timing-methods.md#m7)（s） | M6 相对 M7 |
|---|---:|---:|---:|---:|
| SQLite 写：bind | 56,551,411 | 4.288 | 6.226 | -31.13% |
| SQLite 写：step | 7,485,361 | 28.039 | 26.397 | +6.22% |
| DuckDB 写：追加字段及行首尾 | 71,522,133 | 5.708 | 9.131 | -37.49% |
| DuckDB 写：全部 Flush | 6,828 | 28.590 | 28.065 | +1.87% |

此处统计全部 6,828 次刷新，包含空批；§3.2 开头的混合诊断只计 6,723 次非空刷新。

完整写入的差额不能全部归因于探针。例如 SQLite 的 B 组比 A 组多 **6.75 s**，其中 **0.97 s** 来自探针范围外的提交。

<a id="sec-3-3" name="sec-3-3"></a>

### 3.3 提交与文件同步

**结论：** 单次诊断中，DuckDB 提交的 14.53 s 里至少有 10.72 s 不能用文件同步等待解释。

**`Flush` 把缓冲行交给 DuckDB，`COMMIT` 才提交整个设计。** 在[独立三轮阈值实验](superblue12-flush-rows.tsv)中，阈值从 2,048 提到 32,768 行，非空刷新从 6,723 次降到 441 次，完整写从 **53.62 s 降至 47.28 s**，但提交仍需 **13.55 s**（原为 14.04 s）。

单次诊断中，DuckDB [设计提交](results/sb12-layers/diagnostic.tsv#L86)用时 **14.53 s**，而按 [M8](timing-methods.md#m8) 跟踪的[全进程同步调用](results/sb12-layers/diagnostic.tsv#L135)合计仅 **3.81 s**。即使把同步时间全部算在提交内，也无法确定其余时间中编码和索引维护各占多少。

<a id="sec-4" name="sec-4"></a>

## 4 复现

本批从仓库根执行；[本次运行记录](results/sb12-layers/paired/experiment.txt)含机器、输入和程序指纹。原程序由历史批次保留，路径和配置见 [Superblue12 历史基线](superblue12.md#superblue12-本批实验配置)。机器上需有独立的 SQLite、DuckDB Release 构建和 DuckDB 1.5.6 SDK。脚本每轮使用临时目录，新库读完复核指纹后释放，保留计时、计数和导出指纹。

```bash
bench=src/database/edadb/test/core_relational
data=$bench/results/sb12-layers/paired
python3 -B "$bench/summarize_sb12_stops.py" "$data" | diff -u "$data/summary.tsv" -
```

<details>
<summary>从原生 DEF 到 D、R、N、三列直读：重新跑同轮对照</summary>

cherry13 上本次复用上轮的 13 个 iEDA 程序。异机要替换目录并重新核对指纹；重新编译得到的程序不可直接称为历史原件。

```bash
set -euo pipefail
source_dir=$HOME/cs/arch/eda/data/mgc_superblue12
original=/tmp/sb12-perf-20261210
builds=/tmp/sb12-full-perf.d33T9HrD/work/builds
sdk=$HOME/cs/db/duckdb/sources/v1.5.6
work=$(mktemp -d)
mkdir "$work/replay"
for variant in base perf; do
    flag=
    if test "$variant" = perf; then flag=-DSB12_DB_PERF; fi
    g++ -std=c++17 -O3 -Wall -Wextra $flag -isystem "$sdk" "$bench/sb12_db_read.cpp" \
        -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -lsqlite3 -pthread -o "$work/replay/$variant"
done
python3 -B "$bench/run_sb12_paired.py" --cpu 2 "$source_dir" "$original" "$builds" "$work/replay" "$work/out"
python3 -B "$bench/summarize_sb12_stops.py" "$work/out/run" "$work/out" > "$work/out/summary.tsv"
```

缺少消融版程序时，在上面的 `run_sb12_paired.py` 之前执行，`SQLITE_BUILD`、`DUCKDB_BUILD` 指向与源码匹配且带 `compile_commands.json` 的两个 Release 构建目录：

```bash
builds=$work/builds
mkdir "$builds"
for engine in sqlite duckdb; do
    build=$SQLITE_BUILD
    cases=(stages inst0 net0 pin0 pin1)
    if test "$engine" = duckdb; then build=$DUCKDB_BUILD; cases+=(stages-vector); fi
    python3 -B "$bench/build_sb12_probe.py" --method baseline "$build" "$builds/$engine-baseline"
    for variant in "${cases[@]}"; do
        python3 -B "$bench/build_sb12_probe.py" --stop-mode perf --ablation "$variant" \
            "$build" "$builds/$engine-$variant"
    done
done
```

输出目录中 `original.tsv`、`stages.tsv` 对应原程序，`db.tsv`、`db-verify.tsv`、`sql.tsv` 对应独立重放，`run/commands.tsv`、`run/families.tsv` 对应 iEDA 消融。归档时这两份 `run/` 表与其余表放在同一目录。

</details>

**历史诊断 §2.4**：cherry13 固定 CPU 2，使用固定 PK/FK 库，DuckDB 单线程。M6 的采样线程与业务线程共用 CPU 2，A/B/C 的 30 份 DEF 均与原生 iEDA 写回的 SHA-256 一致。

**§3.2.2 的原单轮探针对照**：cherry13 固定 CPU 2，先 SQLite 后 DuckDB，各按 A（M1＋M2）→ B（加 M6）→ C（加 M7）串行一轮，不清系统缓存。M6 采样线程与业务线程共用 CPU 2。各组新建库，换进程 Ordered 读取。DuckDB 单线程，Appender v2 阈值 2,048 行。6 份导出 DEF 的 SHA-256 均与原生 iEDA 写回一致。

原分层诊断用 iEDA `d3570e08a`，探针对照和新消融用 `6928960b4` 的读写源码及本次测试脚本。均使用 core `95e5083`、SQLite 3.37.2、DuckDB 1.5.6。[输入指纹](results/sb12-layers/read-inputs.sha256) · [SQLite 计数说明](https://www.sqlite.org/c3ref/c_stmtstatus_counter.html) · [DuckDB 向量接口](https://duckdb.org/docs/1.5/internals/vector) · [Appender](https://duckdb.org/docs/1.5/data/appender)

公开对照：[SQLite 小对象读取](https://www.sqlite.org/fasterthanfs.html) · [DuckDB 结果导出](https://duckdb.org/2021/05/14/sql-on-pandas) · [VLDB 2017 结果传输论文](https://www.vldb.org/pvldb/vol10/p1022-muehleisen.pdf)。测试对象不同，不与本表换算。

<details>
<summary>§2.4：复算或重跑探针对照（含旧版 Net 对照）</summary>

[旧脚本](run_sb12_m9.sh#L34)还会运行 [D5–D7](results/sb12-layers/m9/net.tsv)，它把普通 Net 的解码、保存和释放放在同一个差值里。只复测新消融时，直接运行下一节脚本。

从仓库根运行。只复算时无需 iEDA、数据库或 SDK：

```bash
bench=src/database/edadb/test/core_relational
data=$bench/results/sb12-layers/m9
python3 -B "$bench/summarize_sb12_ablation.py" "$data" | diff -u "$data/summary.tsv" -
```

完整重跑需要匹配的 Release 构建（GCC 10.5、`-O3`、Makefiles、导出编译命令、关闭内置 profiling）、DuckDB 1.5.6 SDK 和 [SB12 输入及数据库快照](results/sb12-layers/read-inputs.sha256)。[脚本](run_sb12_m9.sh)核对输入指纹，使用全新输出目录，顺序执行三个实验，不覆盖归档。

```bash
export SOURCE="$HOME/cs/arch/eda/data/mgc_superblue12"
export DUCKDB_SDK="$HOME/cs/db/duckdb/sources/v1.5.6"
build=/tmp/ieda-nested-freeze.zUMVSvVZ
export SQLITE_BUILD="$build/full-sqlite" DUCKDB_BUILD="$build/full-duckdb"
CPU=2 bash "$bench/run_sb12_m9.sh" /tmp/sb12-layers.NSrhYyFO/run "$(mktemp -d)/sb12"
```

</details>

<details>
<summary>历史实验：固定旧库，D 组包含字段摘要，R/N 不含摘要（不生成本次结果）</summary>

从仓库根执行。仅复算不需要数据库或二进制：

```bash
bench=src/database/edadb/test/core_relational
data=$bench/results/sb12-layers/stops-perf
python3 -B "$bench/summarize_sb12_stops.py" "$data" | diff -u "$data/summary.tsv" -
```

重跑需要与上节相同的 Release 构建、SDK 和[固定输入](results/sb12-layers/read-inputs.sha256)。以下是本机路径，异机替换目录，不能混用其他批次的库。编译可并行，计时一律串行。

```bash
export SOURCE="$HOME/cs/arch/eda/data/mgc_superblue12"
export DUCKDB_SDK="$HOME/cs/db/duckdb/sources/v1.5.6"
build=/tmp/ieda-nested-freeze.zUMVSvVZ
export SQLITE_BUILD="$build/full-sqlite" DUCKDB_BUILD="$build/full-duckdb"
work=$(mktemp -d)/stops
SB12_STOP_MODE=perf CPU=2 JOBS=7 bash "$bench/run_sb12_stops.sh" /tmp/sb12-m9.xGRCoBPT/db "$work" all
python3 -B "$bench/summarize_sb12_stops.py" "$work/run" "$work/db-run" | diff -u "$work/summary.tsv" -
```

**可选：只跑原版与 R/N**。这是单轮预检，不是本批完整五轮的命令。沿用上面的环境和输入，另起输出目录，不运行 D 组和列向量替代版。末尾 `1` 改为 `5` 可只做五轮 R/N，复算轮数也要对应。

```bash
work=$(mktemp -d)/rn
SB12_STOP_MODE=perf CPU=2 JOBS=6 bash "$bench/run_sb12_stops.sh" /tmp/sb12-m9.xGRCoBPT/db "$work" rn 1
python3 -B "$bench/summarize_sb12_stops.py" --rn-rounds 1 "$work/run" | diff -u "$work/summary.tsv" -
```

核对字段改用 `SB12_STOP_MODE=verify`，另建 `work` 目录。[运行脚本](run_sb12_stops.py)核对 SQL、行数和计时边界。完整读导出 DEF 和核对 SHA-256 在计时外。新版 `run/families.tsv` 和 `summary.tsv` 用 `stop_mode` 标记 R/N 模式；旧样本无此列，按含摘要处理。

只复算历史单轮预检：

```bash
data=$bench/results/sb12-layers/rn-perf
python3 -B "$bench/summarize_sb12_stops.py" --rn-rounds 1 "$data" | diff -u "$data/summary.tsv" -
```

</details>

<details>

<summary>复测原单轮读写对照（含 §3.2.2 写入）</summary>

从仓库根运行。需要已完成的两套 Release 构建（本次为 GCC 10.5、`-O3`、CMake Makefiles、导出编译命令、关闭 EDADB 内置 profiling）。下列构建目录可替换为相同配置的本地路径。[构建脚本](build_sb12_probe.py#L181)只重编相关编译单元并重新链接，不修改生产源码。

```bash
set -eu
bench=src/database/edadb/test/core_relational
export SOURCE="$HOME/cs/arch/eda/data/mgc_superblue12"
build=/tmp/ieda-nested-freeze.zUMVSvVZ
work=$(mktemp -d)
for engine in sqlite duckdb; do
    for method in baseline m6 m7; do
        python3 "$bench/build_sb12_probe.py" --method "$method" \
            "$build/full-$engine" "$work/$engine-$method"
    done
done
python3 "$bench/run_sb12_methods.py" "$work" "$work/r1" --round 1 --cpu 2
```

[运行脚本](run_sb12_methods.py#L73)核对三个输入的 SHA-256，串行写新库、换进程重读，核对原生 DEF 摘要、15 类阶段记录和两种探针的调用次数。输出目录保留日志、`commands.tsv` 和 `probes.tsv`，临时库和导出 DEF 在核验后释放。追加轮次时将 `r1`、`--round 1` 同时换为 `r2`、`--round 2` 或 `r3`、`--round 3`，轮换三组顺序。

</details>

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
