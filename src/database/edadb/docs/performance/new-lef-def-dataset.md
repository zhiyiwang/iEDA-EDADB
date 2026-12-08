# 用真实 LEF/DEF 测 iEDA、SQLite 和 DuckDB

示例为 [ISPD 2015](https://ispd.cc/contests/15/web/benchmark.html) 的 `mgc_superblue12`。从竞赛包 `ispd_2015_contest_benchmark.tgz` 取同名目录即可；这是原生 LEF/DEF，不做 Bookshelf 转换，也不读取 design.v。三路实验使用同一份输入（共 **159.00 MB**，十进制）。

| 加载顺序 | 文件 | iEDA Tcl 命令 | 用途 |
|---|---|---|---|
| 1 | tech.lef（75.12 kB） | `tech_lef_init -path .../tech.lef` | 注册工艺层与规则 |
| 2 | cells.lef（3.79 MB） | `lef_init -path .../cells.lef` | 注册单元 master 和引脚几何 |
| 3 | floorplan.def（155.14 MB） | `def_init -path .../floorplan.def` | 建立 iDB。原生路径计这一步；写数据库时这一步只准备输入 |

从仓库根目录在 cherry13 运行（下列二进制为历史实验产物；临时目录失效时改为对应布局的 Release 可执行文件）：

```bash
export SOURCE="$HOME/cs/arch/eda/data/mgc_superblue12"
(cd "$SOURCE" && sha256sum -c SHA256SUMS) || exit 1
export SQLITE_BIN=/tmp/sb12-perf-20261210/sqlite/iEDA
export DUCKDB_BIN=/tmp/sb12-perf-20261210/duckdb/iEDA
unset NESTED_BIN  # 只比较原生 DEF、SQLite PK/FK、DuckDB PK/FK + Appender v2
out=$(mktemp -d)/results
echo "本次产物：$out"
bash src/database/edadb/test/core_relational/physical_roundtrip.sh "$out" || exit 1
grep '^ELAPSED_US' "$out"/*.log
cat "$out"/{input,native}.counts
sha256sum "$out"/{native,reopened,sqlite,duckdb}.def
```

- **换设计**：为该设计准备同一技术库的 tech.lef、cells.lef 和 floorplan.def；文件名不同时可在独立目录建同名符号链接，再把 SOURCE 指向该目录。有多个 cell LEF 时须先在 [Tcl 驱动](../../test/core_relational/physical_roundtrip.tcl) 加载全部库，不能漏读 master。
- **计时**：先加载工艺 LEF、再加载单元 LEF，两者均不计入读写。文本分别计 def_init、def_save；数据库写先导入 DEF，只计 edadb_write（含建表、提交）；数据库读在新进程只计 edadb_read，随后导出 DEF 不计时。日志单位微秒，.time 的峰值 RSS 是整个进程的 KiB。
- **验收**：此次设计预期实例 1,287,037、普通网 1,293,413、顶层引脚 5,908、特殊网 2。脚本比较原输入和原生导出的实际记录数，再逐字节比较各后端重开后的导出与原生导出，不要求与输入文件的排版一致。一次成功是可用性验证，不是多轮性能结论。

[实测秒数、源码版本及限制](../../test/core_relational/superblue12.md)。

**复现五轮 Superblue12 对照**（沿用上面的 SOURCE 和两个 BIN，不设置 NESTED_BIN）。原生路径每轮先运行以提供校验用 DEF；两种数据库交换先后顺序。每轮都创建新数据库，不清操作系统页缓存，不删除日志；上面单次运行的数字不计入五轮。

```bash
base=$(mktemp -d /tmp/sb12-paired-20261210.XXXXXXXX)
for round in 1 2 3 4 5; do
  order=sqlite-first
  if (( round % 2 == 0 )); then order=duckdb-first; fi
  RELATIONAL_ORDER=$order bash src/database/edadb/test/core_relational/physical_roundtrip.sh "$base/$round" || exit 1
done
python3 src/database/edadb/test/core_relational/summarize_superblue12.py "$base" > "$base/samples.tsv"
```

**怎样看日志，不把两种时间混起来：** 原生读写取 `native.log` 的 `ELAPSED_US def_read/def_write`，不要取 `reopen.log`（它读的是 iEDA 已经导出过的 DEF）。数据库分别取 `sqlite-{read,write}.log`、`duckdb-{read,write}.log` 的 `db_read/db_write`；微秒除以 1,000,000 得秒。数据库读命令为 `edadb_read -edadb_db_path $DB -path $INPUT`。不要用整个进程的 wall time 代替这些命令，也不要用内部 data 阶段代替完整保存。脚本成功退出意味着两个数据库已各自在新进程中重开，导出的 DEF 也已通过 `cmp`。要复测波动，每轮用新输出目录、串行运行，并保留各轮原始值。
