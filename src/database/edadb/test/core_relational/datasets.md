# 三套物理设计数据集：Sky130 GCD filler、Superblue12 与 ISPD19 test10

**SB12 的实例最多，test10 的布线数据最多，Sky130 GCD 则能用一个小设计展示从引脚连接到实际走线的完整结构。** 一条普通网（Net）在布线前描述哪些引脚相连，布线后还会记录线路怎么走、在哪里换层。

| 数据集 | 物理设计阶段 | DEF 大小 | 实例数 | 有布线记录的普通网 / 普通网总数 |
|---|---|---:|---:|---:|
| Sky130 GCD filler | 布线后插入填充单元 | 726.16 kB | 2,604 | 677 / 677（100%） |
| ISPD 2015 Superblue12（SB12） | 芯片规划完成，标准单元待放置 | 155.14 MB | 1,287,037 | 0 / 1,293,413（0%） |
| ISPD 2019 test10 | 初始详细布线后 | 1.81 GB | 899,404 | 895,075 / 895,253（99.98%） |

三者是独立设计，不是同一设计的三个阶段或等比放大。布线覆盖率只统计 DEF 中有布线记录的普通网，不代表电气连通或通过设计规则检查（DRC）。

## 1. 从一条网看三套设计的区别

**Sky130 GCD filler：677 条普通网都有布线。** 文件名中的 `iPL` 指执行填充的工具，不代表布线前的放置结果。仓库的[默认流程](../../../../../scripts/design/sky130_gcd/run_iEDA.sh#L37)先运行 iRT 布线，再由 [iPL 插入填充单元](../../../../../scripts/design/sky130_gcd/script/iPL_script/run_iPL_filler.tcl#L24)：

| GCD 的三个输出 | 实例数 | 普通网数 | 有布线记录的普通网 |
|---|---:|---:|---:|
| 放置后 `iPL_result.def` | 1,458 | 675 | 0 |
| 布线后 `iRT_result.def` | 1,460 | 677 | 677 |
| **填充后 `iPL_filler_result.def`（本次选用）** | **2,604** | **677** | **677** |

最后一步新增 **1,144 个填充单元**，普通网数量不变。以第一条网 `ctrl$a_mux_sel[0]` 为例，它只连接两个实例引脚，但实际走线包含 1 条 Wire、4 个线段（Segment）、6 个坐标点（Point）和 2 个过孔引用（ViaRef）。

**SB12：连接很多，但普通网没有走线。** 这是由 DAC 2012 设计改编的 28 nm 布局竞赛输入。芯片边界和布局行已确定，89 个实例固定，其余尚未放置。普通网有 **477.30 万个连接端点**，但还没有线段和坐标；电源和地网 VDD、VSS 则已有布线。竞赛的 65% 是最大利用率，不是放置完成率。LEF 声明 9 个布线层，[竞赛说明第 12 页](https://ispd.cc/contests/15/web/benchmarks/ispd_2015_contest_benchmark_description.pdf#page=12)规定信号布线范围为 M1–M7。

**test10：实例比 SB12 少，但普通网包含超过 3,000 万个线段。** 选用冠军 Dr. CU（队号 15）的布线结果。这个 32 nm 四核设计含 16 个存储块。未布线的 178 条普通网都只有一个端点；有布线的网平均有 33.87 个 Segment，中位数 16，P95 为 103，最多 19,555。[竞赛结果包](https://drive.google.com/file/d/1DJfvEa3clBh-fQxO2vasjzk-tljPyxIK/view?usp=sharing)中的 `test10/rpt/15.ta.eval.score.rpt` 报告 0 条开路网，但仍有 7,967 项金属/切割层短路，不能当作签核完成的版图。

## 2. 设计规模与普通网的嵌套深度

| DEF 与 LEF 统计 | Sky130 GCD filler | SB12 | test10 |
|---|---:|---:|---:|
| DEF 版本 / 每微米数据库单位 | 5.8 / 1,000 | 5.7 / 1,000 | 5.8 / 2,000 |
| 芯片尺寸（mm） | 0.14996 × 0.150128 | 1.4208 × 2.0720 | 2.0062 × 2.1507 |
| 布局行 / LEF 单元模板 | 39 / 418 | 2,294 / 2,081 | 1,281 / 71 |
| **实例总数** | **2,604** | **1,287,037** | **899,404** |
| 未放置 / 已放置 / 固定 | 0 / 1,785 / 819 | 1,286,948 / 0 / 89 | 0 / 899,325 / 79 |
| 顶层引脚 / 普通网 / 特殊网 | 56 / 677 / 2 | 5,908 / 1,293,413 / 2 | 3,221 / 895,253 / 2 |
| 普通网端点：实例引脚 + 顶层引脚 | 1,730 + 54 | 4,767,082 + 5,908 | 3,954,278 + 3,221 |
| 每条普通网端点数：中位数 / P95 / 最大 | 2 / 5 / 19 | 2 / 9 / 8,488 | 2 / 10 / 2,762 |
| 特殊网 Segment | 639 | 50,534 | 4,008 |

以普通 Net 为第 1 层，仅统计实际非空的子集合。这里的层数指 **iDB 对象关系**，不是芯片模块层次。

| 普通网对象路径与数量 | Sky130 GCD filler | SB12 | test10 |
|---|---:|---:|---:|
| 普通 Net 最深层数 | 4 | 2 | 4 |
| Net → 引脚引用 | 1,784 | 4,772,990 | 3,957,499 |
| Net → Wire | 677 | 0 | 895,075 |
| Net → Wire → Segment | 8,997 | 0 | 30,315,719 |
| Net → Wire → Segment → Point | 14,256 | 0 | 43,966,661 |
| Net → Wire → Segment → ViaRef | 3,716 | 0 | 12,617,530 |

Sky130 和 test10 的普通网都能从 Net 追到第 4 层的坐标点或过孔引用。SB12 的普通网只到第 2 层的引脚引用，但特殊网仍有四层布线结构。ViaRef 统计过孔使用次数，不是过孔定义数。三套输入均未出现同一普通网有多个 Wire 或含虚拟点的情况。

统计依据：[Sky130 对象计数](results/20261130-7e35b3c1/check/tables.tsv) · [SB12 对象计数](results/sb12-layers/queries.tsv) · [test10 对象计数](results/ispd19-test10-layers/sqlite-tables.tsv)与 [DEF 计数](results/ispd19-test10-layers/def-counts.txt)。放置状态取自 DEF 的 `COMPONENTS`；普通网端点只计 `NETS` 中布线属性前的连接对，排除坐标和 `SPECIALNETS`，分位数按最近秩计算。

## 3. LEF 与 DEF 文件大小

| 文件 | Sky130 GCD filler | SB12 | test10 |
|---|---:|---:|---:|
| 工艺与单元 LEF | 1 份技术 LEF + 28 份单元 LEF，共 184.82 MB | 75.12 kB + 3.79 MB | 合并 LEF 326.01 kB |
| **DEF 文本** | **726.16 kB** | **155.14 MB** | **1,814.84 MB** |
| LEF + DEF 合计 | 185.55 MB | 159.00 MB | 1,815.17 MB |

**为什么 Sky130 的文件合计比 SB12 大？** LEF 描述可用的工艺与单元库，DEF 描述实际设计。Sky130 默认库中的 4 个 SRAM LEF 就有 182.36 MB，但 GCD 没有实例化这些 SRAM。表中均为解压后的大小（1 MB = 10⁶ 字节）。

## 4. 数据来源与选用文件

- **Sky130 GCD filler**：由仓库的 [GCD 网表](../../../../../scripts/design/sky130_gcd/result/verilog/gcd.v)和[设计流程](../../../../../scripts/design/sky130_gcd/run_iEDA.sh)生成。使用 [HS 库清单](../../../../../scripts/design/sky130_gcd/script/DB_script/db_path_setting.tcl#L7)中的 `sky130_fd_sc_hs.tlef` 及标准单元、I/O 和 SRAM LEF，配套 DEF 为本地生成的 `scripts/design/sky130_gcd/result/iPL_filler_result.def`。[输入指纹](../../../../../scripts/edadb/performance/duckdb-filler/results/appender-v2-fourway/manifest.json)
- **SB12**：[竞赛设计表](https://ispd.cc/contests/15/web/benchmark.html) · [下载页](https://ispd.cc/contests/15/web/downloads.html) · [竞赛包](https://ispd.cc/contests/15/web/benchmarks/ispd_2015_contest_benchmark.tgz)（129.13 MB）。取 `~/cs/arch/eda/data/mgc_superblue12/` 下的 `tech.lef`、`cells.lef` 和 `floorplan.def`。配套 `design.v`（101.21 MB）和 `placement.constraints` 不计入 LEF + DEF 大小。[输入指纹](results/sb12-layers/read-inputs.sha256)
- **test10**：[竞赛介绍](https://www.ispd.cc/contests/19/) · [输入包](https://www.ispd.cc/contests/19/benchmarks/ispd19_test10.tgz)（110.76 MB）取合并 LEF `ispd19_test10.input.lef` · [选手输出包](https://drive.google.com/file/d/1DJfvEa3clBh-fQxO2vasjzk-tljPyxIK/view?usp=sharing)（820.90 MB）取 `test10/def/15.t10.def`。输入包中的 `ispd19_test10.input.def`（134.57 MB）没有普通网布线，不是本次选用的文件。[输入指纹](results/ispd19-test10-layers/inputs.sha256)
