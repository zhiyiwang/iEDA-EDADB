# DEF 的 26 条一对多路径：OrderedCursor 验收

2026-11-27，cherry13。iEDA `2df29f4bd` 加当前工作区已有的全 root reader 改动，EDADB core `03b43ee`；SQLite 3.37.2、DuckDB 1.5.6（1 线程），Release。本轮只增加测试，未改 schema、writer、事务、重建逻辑或默认 Lookup。

## 结果与阅读顺序

1. 看 [coverage.tsv](coverage.tsv)：每行对应实际建库的一张子表，而非一种 C++ 类型。依次给出行数、单个父对象的最大子记录数、完整父 FK、SQL 在父键之后的排序列、恢复 vector 的位置字段、子对象或引用语义，以及两后端的实际 SELECT 次数。数据取自多矩形用例。
2. 看 [graph.cpp](graph.cpp)：原生 DEF 与两种数据库读取共用对象图断言，但原生路径不经过 EDADB。检查 Net 名字及 ID 查找、普通和特殊 Net 的 Pin 是否是原对象、普通 Net 的 Pin 反向归属、Group 的 Instance/Region、TrackGrid 的 Layer、放置 Via 是否独立且共享正确的定义，以及虚拟点和矩形位置。DEF 输出相同不能替代指针身份检查。
3. 看 [reverse.py](reverse.py) 和 [audit.py](audit.py)：前者生成反序输入，后者核对原生输出、对象图证据和实际执行的 SQL。

| 读取方式 | SQLite 子表 SELECT | DuckDB 子表 SELECT | 每个后端观测到的读取 SELECT 总数 |
| --- | ---: | ---: | ---: |
| Lookup | 30,575 | 30,575 | 30,590 |
| OrderedCursor | 26 | 26 | 46 |

Ordered 的 46 次分为 **15 次根查询、26 次子路径扫描、5 次额外根顺序查询**（GCellGrid、Via、Region、Group、SpecialNet）。例如普通 Net 的 Point 表从 8,998 次按 Segment 查询变为 1 次全表查询，仍需读取全部 14,259 行。次数指读取工作负载中观测到的 SELECT 开始执行，不是 prepare 次数、取行次数、页访问或耗时。

**顺序的两个来源不能混为一谈。** 例如 Pin → Port 的 SQL 按完整父 FK 再按 Port 的 `primary_key` 分组，而同父 Port 在 iDB 中按 `_vec_idx` 恢复。PinRef 自身按 `_order_sd` 排列，引用的 Pin 则必须来自已有 iDB 对象；VirtualPoint 表的 vector 顺序与其值所指向的 Point 下标也是两件事。本结果不支持删除排序、缓存或额外根查询；未做性能计时。

## 用例与判定

- 在 Sky130 GCD routed DEF 上复用 Via、Net、辅助对象、Pin、SpecialNet、Grid 的 fixture 生成器；给同一普通 Net 配两个 IO Pin 和多条 Wire。两后端用实际 writer 建库，枚举 41 张表，其中有 FK 的 26 张均非空，逐表检查 FK 列和行数。
- 在测试副本中保持根插入顺序，按原 rowid **倒序重插所有子表**；以带行号的全字段差集核查副本。更改的是物理插入次序，不是位置字段或关系。纯 DEF 用例中 25 条路径有同父多条记录；Pin → Port → LayerShape → Rect 每组只有一条，不能据此验证同组反序。
- 补充用例由原生 iDB 在同一个 clk LayerShape 追加坐标可辨认的第二个 Rect，再用同一 writer 保存。此时 26/26 路径都有至少一对同父记录，且两后端恢复的矩形次序通过专门断言。该用例的原生参照是**同样追加矩形后**输出的 DEF，不把它算成输入 DEF 原有记录。
- 每个用例、每个后端分别用 Lookup 和 Ordered 读取反序副本。与当次原生 iDB 写出的规范 DEF 逐字节比较，并与原生对象图的 Pin 反向关系和虚拟点序列比较。两组均通过。纯 DEF 原生输出 SHA-256：`7f7e6f4867d22f8e3ef7b92d082ae45feb051754aa1a97114cdd53b131e69fdb`；多矩形：`3da4892e37890a008517c19ad712d1edb2fb2c63908cf4603a22b62ec76b08af`。
- [executions.cpp](executions.cpp) 只在独立诊断进程中拦截 SQLite statement 的首次 step 或 DuckDB C++ prepared Execute，记录实际 SELECT。审计逐路径要求：Lookup 按父键查询；Ordered 恰好执行一次，ORDER BY 的前缀与完整父 FK 一致。不是从 schema 或 EXECUTE 计划推算次数。

## 复现

从仓库根执行；需要已用同一 adapter 源码构建的两套 Release iEDA（含 compile_commands.json 和 CMake link.txt）、Sky130 LEF/DEF、DuckDB C++ SDK、项目现有的 net_identity/duck_sql.cpp。默认 SQLite 使用 build-release 和 bin-release/iEDA；可用 SQLITE_BUILD、SQLITE_BIN 覆盖。使用未存在的输出目录：

```bash
export DUCKDB_ROOT=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
export DUCK_BUILD=/tmp/edadb-sky130-duckdb-20261117/build
export DUCK_BIN=/tmp/edadb-sky130-duckdb-20261117/bin/iEDA
suite=src/database/edadb/test/ordered_paths
bash "$suite/run.sh" /tmp/ordered-def-run
PATHS_MULTI_RECT=1 bash "$suite/run.sh" /tmp/ordered-rect-run
diff -u "$suite/../core_relational/results/relational-read/p9-p13/coverage.tsv" /tmp/ordered-rect-run/coverage.tsv
```

输出目录保留逐路径清单、各后端源库及反序库、原生和恢复 DEF、对象图和逐次 SQL 日志。两次实测目录分别为 `/tmp/ordered-paths-audit.03razjeC`、`/tmp/ordered-paths-multi.rrZiklOU`。本结论针对这些有效数据库和当前映射，不覆盖所有合法设计或损坏库的错误处理。

**当前版与历史清单的差异**：P6 只对 SQLite Point 取消组内排序。P9 起，两库的普通 Net 下 Point、InstancePin 引用、Via 引用均只按完整父键分组。[新清单](../core_relational/results/relational-read/p9-p13/coverage.tsv)中这三行的 `sql_order_after_fk` 为 `none`，不是无序交付：Point 按 `_vec_idx` 放回，两类引用在组内按 `_order_sd` 恢复。[审计](audit.py)仍校验全部 26 条路径的 SQL 和对象图。
