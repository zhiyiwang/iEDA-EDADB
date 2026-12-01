# 从 DEF 到数据库，再回到 iDB：adapter 代码阅读指南

读完本文，应能从 Tcl 命令找到写一条普通 Net 的 C++ 函数，解释为什么同一条 Net 在 SQLite 和 DuckDB 中形状不同，并找到验证读回结果的测试。范围是当前 **DEF 设计快照的 15 个根对象族**，不是 LEF 持久化，也不是 iEDA 所有模块的序列化。

## 1. 先认清三层，不要从 SQL 模板开始

| 谁 | 输入 → 输出 | 第一次打开的代码 |
| --- | --- | --- |
| 原生 iEDA | LEF 提供工艺、层和 master；DEF parser 把设计读成 iDB；DEF writer 把 iDB 输出为文本 | [原生 reader](../../manager/builder/def_builder/def_read.cpp)、[原生 writer](../../manager/builder/def_builder/def_write.cpp) |
| iEDA adapter（父仓库） | iDB ↔ 可存储字段；负责名字引用、对象归属、创建顺序以及派生状态 | [字段映射](../idb/edadb_idb_schema.h)、[Net Shadow](../idb/shadow/shadow_idb_net.h) |
| EDADB core（独立 Git 子模块） | 存储类型 ↔ 数据库；负责生成 schema、读写字段和集合、执行 SQL 或填充 DuckDB 数据块 | [公共 API](../core/include/edadb.h)、[core 阅读指南](../core/md/ONBOARDING.md) |

**Shadow 是字段表示，不是另一个数据库。** iDB 的 Pin 指针只在当前进程有意义，不能把地址写到磁盘。Net 的路由子树要保存内容；对已有 Instance Pin 的引用则保存名字，恢复时要指回那一个 Pin，不能再创建一份。这就是 adapter 和通用数据库代码之间的边界。

**确认正在读哪一版。** 从 iEDA 仓库根运行 `git ls-tree HEAD src/database/edadb/core` 查看这次 iEDA 提交固定的 core SHA，再用 `git -C src/database/edadb/core status -sb` 与 `git -C src/database/edadb/core rev-parse HEAD` 查看实际检出的分支、改动和 SHA。父仓库只记录这个提交指针；名称相同的分支不代表两仓代码自动配对。

## 2. 在编辑器里跟一次完整调用

从[两个 Tcl 命令的 exec](../../../interface/tcl/tcl_idb/tcl_db_file.cpp)跳到 [DataManager](../../../platform/data_manager/idm_edadb.cpp)，再到 [IdbBuilder](../../manager/builder/builder.cpp)。这三层分发命令、管理设计服务，不决定数据库里有几张子表。

| 从哪里来 | 依次进入的函数 | 到哪里结束 |
| --- | --- | --- |
| 已加载的 iDB → 新库 | `CmdEdadbWrite::exec → DataManager::saveDefToEdadb → IdbBuilder::saveDefToEdadb → DefWriteEdadb::writeDb2Edadb → writeChip2Edadb → writeIdbNet` | 所有 family 成功后外层提交；任一写失败走回滚。[写入实现](../../manager/builder/def_builder/def_write_edadb.cpp) |
| 已有库 → 新 iDB | `CmdEdadbRead::exec → DataManager::readDefFromEdadb → IdbBuilder::buildDefFromEdadb → DefReadEdadb::createDbFromEdadb → createDbByEdadb → readIdbNet` | 创建最终 Net，恢复路由、关联已有对象，再回到 builder。读库不需要扫描参考 DEF，但仍需相应 LEF 上下文。[读取实现](../../manager/builder/def_builder/def_read_edadb.cpp) |

在[初始化文件](../idb/edadb_idb_init.cpp)对照 `initWriteDb` 与 `initReadDb`：前者打开连接、设置主键策略并建表；后者打开已有库、登记同一套类型映射，不应重新建表。普通分段写先提交 schema，再用一个事务写整个 design。DuckDB 独占新文件默认可沿用建表事务，最后一次性提交 schema 和数据；`IEDA_EDADB_SNAPSHOT_TXN=split` 可用于对照。不要把“插完最后一行”“Appender 已 flush”“事务已提交”“连接已关闭”当成同一事件。

## 3. 只跟一条 Net，就能看懂两种布局

1. **找到数据。** 在 writer 中搜 `DefWriteEdadb::writeIdbNet`。它从设计的 Net 容器取对象，把对象和原位置交给 `net_sd.toShadow(..., &net_idx)`。普通 Net 用 `insertGenerated` 逐根生成 Shadow，而不是先复制全设计的 Net；参数 `false` 表示事务由外层拥有，`512` 是批大小提示，不是每 512 个 Net 提交。
2. **分清三个键。** 打开 [Net、Wire、Segment 映射](../idb/edadb_idb_schema.h)，从 `"iNetSD"` 向上读。普通 Net 的 `_net_name_sd` 表示身份，`_order_sd` 表示它在 Net 列表中的位置；Wire/Segment 的 `primary_key` 区分父子关系，`_vec_idx` 表示它在同父 vector 的位置。键排序不等于设计顺序。
3. **预测磁盘内容。** [Shadow](../idb/shadow/shadow_idb_net.h) 把 Net 拆成根字段、IO Pin 名字、Instance Pin 引用和 Wire 列表；Wire 再到 Segment 和 Point。SQLite 关系布局把集合展开成成员路径表，按祖先键找回；DuckDB 嵌套布局把集合编码进根行的 LIST/STRUCT。adapter 提交的是同一个 Store，不拼两套 SQL。[如何生成](../core/md/ONBOARDING.md)。
4. **反向跟踪。** 在 reader 搜 `DefReadEdadb::readIdbNet`。core 的 `readNext` 先交回填好的 Store。adapter 的回调拿它调用 `net_list->add_net` 和 `fromShadow`；此时才有最终 iDB 对象、Pin 关联及路由子树。`restoreRoot` 就是“拿到这一根后，在当前设计里怎样还原它”的函数，不是一次 DB 查询。
5. **验证顺序，而非猜顺序。** 例如先写名为 Z 的 Net，再写 A。按名字扫描时先得到 A；按 `_order_sd` 交给 `add_net` 才能保持原创建顺序。已经给 Point 存了 vector 下标，并不能纠正根 Net 加入列表的顺序。

**拿真实产物核对第 3 步：** 在 Sky130 `default_ipl` 库中，SQLite 的普通 Net 是 1 张根表加 7 张成员路径表。例如 Point 的实际表名为 `iNetSD__wire_list_sd_iRegWireSD__segment_list_sd_iRegWireSegSD__point_list_sd_iCoordSD`；它存 `_vec_idx, _x_sd, _y_sd` 以及 Net、Wire、Segment 三列祖先键，三列一起引用 Segment 表。DuckDB 全嵌套库的 `DESCRIBE "iNetSD"` 则能看到根列 `__edadb_children_v1`，其前三个成员是 IO Pin 名列表、Instance Pin 引用结构列表和 Wire 结构列表；Segment 位于 Wire 内，Point 位于 Segment 内。两边保存的是同一条路由，不是 DuckDB 少保存了 Point。

### Lookup、Ordered 和交付顺序分别做什么？

`IEDA_EDADB_READ_MODE` 不设是 `lookup`；显式设为 `ordered` 选择整库扫描。关系表中，Lookup 针对当前父键找孩子；Ordered 在有序子表游标上消费当前父键的连续记录。嵌套表则解码根行的 payload，并不对 payload 中每个 LIST 再查子表。这里的“Ordered”说的是**怎样取得数据**，不是保证所有 iDB 容器已经按业务顺序排列。

- Row、Instance、Pin、Slot、普通 Net 走 `readShadowFamily`：Lookup 请求 `ORDER BY "_order_sd"`；Ordered 路径暂存后按该字段稳定排序，再调用各自的还原函数。
- GCellGrid、Via、Region、Group、SpecialNet 走 `readInInsertionOrder`：Ordered 先收集根，再为非空 family 额外读取一次按 `rowid` 排列的根键，依次交付。不会重新解码子树；这是当前快照的插入顺序策略，不是把 rowid 当作 vector 下标。
- 其余 family 看各自的 `readIdb*`，不要给它们套用前两种缓存。**跨 family** 也有依赖：读 Region 在 Instance 前，Pin、Via 在最终 Net 前。不要照写入函数的排列机械调整读取顺序。

## 4. 从一条路径扩展到全部 15 个根

每点开一份类说明，只回答三问：哪些字段入库？子成员是拥有的数据还是引用？读回时谁负责顺序和关联？下表按 chip **写入**顺序；两个实现文件中搜 `writeIdb` / `readIdb` 加相同后缀即可定位，避免旧行号漂移。

| DEF 内容 | 逐类阅读（也是函数后缀） | 重点 |
| --- | --- | --- |
| 设计头、边界 | [Design](idb-adapter/01_idb_design.md)、[Die](idb-adapter/02_idb_die.md) | 从单个根理解标量与几何坐标 |
| 行与网格 | [Row](idb-adapter/03_idb_row.md)、[TrackGrid](idb-adapter/04_idb_track_grid.md)、[GCellGrid](idb-adapter/05_idb_gcell_grid.md) | 几何、所属层与根顺序是不同问题 |
| 过孔 | [Via](idb-adapter/06_idb_via.md) | 区分 Via 定义与后来 Net 中的 Via 引用 |
| 器件与 IO | [Instance](idb-adapter/07_idb_instance.md)、[Pin](idb-adapter/08_idb_pin.md) | 由 master 名恢复器件；不要复制已存在的 Pin |
| 物理约束 | [Blockage](idb-adapter/09_idb_blockage.md)、[Region](idb-adapter/10_idb_region.md)、[Slot](idb-adapter/11_idb_slot.md) | 比较 parser 记录的字段与 DEF writer 会输出的字段 |
| 分组、填充 | [Group](idb-adapter/12_idb_group.md)、[Fill](idb-adapter/13_idb_fill.md) | 成员关系与几何集合如何从存储表示还原 |
| 连线 | [SpecialNet](idb-adapter/14_idb_special_net.md)、[Net](idb-adapter/15_idb_net.md) | 有序路由树与跨对象引用并存 |

**Instance 是一个反例：并非每个根都要嵌套。** 在 `writeIdbInstance` 中，DuckDB 每窗口最多 512 个 Shadow，SQLite 为 128；两者都调用 `insertVector(shadows, false)`。它优化的是批次数，没有把标量 Instance 变成 LIST，也没有改变事务数。

## 5. 怎样亲手验证读懂了

- **先看可执行例子。** 打开 [写库 Tcl](../../../../scripts/edadb/demo/tcl/def2edadb.tcl) 和[重开 Tcl](../../../../scripts/edadb/demo/tcl/edadb2def.tcl)，找出哪一步读 LEF、哪一步取数据库、哪一步输出 DEF。从父仓库根可运行 `bash scripts/edadb/demo/demo.sh --list` 查看输入阶段；[单设计 demo 的运行说明](../../../../scripts/edadb/demo/README.md)和[两个后端的 iEDA 构建配方](../test/all_nested/results/core-verification.md)分别给出可执行文件、依赖和命令。
- **先跑 core，不需要加载 LEF。** 按 [core 阅读指南](../core/md/ONBOARDING.md) 验证关系子游标和 DuckDB 嵌套往返；这不能代替 iEDA 集成测试。
- **再跑 adapter。** [测试说明](../test/README.md)给出 iEDA 可执行文件、Sky130 LEF/DEF 和运行目录要求；SQLite 从父仓库根运行 `bash src/database/edadb/test/run_idb_roundtrip_regression.sh`。比较 **同一输入经原生 iDB 输出的 DEF** 与 **EDADB 重开后经 iDB 输出的 DEF**，不是直接比较输入文本。
- **检查不可见语义。** [26 条路径覆盖表](../test/ordered_paths/coverage.tsv)和[对象图断言](../test/ordered_paths/graph.cpp)检查子集合、顺序和反向引用；[全嵌套快照校验](../test/all_nested/verify_snapshot.py)在新进程打开库、导出 DEF 并检查对象图。文本相同不证明两个指针指向同一个 Pin。
- **最后读性能。** [整库结果](performance/sky130-filler-results.md)区分初始化、建表、对象读写、提交和完整命令；先选同输入、同机器、同一阶段，再比较。后续改大批次的正确性要用跨批次、末尾不足一批以及失败后重开的样本验证，不能只看写得快不快。

加字段或新类型前，按[逐类评审规则](idb-adapter/README.md)对照原生 parser、writer 和 iDB setter，再查[根顺序策略](def-ieda-mapping-and-order.md)。原生 DEF 没写出的 parser 状态也可能影响后续工具，不要凭导出文本自行删字段。

**如果下一个任务是接一个新类**：先判断它是被父对象拥有的子成员、指向已有对象的引用，还是独立的 root。前两者从父类型的映射或引用还原入手，不要一律加根表；独立 root 才需要核对 `initAllTables` 的注册、`writeChip2Edadb` 的写入口和 `createDbByEdadb` 的读依赖顺序。普通字段能直接映射就不要加 Shadow。最后用包含两个父对象、一个空集合和一个非空集合的 fixture 验证归属；有跨对象引用时，再检查对象身份。

## 6. 从哪一层排错？

| 现象 | 先查什么，而不是先改数据库 |
| --- | --- |
| 库中 Net 名和数量正确，读回的 Pin 却指向错误对象 | 检查 Net 的引用字段、Instance/Pin 是否已恢复、`fromShadow` 的绑定和反向关系；用对象图断言复现 |
| 读回字段一致，DEF 段内记录顺序却改变 | 分别检查 root 加入 iDB 的顺序和子 vector 的位置。先定位是哪个容器，再查 `_order_sd`、`_vec_idx` 或对应的插入顺序分支 |
| 切换后端后只丢某个集合 | 在相同 Store 上分别验证关系子表和嵌套 LIST 是否含同一组元素，随后检查映射中的 vector 成员顺序和读取时的 slot。不要靠额外排序掩盖漏字段 |
| 报告中“写操作”变快，但“完整保存”未等幅变快 | 查[阶段定义与原始结果](performance/sky130-filler-results.md)；转换、编码和 Flush 在数据阶段，建表、commit、close 另有成本。不要把 commit 时间算作 adapter 复制 |
