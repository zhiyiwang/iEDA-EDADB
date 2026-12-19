# SQLite 与 DuckDB 关系表读取：优化步骤与复现

**看结果**：[test10 整库逐阶段对照](ispd19-test10-layers.md#读取) · [SB12 分阶段分析](superblue12-layers.md) · [双设计五轮基线](results/cherry13-serial/cherry13-v3-01/summary.md)。**看复现**：[本轮整库](#整库逐阶段复测) · [早期 P6–P8](#如何复测) · [早期 P9–P13](#p9-p13-复测)。

## 整库逐阶段复测

在 cherry13 串行运行。每个版本读相同后端的同一份 test10 数据库，另测原生 DEF。每轮改变执行顺序，不合并其他机器的数据。以[主报告](ispd19-test10-layers.md)的五轮配对结果判断整库效果；下文早期的小样本和单次实验只用于解释改动。

| 后端 | 累积版本（相邻两项比较） | 单独试验（不累加） | 固定输入 |
|---|---|---|---|
| 原生 iEDA | `def_init`，与 SQLite 基线共用可执行文件 | — | [布线 DEF 和原生参考导出](results/cherry13-serial/cherry13-v3-01/samples.tsv#L98) |
| SQLite | Ordered → P6 → P7.1 → P7.2 → P7.3 → P8 → P9 → P10 → P12 | 分别在 P9 上加 P11、P13 | [第 4 轮 SQLite 库，6.64 GB](results/cherry13-serial/cherry13-v3-01/samples.tsv#L102) |
| DuckDB | Ordered GetValue → P0 → P1 → P2 → P3 → P7.3 → P8 → P9 → P10 → P12 | P3 上分别加 P4、P5、P5b；P9 上分别加 P11、P13 | [第 4 轮 P3 库，3.49 GB](results/cherry13-serial/cherry13-v3-01/samples.tsv#L100) |

例如，P12 相对 P10 的差值反映复用层和过孔定义对**完整读取**的影响；P12 相对 P8 的差值包含 P9、P10、P12 三项。P11 和 P13 的数字不计入这条路径。

**复算，不重新计时**：在本目录执行。按同轮配对复算[原始汇总](results/cherry13-serial/test10-p0-p13-01/summary.md)，包括[未采用方案](ispd19-test10-history.md#附录未采用的实验方案)。主报告只列保留项。

```bash
python3 -B - <<'PY'
import json
from pathlib import Path
from run_test10_reads import report, rows, schedule
archive = Path("results/cherry13-serial/test10-p0-p13-01")
samples = rows(archive / "samples.tsv")
for sample in samples:
    for field in ("round", "total_ns", "Net_ns", "max_rss_kib", "cpu_pct"):
        if sample[field] != "NA":
            sample[field] = int(sample[field])
order = [[row["round"], row["engine"], row["stage"]] for row in samples]
assert order == json.loads((archive / "manifest.json").read_text())["order"]
assert order == list(map(list, schedule()))
assert report(samples, 5) == (archive / "summary.md").read_text()
print("135 samples verified")
PY
```

**复测**：本批已完成，不要在 `~/edadb-bench/test10-p0-p13-01` 重启。该目录保留 `bin/`、`code/`、`lib/`、`input/`、逐次资源记录和 `verified.json`。运行清单中的 HEAD 是测试前的基线，不含当时的本地改动。P12 源码和程序以[指纹](results/relational-read/p9-p13/checks.json)核对。[补编脚本](build_test10_reads.py)只补了 14 个整库程序，其余 12 个来自前批。单靠仓库内 TSV 不能重跑 iEDA。

如需复测历史矩阵，在 cherry13 的独立 `perf/relational-v3` 工作副本、同一套程序与输入上使用[串行脚本](run_test10_reads.py)。另建目录，复制 `input/` 和 `lib/`，给 `prepare` 的程序目录按 `<后端>-<阶段>/iEDA` 布置。脚本只接受带 `MARKER` 占位行的报告模板；应使用运行目录中保存的原始模板，**不要覆盖主工作区的精简报告**。在新目录执行 `python3 -B code/run_test10_reads.py run`；失败重启时会重验指纹并跳过已通过的记录。


## DuckDB P0 与 P3：早期同库对照

本表基线是 **P0 列向量直读**，不是逐格 `GetValue`。P3 累计加入直接比较父键、复用祖先键、连续下标免哈希查重。这个批次只改 EDADB 的 DuckDB 读取；不是后来的五轮基线，也不包含 P6–P13。

| 设计（完整 `edadb_read`） | P0 列向量直读 | P0 + P1–P3 | 耗时降低 | 加速比 | 进程峰值 RSS，前 → 后 |
|---|---:|---:|---:|---:|---:|
| [Superblue12](superblue12-layers.md)，布局 DEF 155.14 MB，3 对 | 44.15 s | **41.26 s** | **6.5%** | 1.07× | 4.49 → 4.52 GiB |
| [ISPD19 test10](ispd19-test10-layers.md)，布线 DEF 1.81 GB，1 对 | 331.62 s | **207.67 s** | **37.4%** | 1.60× | 19.67 → 19.67 GiB |

**差别主要在普通网布线。** test10 的普通 Net 恢复从 301.48 降至 177.59 s，解释了整库节省的 123.95 s 中的 123.90 s；Instance 仅从 17.72 降至 17.50 s。新版本仍有 **85.5%** 的读时间花在普通 Net。SB12 没有普通网布线，Net 从 17.81 降至 15.06 s，三组完整读分别少用 6.54%、7.04%、5.95%。

**测量边界**：SB12 的 15 类对象恢复从 27.37 降至 24.39 s，之后仍有 [`buildNet` 等处理](../../../manager/builder/builder.cpp#L374)。原生和两版数据库读取各输出 4,757,813 条[引脚网格坐标提示](../../../manager/builder/buildNet.cpp#L213)，均保留在命令计时内；test10 为零。没有单测日志耗时，DEF 一致也不代表这些坐标已有效。

[完整原始记录](results/relational-read/read.tsv)：`candidate=p3` 为上表，`p1` 为下一节的单项对照，`before` 均为 P0。SB12 最终版按旧新、新旧、旧新执行；时间与 RSS 各取中位数，降幅和加速比分别逐对计算 `1 − 新/旧`、`旧/新` 再取中位数。**test10 仅一对，不能据此推断多轮波动**。本轮不重测写入、SQLite 或原生 DEF 性能。

## P0–P5：逐步改了什么，效果如何？

**先看一条 Segment 怎样恢复。** 有序游标先核对它属于哪个 Net、哪条 Wire（P1），再为读取 Point 准备完整父键（P2）。遍历过程中要解码普通字段（P0），还要把 Point 放回正确位置（P3）。P4 尝试减少逐格判断，P5 尝试减少容器扩容。**保留 P0–P3；P4、P5 和 P5b 都从 P3 单独试验，未进入最终版。**

### P0 · 普通字段：从列向量直接取值（保留）

- **原来**：每个字段调用 `DataChunk::GetValue(列, 行)` 构造临时 `duckdb::Value`，再判空、提取 C++ 值。
- **改动**：[fetchNullableColumn](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L197) 先判断是否为扁平列，直接检查 NULL；非空且类型匹配时，[readMatchingColumn](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L238) 按行号访问数组，字符串按长度复制。其他格式或需转换的值走原路径，保留溢出检查。**仍逐行恢复对象，不是整列一次写入 iDB。**
- **依据**：[独立单测计数](results/relational-p0/read-path.tsv)中，`DbOrderedReadAll` 的 102,783 次普通字段读取全部改为直读，但 `fetchValue` 仍调用 47,734 次 `GetValue`。这引出了下一步的键比较优化；单测次数不是设计实测次数。

[完整读取，五台机器各一对](relational-p0.md)：每对在同一台机器读同一个文件，比较原版和 P0。表中时间取中位数，降幅先逐对计算再取中位数。Net 和 Instance 已包含在完整读中。

| 设计 | 完整读：原版 → P0 | 耗时降低 | 其中普通 Net | 其中 Instance | 更快 |
|---|---:|---:|---:|---:|---:|
| SB12 | 42.09 → 36.15 s | **14.3%** | 17.42 → 13.31 s | 9.42 → 7.55 s | 5/5 |
| test10 | 253.20 → 213.19 s | **15.8%** | 226.62 → 188.14 s | 16.00 → 14.67 s | 5/5 |

### P1 · 父子分组：直接比较外键（保留）

- **原来**：每次比较子行外键（FK）和当前父键，都先从子行取出临时 `Value`，再调用通用相等和大小比较。
- **改动**：[compareKey](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h#L153) 对同类型扁平列直接比较 32/64 位有符号、无符号整数；VARCHAR 按字节和长度比较，不复制子行字符串。NULL 键仍报错，浮点等类型仍用原比较逻辑。[代码差异](results/relational-read/steps/p1.diff)
- **不变**：[游标仍按完整祖先键判断归属](../../core/include/edadb/DbChildReadTraversal.h#L104)。相等才消费；已属于下一组则保留当前行；落在当前组之前的未匹配行报错。减少的是每次比较的工作，不是 SQL 次数。

[完整读取，cherry13 各一对](results/relational-read/read.tsv#L2)：重新测 P0 对照，不能拿上一表的五机中位数作分母。

| 设计 | 完整读：P0 → P0 + P1 | 耗时降低 | 其中普通 Net | 其中 Instance |
|---|---:|---:|---:|---:|
| SB12 | 50.71 → 47.64 s | **6.1%** | 20.49 → 17.75 s | 10.06 → 9.99 s |
| test10 | 332.02 → 259.77 s | **21.8%** | 302.11 → 222.09 s | 17.46 → 18.62 s |

test10 的普通 Net 少用 80.02 s，其他阶段合计多用 7.77 s，完整读净省 **72.25 s**。这是配对运行的差值，不是 `compareKey` 函数的独占时间。

### P2–P5 的对照范围：只恢复普通 Net Shadow

[抽样](sample_ordered_nets.cpp)按网名哈希选约 1/64 的普通网，保留每条网全部子表行。SB12 样本有 20,202 条网但没有 Wire；test10 有 14,002 条网、14,001 条 Wire、468,703 个 Segment、679,431 个 Point。因此涉及普通网布线的改动直接测 test10。

[计时](../ordered_paths/filler_net_read.cpp#L18)包含创建读取算子、恢复和释放 Net Shadow，不含开关库、根级 `fromShadow` 和最终 iDB 挂接。每个候选分别与表中的对照版交替运行，预热 1 对，正式 5 对。[原始记录](results/relational-read/net.tsv)中第 0 轮为预热。耗时为各自中位数，变化为逐对计算 `新 / 旧 − 1` 后的中位数，**负数更快**。各组独立复测，不能相加或当作整库收益。

| 步骤 | 设计 | 对照 → 候选 | 旧 → 新（ms） | 耗时变化 | 更快 |
|---|---|---|---:|---:|---:|
| P2 复用祖先键 | test10 | P1 → P2 | 2,290.05 → 1,919.93 | **−16.20%** | 5/5 |
| P3 连续下标免哈希查重 | test10 | P2 → P3 | 1,924.17 → 1,811.31 | **−5.93%** | 5/5 |
| P4 缓存列格式和类型 | SB12 | P3 → P3 + P4 | 93.62 → 95.80 | +2.34% | 0/5 |
| P4 缓存列格式和类型 | test10 | P3 → P3 + P4 | 1,811.42 → 1,825.68 | +1.03% | 0/5 |
| P5 预留两个指针位置并尾插 | test10 | P3 → P3 + P5 | 1,814.82 → 1,792.74 | −1.29% | 4/5 |
| P5b 只尾插，不预留 | test10 | P3 → P3 + P5b | 1,814.58 → 1,811.37 | −0.15% | 4/5 |

### P2 · 为后代准备键：同一父组只复制一次（保留）

- **原来**：Segment 已经通过 P1 的归属检查，但为了给 Point 等后代提供完整路径，又从每条 Segment 记录读取 Net 键、Wire 键和本行主键（PK）。
- **改动**：[readOrderedGroup](../../core/include/edadb/backend/duckdb/DbTableOpSelect4Duckdb.h#L644) 进入同一 Wire 的 Segment 组时复制一次父路径；[captureCurrentKey](../../core/include/edadb/backend/duckdb/DbTableOpSelect4Duckdb.h#L285) 每行只更新最后的 Segment 主键。叶子表无需保存后代用的键。[代码差异](results/relational-read/steps/p2.diff)
- **效果**：若一条 Wire 有 34 个 Segment，原先构造下一级路径要从行中取键 34 × 3 = 102 次，现在只取 34 次本行主键，另复制一次父路径。按[全量 30,315,719 条 Segment](results/ispd19-test10-layers/paired/queries.tsv#L33)估算，省约 6,063 万次重复取键，不是减少这么多条查询。抽样耗时降低 **16.20%**。

### P3 · 放回 vector：连续下标不用哈希表（保留）

- **原来**：即使按 `0, 1, 2, …` 到达，也要把每个位置插入 `unordered_set` 以检查重复。
- **改动**：[P3](results/relational-read/steps/p3.diff) 从空 vector 开始，连续前缀长度为 n 时，下标 n 一定是新位置。首次跳号或反序才补建查重集合。后续 [P7.3](../../core/include/edadb/DbChildReadTraversal.h#L42) 改为目标槽或位图查重。通用稀疏集合可留空；[普通 Net 的 Point](results/relational-read/p6-p8/positions.tsv) 必须完整，`0,3,1,2` 可恢复，`0,3,1` 缺位、`0,3,0` 重复，均报错。
- **效果**：test10 样本中 257,975 个 Segment 含 1 个 Point，210,728 个含 2 个，所有组的 Point 下标都从零连续。抽样耗时降低 **5.93%**。

### P4 · 每个 DataChunk 缓存列类型（撤回）

- **原来**：取值时直接询问当前列的向量格式和类型。**试验**：每次取到新结果块，就遍历各列，将扁平列的类型和非扁平标记存入 `flat_types`，判空、比较键和取值时查数组。[代码差异](results/relational-read/steps/p4.diff)
- **结果**：SB12 慢 **2.34%**，test10 慢 **1.03%**，10 对均未获益。缓存本身需要填充和读取；本轮未分开计时这两项，不能断言具体哪项导致变慢。

### P5 · 减少 Shadow 指针集合扩容（撤回）

- **原来**：位置超出当前长度时先 `resize` 补空指针，再按下标赋值。**[P5](results/relational-read/steps/p5.diff)** 在首次连续写入时 `reserve(2)`，随后用 `push_back` 尾插；**[P5b](results/relational-read/steps/p5b.diff)** 只改尾插。两版对非尾部位置都沿用按下标放置，不改变单个对象的创建、转换或所有权。
- **早期抽样**：相对 P3，P5 快 **1.29%**，P5b 快 **0.15%**，均为 4/5 对更快。后续[五轮整库](ispd19-test10-history.md#附录未采用的实验方案)分别快 0.57%、慢 0.49%。不将固定预留两个位置的假设推广到所有指针集合。

## P0–P5 的复现和校验

- 2026-12-17，cherry13，iEDA `6928960b4`、core `95e5083` 加[读改动](../../core/md/duckdb-relational-cpp-api-plan.md)，DuckDB 1.5.6，1 线程，CPU 2，Ordered，Release，core profiling OFF。独立进程串行读同一文件，不清系统缓存。[输入摘要](results/relational-p0/inputs.sha256) · [各阶段头文件和二进制摘要](results/relational-read/versions.tsv)。本次重编相关库再链接，启动横幅沿用旧 CMake 配置的 Ordered Scan v1 字符串，不能用于区分版本。
- [完整读脚本](run_relational_read.py)先核对输入和原生 DEF 摘要，读前读后核对 DB 摘要，每次导出与原生 iEDA 导出逐字节比较。计时仅含 [`edadb_read`](physical_roundtrip.tcl#L23)，含开库、恢复及 iDB 后处理，不计 LEF 和验证导出。
- [回归回执](results/relational-read/checks.json)：最终 DuckDB core 54/54；[双后端各 15 例](verify_release.py)严格 DEF 往返、重复键失败后 41 张表为空及重试通过；[反序多矩形用例](../ordered_paths/graph.cpp)原生、Lookup、Ordered 三者 DEF 和 1,785 条反向引用、2 条虚拟点记录一致。抽样测试只核对 Net/Wire/Segment 计数，不替代上述验证。

以下历史命令须在[还原至 P3 的源码副本](#如何复测)中从本目录运行。设 `BUILD` 为匹配源码且已构建的 DuckDB Release 目录（Makefiles、含 compile_commands.json），`DB` 为原版写出的已关闭关系库，`DEF` 为设计输入，`NATIVE` 为同输入的原生导出。另需 DuckDB SDK 的头文件及动态库目录 `SDK`。

```bash
work=$(mktemp -d)
cp -a ../../core/include "$work/p0"
for stage in p3 p2 p1; do
  patch -R --fuzz=0 -p1 -d "$work/p0" < "results/relational-read/steps/$stage.diff"
done
python3 build_sb12_probe.py "$BUILD" "$work/before" --release-include "$work/p0"
python3 build_sb12_probe.py "$BUILD" "$work/after" --release-include ../../core/include
taskset -c 2 python3 run_relational_read.py sb12 "$DEF" "$DB" "$NATIVE" \
  "$work/before/iEDA" "$work/after/iEDA" "$work/sb-final" --rounds 3
```

test10 换用对应输入、库、原生导出和新输出目录，首个参数为 `test10`、`--rounds 1`。P1 的 test10 单独对照使用 `--reverse`。局部实验从 P0 副本依次应用 [P1 → P2 → P3](results/relational-read/steps/) 的差异，P4、P5、P5b **各从 P3** 单独应用。以下示例测一个版本，对两个版本交替执行最后一行：

```bash
g++ -O2 -std=c++17 sample_ordered_nets.cpp -I"$SDK" -L"$SDK" -Wl,-rpath,"$SDK" -lduckdb -o "$work/sample"
"$work/sample" "$DB" "$work/net.db"
python3 build_net_read.py "$BUILD" ../../core/include "$work/p3-net"
EDADB_BENCH_DUCKDB_THREADS=1 IEDA_EDADB_READ_MODE=ordered EDADB_STAGE_TIMING=0 \
  taskset -c 2 "$work/p3-net/net_read" "$work/net.db" ordered
```

[抽样工具](sample_ordered_nets.cpp)按 `hash(Net 名) % 64 = 0` 从 8 张表复制数据，不复制索引和约束。[独立程序](build_net_read.py)关闭 LTO，两侧编译配置相同；不能将局部耗时乘 64 推算整库。

## 如何复测

[完整 test10 报告](ispd19-test10-layers.md#读取)集中列出 P6–P13 的对比数字。本节只说明版本和命令。P6 只改 SQLite Point，P7.1–7.2 只改 SQLite 父键处理，P7.3 是两库共用的位置检查，P8 在 adapter 交换普通 Point 向量。[逐步差异](results/relational-read/p6-p8/) · [P8 程序及源码摘要](results/relational-read/p6-p8/versions.tsv)。

**源码版本**：在不含构建产物的独立源码副本中操作，不在工作区或当前子模块执行下面的逆补丁。以包含 P12 的 iEDA 和配套 core 为起点，不能只检出测试前的 `6928960b4` / `95e5083`。在副本根目录每次单独应用一个补丁；按需要停在对应步骤：

```bash
steps=src/database/edadb/test/core_relational/results/relational-read
for stage in p12 p10 p9; do
  git apply -R --unidiff-zero "$steps/p9-p13/$stage.diff" || exit 1
done
# 此时是 P8；仅复现历史 P3 时继续
for stage in p8 p73 p72 p71 p6; do
  git apply -R --unidiff-zero "$steps/p6-p8/$stage.diff" || exit 1
done
```

每一版须使用**对应的 adapter 源码和 core 头文件**，不能只替换 include。配置 Release、关闭 core profiling、导出 `compile_commands.json`。整库读可用 [build_sb12_probe.py](build_sb12_probe.py) 的 `--release-include` 模式重编和链接，不插探针。复用构建目录时启动横幅可能为空或沿用旧版本号，按样本中的程序 SHA-256 核对。

以下从本目录运行。`DUCK_SAMPLE` 是上节生成的 DuckDB Net 样本，`DUCK_SQL` 用 [duck_sql.cpp](../net_identity/duck_sql.cpp) 编译，`SQLITE_DB` 是同一设计已关库的 SQLite 文件。整库对照使用同一后端的两个 iEDA 程序，`NATIVE` 是原生 iEDA 导出的参考 DEF，`OUT` 必须是新目录。

```bash
"$DUCK_SQL" "$DUCK_SAMPLE" 'SELECT _net_name_sd FROM iNetSD ORDER BY 1' > "$work/names"
python3 sample_sqlite_nets.py "$SQLITE_DB" "$work/names" "$work/sqlite-net.db"
taskset -c 2 python3 run_relational_read.py test10 "$design/15.t10.def" "$SQLITE_DB" \
  "$NATIVE" "$BEFORE" "$AFTER" "$OUT" --backend sqlite --rounds 5
```

DuckDB 换成对应的库、两个程序及新输出目录，指定 `--backend duckdb`。脚本每轮交替先后顺序，校验 DB 指纹及导出 DEF；此处五轮是复测示例；实际轮数以各批的原始样本为准。

## P9-P13 复测

[早期抽样与保留理由](ispd19-test10-history.md#p9-p13-分步读取对照) · [代码差异与逐轮样本](results/relational-read/p9-p13/) · [最终源码和校验指纹](results/relational-read/p9-p13/checks.json)。

- 在 P8 副本上应用 `p9.diff` 得到 P9；从 P9 **分别**应用 `p10.diff`、`p11.diff`、`p13.diff`，编译三个独立候选。P12 单测使用 P9 + `p12.diff`。整库新版为 P9 + P10 + P12。从当前代码反向生成 P8 和正向生成三个候选的头文件已与实测副本逐一核对。
- 下面的 `work` 用同一绝对路径。各版从自己的 `test/core_relational` 目录执行构建，`stage` 取 `p8 p9 p11 p10 p13` 中对应的一项，`SQL_BUILD`、`DUCK_BUILD` 为匹配的 iEDA Release 构建目录。只在所有版本就绪后串行执行测量。

```bash
mkdir -p "$work/$stage"
python3 build_net_read.py "$SQL_BUILD" ../../core/include "$work/$stage/sql"
python3 build_net_read.py "$DUCK_BUILD" ../../core/include "$work/$stage/duck"

taskset -c 2 python3 run_net_steps.py "$work/sqlite-net.db" "$work/sqlite.tsv" \
  "$work"/{p8,p9,p11,p10,p13}/sql/net_read
taskset -c 2 python3 run_net_steps.py "$DUCK_SAMPLE" "$work/duckdb.tsv" \
  "$work"/{p8,p9,p11,p10,p13}/duck/net_read
```

[P12](sample_wire_restore.cpp) 用同一程序切换直接查找和复用定义，不把加载 LEF、DEF 与读库计入。只需原设计的合并 LEF 和 DEF 中截至 `END VIAS` 的定义：

```bash
mkdir -p "$work/p12"
sed '/^END VIAS$/q' "$design/15.t10.def" > "$work/vias.def"
echo 'END DESIGN' >> "$work/vias.def"
python3 build_net_read.py "$SQL_BUILD" ../../core/include "$work/p12/restore" sample_wire_restore.cpp
taskset -c 2 python3 run_net_steps.py "$work/sqlite-net.db" "$work/restore.tsv" \
  "$work/p12/restore/net_read" --wire "$design/tech.lef" "$work/vias.def"
```

[测量脚本](run_net_steps.py)检查设计计数和文件摘要，保留第 0 轮预热，正式轮为 1–5。整库沿用上节命令，`--rounds 1`；DuckDB 先 P8 后新版，SQLite 加 `--reverse` 先新版后 P8。

## P15、P16：Net 分配与恢复时机

**整库诊断**：以 iEDA `ed0bb4faa` / core `f9a08f3` 为起点。用 [build_sb12_probe.py](build_sb12_probe.py) 的 `--split-read` 重编两个后端；沿用 test10 的 [Tcl](physical_roundtrip.tcl)。`SOURCE` 为上文的 `input/`；SQLite 直接读取归档，DuckDB 默认以可写模式打开，使用相同 SHA-256 的临时副本。以下对每个后端各执行一次，`engine` 为 `sqlite` 或 `duckdb`，`BUILD` 为匹配的 Release 构建目录，`work` 为新建的绝对路径。

```bash
python3 build_sb12_probe.py --split-read "$BUILD" "$work/$engine"
export MODE=read EDADB_BENCH_COMBINED_LEF=1 EDADB_BENCH_DUCKDB_THREADS=1
export EDADB_STAGE_TIMING=1 IEDA_EDADB_READ_MODE=ordered SOURCE DB
export INPUT="$SOURCE/15.t10.def" OUTPUT="$work/$engine.def"
/usr/bin/time -v -o "$work/$engine.time" taskset -c 2 "$work/$engine/iEDA" -v -script physical_roundtrip.tcl > "$work/$engine.log" 2>&1
cmp "$OUTPUT" "$SOURCE/native.def"
grep -a 'SB_TIME.*iNetSD' "$work/$engine.log"
grep -a '^SB_SQL' "$work/$engine.log" | cut -f2- | grep 'FROM "iNetSD' > "$work/$engine.sql"
g++ -std=c++17 -O3 sb12_db_read.cpp -I"$SDK" -L"$SDK" -Wl,-rpath,"$SDK" -lduckdb -lsqlite3 -o "$work/db-read"
mode=scalar; if [ "$engine" = duckdb ]; then mode=vector; fi
taskset -c 2 "$work/db-read" "$engine" "$mode" "$DB" "$work/$engine.sql" 8 92647737
```

逐表重放时，每条 SQL 单独启动一次 `db-read`，传入只有该语句的文件，末两项改为 `1` 和[该表的实际行数](results/ispd19-test10-layers/sqlite-tables.tsv)。`query_s` 从建连和配置完成算起，含 prepare、执行、取列和摘要；不含开库及关库。不把单条重放之和当作整库耗时。各表摘要按返回顺序计算；只按父键分组的叶子表，组内顺序可以不同。

**布线抽样**：沿用上文 1/64 的 SQLite、DuckDB 样本和 `vias.def`。在临时副本应用 [P15](results/relational-read/p15-p16/p15.diff)，不替换生产头文件。P16 与 P12 用同一程序，只切换恢复时机。以下命令从本目录执行。

```bash
cp -a ../../idb "$work/idb"
git -C "$work/idb" apply --unidiff-zero "$PWD/results/relational-read/p15-p16/p15.diff"
for engine in sqlite duckdb; do
  BUILD="$SQL_BUILD"; if [ "$engine" = duckdb ]; then BUILD="$DUCK_BUILD"; fi
  mkdir "$work/$engine-sample"
  for layout in pointers values; do
    adapter=../../idb; if [ "$layout" = values ]; then adapter="$work/idb"; fi
    python3 build_net_read.py "$BUILD" ../../core/include "$work/$engine-sample/$layout" \
      sample_net_geometry.cpp --adapter "$adapter"
  done
done
taskset -c 2 python3 run_net_geometry.py "$work" "$work/sqlite-net.db" "$DUCK_SAMPLE" "$SOURCE/tech.lef" "$work/vias.def"
```

[抽样程序](sample_net_geometry.cpp)从创建 Net 读取算子计至布线恢复、根排序和布线 Shadow 释放完成，保留最终 Wire；不含 LEF、Via 定义加载、Pin 挂接、验算及关库。[驱动](run_net_geometry.py)轮换顺序，预热一轮，正式五轮。若底层构建目录来自旧版，需用 `--libraries` 指向以匹配版本重编的四个静态库，不能和旧 adapter 混链。

另在新目录用 `--count-new` 编译，在相同样本上运行 `net_read DB LEF VIA_DEF deferred`（P12、P15）或 `early`（P16）。`NET_NEW` 统计同一计时区间、当前线程可被 GNU ld 包装的标量 `operator new` 调用与累计请求字节；不含动态库内部的分配，也不等于峰值内存。

**交叉验证**：两库、三个版本、六轮计时和独立计数均得到 14,002 条 Net、14,001 条 Wire、468,703 个 Segment、679,431 个 Point、195,517 个 Via，坐标及顺序摘要一致。这里只核对布线样本，不代替完整 DEF 与 Pin 归属验证。

P15 的分配差值可以从输入复算。在本机构建里，Segment Shadow 为 136 B，指针为 8 B。按完整 Wire 父键统计每组的 Segment 数 `n`，本次 libstdc++ 逐个追加时容量从 1 翻倍，直到首次不小于 `n`。把所有组历次申请的容量相加得到 1,311,991 个槽。P15 相对 P12 多申请 `1,311,991 × (136 − 8) − 468,703 × 136 = 104,191,240 B`，与两库[独立计数](results/relational-read/p15-p16/allocations.tsv)完全一致。扩容策略不是 C++ 标准保证。

## Segment 和 Point 读取诊断

[结果与取舍](ispd19-test10-layers.md#segment-和-point为什么慢) · [全量单次](results/relational-read/net-scan/full.tsv) · [抽样五轮](results/relational-read/net-scan/sample.tsv) · [保序对照](results/relational-read/net-scan/layout.tsv)

在 cherry13、CPU 2 上串行重放 P12 捕获的第 5、8 条 Net 查询。Segment 返回 12 列，Point 返回 6 列。沿用同一对完整快照与 1/64 样本；SQLite 3.37.2，DuckDB 1.5.6 单线程。每条查询用新进程，不清系统缓存。

- [计时程序](net_scan.cpp)：从 prepare 到释放查询结果。SQLite 执行 `step`，DuckDB 执行 `Execute(params, false)` 并 `Fetch` 全部块。`cursor` 仅计行，仍包括引擎执行和结果生成；`all` 再逐行取列或按块逐列取值并算摘要。不含开关库、建索引、生成编号、Shadow 与 iDB 恢复。
- [查询对照](run_net_scan.py)：`ordered` 为原 SQL，`scan` 只去掉 `ORDER BY`，`integer` 仅从排序键删除网名，后两者不能保证父组顺序。`skip_name`、`skip_fk` 只让客户端跳过网名或全部父键，查询投影不变。计划在计时外按后端和 SQL 分别复核；`sorts` 是 SQLite 实际排序次数，DuckDB 记为 −1。
- [保序对照](run_net_layout.py)：只在临时副本上测试。SQLite 用 `INDEXED BY` 分别固定原索引和覆盖全部投影的索引。DuckDB 按根网名的 C 排序生成 `BIGINT net_rank`，逐名核对序号；同一副本分别按网名或编号排序，后续键和返回列都不变。编号仅对本次快照有效，不是持久化身份。
- 全量每种一次。抽样第 0 轮预热，第 1–5 轮轮换或交替执行；同轮两表秒数相加，再取中位数。降幅取同轮 `1 − 候选 / 对照` 的中位数。核对行数、非父键摘要 `payload` 和同一取值方式下不依赖行序的 `bag`；`sequence` 反映返回顺序。Point 同父组内未按下标排序，不能要求其原始返回序列相同。

**对照解释**：同样取全字段，去掉全部排序要求后，两表抽样耗时分别下降 13.53%（SQLite）、78.26%（DuckDB），但两库返回次序均变化。只让客户端跳过全部父键则分别下降 18.59%、2.28%，含少算摘要的收益。DuckDB 直接删第一排序键下降 45.54%，但破坏父组顺序；不能把它当成保序编号的 28.81%。

**验算**：计时结束后，按完整父键逐组比较两种读法，检查下标范围、重复和按下标还原的坐标。两库均为 468,703 组、679,431 个点，规范化结果 SHA-256 均为 `c68d7c82e71f47765a0f29c8255d3758ae4d0cac06cd98a37be34da2c4183cca`。DuckDB 导出为 JSON 仅用于这一步，不计入取值。归档时逐库重取执行计划，纠正了相同 SQL 共用缓存造成的 DuckDB 无序查询计划误标，计时、行数和摘要未改。

从本目录执行。先指定 `DUCK_SAMPLE` 和 `SQLITE_SAMPLE`（[按相同网名抽样](#如何复测)），以及含 DuckDB 头文件和库的 `SDK`；所有新文件只写入临时目录。

```bash
root="$HOME/edadb-bench/test10-p0-p13-01"
export LD_LIBRARY_PATH="$root/lib"
diag=$(mktemp -d)
g++ -std=c++17 -O3 -DNDEBUG -Wall -Wextra -isystem "$SDK" net_scan.cpp \
  -L"$SDK" -Wl,-rpath,"$SDK" -lduckdb -lsqlite3 -o "$diag/net-scan"
g++ -std=c++17 -O2 -I"$SDK" ../net_identity/duck_sql.cpp -L"$SDK" -lduckdb -o "$diag/duck-sql"
taskset -c 2 python3 -B run_net_scan.py "$diag/net-scan" sample "$SQLITE_SAMPLE" "$DUCK_SAMPLE" "$diag/sample.tsv"
taskset -c 2 python3 -B run_net_scan.py "$diag/net-scan" full "$root/input/sqlite.db" "$root/input/duckdb.db" "$diag/full.tsv"
taskset -c 2 python3 -B run_net_layout.py "$diag/net-scan" "$diag/duck-sql" "$SQLITE_SAMPLE" "$DUCK_SAMPLE" "$diag/layout"
```
