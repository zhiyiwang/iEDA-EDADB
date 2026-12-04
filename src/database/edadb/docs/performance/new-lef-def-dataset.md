# 用真实 LEF/DEF 测 iEDA、SQLite 和 DuckDB

示例为 [ISPD 2015](https://ispd.cc/contests/15/web/benchmark.html) 的 `mgc_superblue12`。竞赛包 `ispd_2015_contest_benchmark.tgz` 已含原生 LEF/DEF，无需转换或读取 Verilog。三份输入：tech.lef 75,122 字节、cells.lef 3,788,192 字节、floorplan.def 155,136,761 字节。

从仓库根目录在 cherry13 运行（下列二进制为历史实验产物；临时目录失效时改为对应布局的 Release 可执行文件）：

```bash
export SOURCE="$HOME/cs/arch/eda/data/mgc_superblue12"
(cd "$SOURCE" && sha256sum -c SHA256SUMS) || exit 1
export SQLITE_BIN=/tmp/sb12-perf-20261203/sqlite/iEDA
export DUCKDB_BIN=/tmp/sb12-perf-20261203/duckdb/iEDA
export NESTED_BIN=/tmp/sb12-nested-verify/iEDA  # 不测嵌套时 unset NESTED_BIN
out=$(mktemp -d)/results
bash src/database/edadb/test/core_relational/physical_roundtrip.sh "$out" || exit 1
grep '^ELAPSED_US' "$out"/*.log
cat "$out"/{input,native}.counts
```

- **换设计**：为该设计准备同一技术库的 tech.lef、cells.lef 和 floorplan.def；文件名不同时可在独立目录建同名符号链接，再把 SOURCE 指向该目录。有多个 cell LEF 时须先在 [Tcl 驱动](../../test/core_relational/physical_roundtrip.tcl) 加载全部库，不能漏读 master。
- **计时**：先加载工艺 LEF、再加载单元 LEF，两者均不计入读写。文本分别计 def_init、def_save；数据库写先导入 DEF，只计 edadb_write（含建表、提交）；数据库读在新进程只计 edadb_read，随后导出 DEF 不计时。日志单位微秒，.time 的峰值 RSS 是整个进程的 KiB。
- **验收**：此次设计预期实例 1,287,037、普通网 1,293,413、顶层引脚 5,908、特殊网 2。脚本比较原输入和原生导出的实际记录数，再逐字节比较各后端重开后的导出与原生导出，不要求与输入文件的排版一致。一次成功是可用性验证，不是多轮性能结论。

[实测秒数、源码版本及限制](../../test/core_relational/superblue12.md)。
