# 交接：把关系版读取优化带到 DuckDB Nested / Parquet

**第一步不是合并分支，而是核对嵌套版还在哪些地方逐元素做了重复工作。** 优先验证 Shadow 返回的连续下标能否免哈希查重。嵌套版已从列向量取值，也没有逐层 FK 游标。本文仅交接，未切换、合并或修改目标分支。

## 1. 先分清三个版本

| 位置 | 基线 | 应看的内容 |
|---|---|---|
| iEDA `~/cs/arch/eda/iEDA-EDADB` | `perf/relational-v3`，`milestone/ieda-ispd19-test10-results-v1` = `6928960b4` | [关系版原始对照](relational-p0.md)、[P0–P5 实现和结果](relational-read.md)、[cherry13 同机复测](cherry13-serial.md) |
| 其子模块 `src/database/edadb/core` | `95e5083`，Appender v2，**P0–P3 是工作区增量，不在这个 SHA 里** | [标量与父键](../../core/include/edadb/backend/duckdb/DbStatement4Duckdb.h)、[祖先键与位置](../../core/include/edadb/backend/duckdb/DbTableOpSelect4Duckdb.h)，[源码和二进制摘要](results/relational-read/versions.tsv) |
| 独立 EDADB `~/cs/arch/eda/edadb` | `codex/duckdb-nested-parquet`，`3a521fd` = `milestone/edadb-duckdb-nested-readwrite-20261210` | `include/edadb/backend/duckdb/nested/` 和 `test/integration/`。它与 `95e5083` 的共同祖先是 `494ce79`，不是在本轮关系版上直接派生 |

**目标仓库另有本地未合入工作**：交接时独立仓库实际在 `95e5083`（detached 且工作区有修改），不是目标分支。以 `3a521fd` 为父提交的 stash `28dcabe6a3dd3a8fc3bb883e3c265096bdbadd7f` 包含嵌套读写、校验、测试和报告。它只在本机，不是目标标签的一部分。不要直接 `stash pop`，也不要把里面的写优化混入本轮读对照。

先在 cherry13 只读检查，后续在独立干净工作树验证。若关系版改动已提交，改用实际提交与 `95e5083` 比对；[P1](results/relational-read/steps/p1.diff) 的起点已含 P0。

```bash
core="$HOME/cs/arch/eda/iEDA-EDADB/src/database/edadb/core"
repo="$HOME/cs/arch/eda/edadb"
nested=include/edadb/backend/duckdb/nested
saved=28dcabe6a3dd3a8fc3bb883e3c265096bdbadd7f
git -C "$core" diff 95e5083 -- include/edadb/backend/duckdb test/duckdb
git -C "$repo" status -sb
git -C "$repo" rev-parse codex/duckdb-nested-parquet "$saved^1"
git -C "$repo" diff "$saved^1" "$saved" -- "$nested"
git -C "$repo" show "$saved^3:test/integration/results/list-tag-20261213/report.json"
```

## 2. 哪些改动适用

关系版改的是完整读取中的 C++ 解码与组装，未换 SQL、schema、事务、写入或 iEDA adapter。目标分支的 `relational/` 与 `nested/` 分开实现，改前者不会自动加速后者。

| 关系版步骤 | 嵌套版应做什么 |
|---|---|
| P0：扁平列直接判空、取值，避免构造 `duckdb::Value` | **已有同类路径**。`DbStatement4Duckdb.h:107` 用 `duckdb_fetch_chunk`，`DbTableOpHelper4Duckdb.h:87` 的 `readScalar` 用 `duckdb_vector_get_data`。先数每块类型校验、子列访问次数，不移植 C++ `FlatVector` 代码。 |
| P1：直接比较子行 FK；[P2](results/relational-read/steps/p2.diff)：同组只复制一次祖先键 | **没有对应操作**。`DbTableOpBase4Duckdb.h:292` 直接用 LIST 的 `offset/length` 取当前父对象的元素范围。保留边界检查，不能因省略 FK 比较而删掉子对象主键的 NULL 和重复检查。 |
| [P3](results/relational-read/steps/p3.diff)：连续下标免哈希查重 | **首个候选**。`DbTableOpBase4Duckdb.h:312` 的 `positions` 检查 vector 目标位置；`:301` 的 `keys` 检查局部主键，不能混用。stash 已绕过非 Shadow 的位置集合，仍需检查 `fromShadow` 指定的下标。 |
| P4：预缓存列类型；P5/P5b：固定预留两个位置或只改尾插 | **不直接迁移**。关系版 P4 两设计抽样均变慢，P5 无完整设计收益证据。LIST 长度是已知信息，不等于 Shadow 最终位置一定连续。 |

**建议的最小改动**：在每个子集合内，从空结果开始计连续前缀长度。先判越界；目标位置恰等于前缀长度时直接递增。首次不连续才把已用位置补入查重集合，之后始终走集合检查。`0,3,1` 保留空位，`0,3,0` 拒绝重复；不能用当前 vector 长度推断哪些位置已写。保留原来的所有权和失败清理，整组成功后才替换该 vector。

**与已有 stash 分开验证**：`checkedField` 按块缓存已验证字段，连续数值 LIST 另有批量复制。检查换块时重置；NULL 内联父对象跳过子项，不能把“已见 LIST”当成“已校验子 STRUCT”。禁止跨块持有借用指针。若使用这些改动，先单独建立对照；旧报告基于 iEDA `a5de09ed1`，不能当作当前实测。

## 3. 如何验收

1. **分别构建两种存储。** 在将来选定的目标工作树中执行以下命令。`NATIVE` 是嵌套 DuckDB 文件，`PARQUET` 通过 `DbManager4Duckdb.h:109` 读取清单和表文件。两种格式分别在本格式内比较，不相互读对方的文件。

```bash
sdk="$HOME/cs/db/duckdb/sources/v1.5.6"
for storage in NATIVE PARQUET; do
  build="build-check-$storage"
  cmake -S . -B "$build" -DCMAKE_BUILD_TYPE=Release -DEDADB_BACKEND=DUCKDB \
    -DEDADB_DUCKDB_LAYOUT=NESTED -DEDADB_DUCKDB_STORAGE="$storage" \
    -DEDADB_DUCKDB_ROOT="$sdk" -DEDADB_ENABLE_PROFILING=OFF &&
  cmake --build "$build" -j 8 &&
  ctest --test-dir "$build" --output-on-failure --no-tests=error || break
done
```

2. **先做反例。** 查 `test/duckdb/DbDuckdb{Chunks,Shadow,ReadFailure,FileRoundtrip,AppenderBatch}.cpp`，以及 Parquet 的 `Persistence/Recovery` 用例。补齐连续、反序、稀疏、重复、越界、NULL 父与空 LIST、跨块、失败后无半成品。每次只改一项。
3. **再做 iEDA。** 用目标仓库 `test/integration/build_ieda_nested.py` 重建依赖 core 的对象；`compare_nested.py` 的 `--lookup-routes` 必须包含所有嵌套版本。`DbTableOpSelect4Duckdb.h:19` 拒绝 OrderedCursor；这里的 Lookup 不是对子 LIST 逐父查表。不要照搬强制 Ordered 的关系版运行脚本。用 `graph_nested.py` 检查对象图，原生 DEF、重开导出和失败回滚各自验收。
4. **最后计时。** 先测含布线的小用例并统计 Shadow 下标总数、连续数、首次跳号组数。SB12 普通 Net 无布线，不能单独证明 Point 路径获益。现有集成脚本仅接 Sky130/SB12，test10 需要补充合并 LEF 与 `15.t10.def` 入口。固定版本、线程、CPU、数据库内容，读前后核对文件摘要；先 1 对，确认有收益再交替跑 5 对。分别报告完整 `edadb_read`、Net、RSS、同文件旧/新比与胜出数。写入另测，不把 Parquet 导出或建库混进读取。

**已有证据的边界**：[关系表五机对照](relational-p0.md)中 P0 对逐格读，SB12/test10 完整读耗时分别降低 14.3%/15.8%。[cherry13 后续对照](results/relational-read/read.tsv)中 P0 → P0–P3 为 44.15 → 41.26 s（SB12，3 对）、331.62 → 207.67 s（test10，1 对）。[P3 单项](results/relational-read/net.tsv)降低 5.93% 只针对抽样 Net Shadow。三者不能相加，也不是 Nested / Parquet 的预期加速比。
