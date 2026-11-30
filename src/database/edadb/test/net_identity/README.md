# 普通 Net：持久化身份和 DEF 顺序是否必须换键？

**决定：为了重排、重开和按原顺序恢复，不改生产代码。** 名字不变时，现有根 PK `_net_name_sd` 已能标识同一 Net，`_order_sd` 单独表示位置。只有业务要求“改名后仍有同一个外部可引用的整数身份”才需要另设存储 ID。它不能替代顺序列，也不能解锁 DuckDB 的对象图更新。

## 三个独立验证

| 验证 | 操作 | 2026-11-27 结果 |
|---|---|---|
| 原生 iDB 的 ID 可否复用？ | [直接链接 libidb](idb_id.cpp)，先建 Z、A，再像 reader 一样按 A、Z 重建 | 同一个名字 Z 的 ID 从 0 变为 1；旧 ID 查到 A。iDRC [读取 Net ID](../../../../operation/iDRC/interface/DRCInterface.cpp#L917) 后[以它作数组下标](../../../../operation/iDRC/interface/DRCInterface.cpp#L1021)。不能直接把持久化 ID 塞回 `get_id()`。 |
| 现有 iEDA + EDADB 能否保持身份、顺序和内容？ | 各后端从 Sky130 GCD filler 新写库，直接查真实 PK/FK。用 SQL 交换最前两个有 Wire 的普通 Net 的顺序，按名字把其中一条的 weight 改为 17，追加一个无 Wire 的 Net；提交并关闭。Lookup、OrderedCursor 在新进程分别读取；参照是原生 iEDA 对独立修改的 DEF 执行 DEF → DEF | SQLite 3.37.2、DuckDB 1.5.6 都是名字 PK，Wire 的 `iNetSD__net_name_sd` 引用它。677 → 678 个普通 Net，全部 677 条 Wire 的父键和自身键未变。四次导出与原生 DEF **逐字节相同**；SHA-256 为 `8aa7bbd734c91ece6ba5706197016d338b3c09742c1b934bf1999b8d5eb7c3f5`。 |
| 独立整数 ID 能解决什么？ | 另建两表 SQL 对照，根为自动生成的整数 PK、唯一名字、独立位置；一条 Wire 引用 Z。每次 SQL 均重新打开数据库。换序、改名、再新增；分别按 ID、位置读回并验证 FK | 两库都保留 ID 和父子关系，按 ID 读不等于按位置读。无子引用的 A 都能改名；有子引用的 Z 在 SQLite 改名成功，在 DuckDB 1.5.6 更新唯一名字被 FK 拒绝，失败后旧名字、ID、Wire 都没变。这是 SQL 对照，**不是已接入 adapter 的整数方案**。 |

**不要把两种更新混报。** 上表的顺序与字段更新是原生 SQL。另从本次 core 构建并运行现有 API 测试：SQLite 的 `DbPublicApi` 验证 [updateObject 替换完整对象图](../../core/test/DbPublicApi.cpp#L322)；DuckDB 的 [DbDuckdbRelationalOracle](../../core/test/duckdb/DbDuckdbRelationalOracle.cpp#L82) 验证同一 API 明确拒绝、原数据不变。后者不是成功更新。DuckDB 文档说明了[索引列更新的删除/插入改写及 FK 检查限制](https://duckdb.org/docs/current/sql/indexes#over-eager-constraint-checking-in-foreign-keys)。本次不测性能，不测试所有 iDB 类型。

## 哪些代码需要改？

| 项目 | 当前决定 | 若未来必须支持独立整数身份 |
|---|---|---|
| iEDA | 保留 [Net schema](../../idb/edadb_idb_schema.h#L141)、[Shadow 的名字和位置](../../idb/shadow/shadow_idb_net.h#L370) 及 [Net reader](../../../manager/builder/def_builder/def_read_edadb.cpp#L873)。不动 `IdbNetList::add_net()`、iDRC、其他 root。 | 在 adapter 保存/读回**独立存储 ID**，不要覆盖 iDB 运行期 ID。Net 表保留名字唯一性和位置，后代引用稳定键；定义旧库迁移。若支持改名，还须维护 iDB 名字映射和按名字保存的业务引用，不能只调 `set_net_name()`。 |
| EDADB | 保留 `TABLE4CLASS`、两后端 INSERT、OrderedCursor 和 `updateObject()` 原有语义。 | 根映射首列决定 PK；[SQLite INSERT](../../core/include/edadb/backend/sqlite/SqlStatement4Sqlite.h#L157) 和 [DuckDB INSERT](../../core/include/edadb/backend/duckdb/SqlStatement4Duckdb.h#L132) 显式绑定首列。应用给出稳定 ID 时不用为它改 INSERT；若由数据库发号，则需区分首次插入与重写，拿到父 ID 后才绑子 FK。不能只加一个默认 0 的成员。DuckDB 的[对象更新限制](../../core/include/edadb/backend/duckdb/DbTableOpUpdate4Duckdb.h#L15) 仍需独立解决。 |

## 复现

iEDA 基线 `2df29f4bd` 加当前 all-root adapter，core `03b43ee`；复用[原有 Release 二进制的哈希记录](../../../../../scripts/edadb/performance/duckdb-filler/results/20261126/)。从 iEDA 根目录运行，两个输出目录必须不存在；只写入新目录，不操作旧库。DuckDB 小工具只负责把一列原生 SQL 结果交给测试，不经过 ORM。

```bash
t=src/database/edadb/test/net_identity
sdk=/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6
out=$(mktemp -d)
g++ -std=c++17 "$t/duck_sql.cpp" -I"$sdk" -L"$sdk" -Wl,-rpath,"$sdk" -lduckdb -o "$out/duck-sql"
python3 "$t/check.py" sqlite bin-release/iEDA "$out/sqlite"
python3 "$t/check.py" duckdb /tmp/edadb-sky130-duckdb-20261117/bin/iEDA "$out/duckdb" --duck-sql "$out/duck-sql"

flags=build-release/src/database/data/design/CMakeFiles/idb.dir/flags.make
g++-10 -std=c++20 $(sed -n 's/^CXX_INCLUDES = //p' "$flags") "$t/idb_id.cpp" \
  build-release/lib/{libidb,libgeometry_db,libstr}.a -Wl,--gc-sections -o "$out/idb-id"
"$out/idb-id"
```
