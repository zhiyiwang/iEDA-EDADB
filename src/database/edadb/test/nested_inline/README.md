# Net 与 Pin：同一套 DuckDB 嵌套遍历

完整读／写结果先看[总报告第 11 节](../../docs/performance/sky130-filler-results.md#nested-inline)，原始样本和配置见[本批报告](results/formal/nested-inline-v2-formal-3way/report.md)。

本实验比较新建 DuckDB 文件的布局，不改 iDB 类、原生 DEF writer、事务或默认读取方式。普通 Net 直接拥有 Wire；Pin 自身没有 vector，集合在内联的 Term 下。它们共用 EDADB 的 `DbObjectTraverser`，而不是各写一个 DuckDB writer。

**读代码的顺序：**

1. [iDB 映射](../../idb/edadb_idb_schema.h)：对照 Pin、Term、Port 和 Net。Pin 所引用的 Net 仍只存名字；不会把共享 Net 复制进 Pin。
2. [DbNestedFields](../../core/include/edadb/backend/duckdb/DbNestedFields.h)：根及内联标量保留原 SQL 列，按成员路径收集 LIST。Net 既有的三个集合字段名不变；Pin 的 LIST 可用 `"__edadb_children_v1"."_io_term_sd._port_list_sd"` 访问。
3. [写入](../../core/include/edadb/backend/duckdb/DbTableOpInsert4Duckdb.h) → [读取](../../core/include/edadb/backend/duckdb/DbTableOpSelect4Duckdb.h)：逐根遍历；标量访问根列，集合访问 payload 的对应字段；复用现有 Shadow 的转换顺序。Selector 只在**新建表**时生效，读已有库时按实际列识别布局。
4. [SQL 验证](check_sql.py) → [产品验收](check.py) → [性能样本生成](pairs.py)：物理表减少不代表数据等价，查询减少也不等于完整命令一定更快。

**为什么写命令现在自己关文件。** 第一版通过了 core 测试，但真实写进程在输出 `PB_OK` 后仍可能死于 DuckDB checkpoint；原生 DEF 对照和 SQL 验收不能忽略进程退出码。最终候选在[整库写入口](../../../manager/builder/def_builder/def_write_edadb.cpp)作用域内关闭自己打开的 DuckDB 文件连接，成功和失败均如此。借用的已开连接、`:memory:` 和 SQLite 不走这一关闭逻辑。不降低持久性，不改每个 root 的 writer。旧版与新版之间比较须**包括关闭**，不能只比较 Tcl 命令计时。

**如何复现。** 在 cherry13 的 iEDA 仓库根目录运行，输出目录不能已存在。`build.py` 使用经过哈希核验的上一轮 Release 链接输入，`check.py` 还需要已有的验收 fixture 和原生 DEF 对照。两者缺失时应重建对应输入，不跳过指纹检查。

```bash
suite=src/database/edadb/test/nested_inline
build=/tmp/repro-nested-inline-build
gate=/tmp/repro-nested-inline-check
python3 -B "$suite/build.py" --build --out "$build"
hash=$(sha256sum "$build/iEDA" | cut -d' ' -f1)
python3 -B "$suite/check.py" --candidate "$build/iEDA" --candidate-sha256 "$hash" --out "$gate" --jobs 8
python3 -B "$suite/pairs.py" dimensions
# 等其他构建和回归退出后再运行正式计时
python3 -B "$suite/pairs.py" run "$build/iEDA" /tmp/repro-nested-inline-timing \
  --gate "$gate/manifest.json" --verified-sha256 "$hash" --host-clear
```

**如何解读。** 同一新程序只改变写进程的 `EDADB_DUCKDB_NESTED_ROOT`：`iNetSD` 对 `iNetSD,iPinSD`，差异衡量 Pin 布局。第三组使用旧程序、旧 Net 布局；相对新版同布局的差异同时包含共用遍历和关闭时机，不单归因于其一。正式样本使用新文件和独立进程，读、写分开，以完整操作（含关闭）比较。两份真实输入都是 Sky130 GCD，同为 56 个顶层 Pin，不能当成不同规模 Pin 的扩展性测试；未重新计时的 SQLite 和原生文本不作本轮的配对分母。
