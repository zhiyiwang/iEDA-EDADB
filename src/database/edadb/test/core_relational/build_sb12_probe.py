"""Relink a diagnostic iEDA using a matching, completed CMake Makefiles Release build."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
DATABASE = HERE.parents[2]
INCLUDE = DATABASE / "edadb/core/include"
BUILDER = DATABASE / "manager/builder"
LIBS = {
    "libedadb.a": ["edadb.cpp"],
    "libdb_edadb.a": ["edadb_idb_init.cpp", "edadb_idb_helper.cpp"],
    "libdef_builder.a": ["def_read_edadb.cpp", "def_write_edadb.cpp", "def_write.cpp"],
    "libIdbBuilder.a": ["builder.cpp"],
}


def change(path, needle, replacement, count=1):
    source = path.read_text()
    if source.count(needle) != count:
        raise ValueError(f"unexpected source version in {path}: {needle}")
    path.write_text(source.replace(needle, replacement))


def mark(path, signature, stage, count=1):
    change(path, signature, signature + " sb12::Scope probe(sb12::" + stage + ");", count)


def instrument_net(out):
    reader = out / "def_read_edadb.cpp"
    change(reader, "const auto started = sb12::Clock::now();", """sb12::Scope loading(sb12::Core);
    std::unique_ptr<sb12::Sampler> sampling;
    if (family == "iNetSD") {
        std::fill_n(sb12::calls, sb12::Count, 0);
        sampling = std::make_unique<sb12::Sampler>();
    }
    const auto started = sb12::Clock::now();""")
    change(reader, 'sb12::Timer order("order", family.c_str());',
           'sampling.reset(); sb12::Timer order("order", family.c_str());')
    duck = out / "include/edadb/backend/duckdb"
    statement = duck / "DbStatement4Duckdb.h"
    for expression, stage in [("stmt->Execute(params, false)", "Statement"), ("result->Fetch()", "Step")]:
        timer = 'sb12::Timer timer("execute", stmt->query.c_str());' if stage == "Statement" else ""
        change(statement, expression + ";",
               f"[&]() {{ sb12::Scope scope(sb12::{stage}); {timer} return {expression}; }}();")
    mark(statement, "bool compareKey(int index, const duckdb::Value& parent, int& comparison) {", "Compare")
    mark(statement, "bool fetchNullableColumn(int index, T *value, bool &present) {", "Column")
    mark(duck / "DbTableOpSelect4Duckdb.h", "bool captureCurrentKey() {", "Key")
    mark(duck / "DbTableOpHelper4Duckdb.h",
         "ChildOpT* getOrCreateTypedChildOp(\n        OpT* op,\n        std::size_t child_idx,\n        const char* context) {", "Child")


def instrument(out, split_read=False):
    headers = out / "include"
    shutil.copytree(INCLUDE, headers)
    for name, signature in [
        ("def_read_edadb.cpp", "bool DefReadEdadb::createDbByEdadb(const char* edadb_path) {"),
        ("def_write_edadb.cpp", "bool DefWriteEdadb::writeChip2Edadb() {"),
    ]:
        shutil.copyfile(BUILDER / "def_builder" / name, out / name)
        if not split_read:
            change(out / name, signature, signature + " sb12::Sampler samples; sb12::Scope adapter(sb12::Adapter);")
    shutil.copyfile(BUILDER / "builder.cpp", out / "builder.cpp")
    for name in ("buildNet", "buildBus", "log"):
        change(out / "builder.cpp", f"\n    {name}();", f'\n    {{ sb12::Timer elapsed("{name}"); {name}(); }}')
    if split_read:
        reader = out / "def_read_edadb.cpp"
        start = "auto reader = edadb::makeReadAllOp<Store>(edadb::ReadMode::OrderedCursor);"
        change(reader, start, """const auto& family = edadb::TypeMetaData<Store>::table_name();
    const auto started = sb12::Clock::now();
    """ + start)
        sort = "std::stable_sort(rows.begin(), rows.end(),"
        change(reader, sort, """std::fprintf(stderr, "\\nSB_ROWS\\t%s\\t%zu\\n", family.c_str(), rows.size());
    {
        sb12::Timer load("shadow", family.c_str());
        load.start = started;
    }
    {
        sb12::Timer order("order", family.c_str());
        """ + sort)
        restore = "for (auto& entry : rows) {"
        change(reader, restore, """}
    sb12::Timer assemble("restore", family.c_str());
    """ + restore)
        for backend, header, sql in [("sqlite", "DbStatement4Sqlite.h", "sql"),
                                     ("duckdb", "DbStatement4Duckdb.h", "stmt->query")]:
            statement = headers / "edadb/backend" / backend / header
            site = ("return sqlite3_prepare_v2(db, sql.c_str(), -1, &(stmt), 0);" if backend == "sqlite"
                    else "result = stmt->Execute(params, false);")
            change(statement, site, f'if ({sql}.rfind("SELECT ", 0) == 0) '
                   f'std::fprintf(stderr, "\\nSB_SQL\\t%s\\n", {sql}.c_str());\n            ' + site)
        return
    mark(out / "def_write_edadb.cpp", "[&](size_t index, auto& shadow) {", "Adapter", 2)
    api = headers / "edadb.h"
    methods = re.findall(r"^inline (?:bool insert(?:Object|Generated|Vector)|int readNext|ReadAllOp<T> makeReadAllOp)\(.*? \{", api.read_text(), re.M)
    if len(methods) != 8:
        raise ValueError(methods)
    for method in methods:
        mark(api, method, "Core")

    backend = headers / "edadb/backend"
    sqlite = backend / "sqlite/DbStatement4Sqlite.h"
    for metric, stage in [("Bind", "Bind"), ("FetchColumn", "Column"), ("FetchStep", "Step"),
                          ("WriteStep", "Step"), ("Reset", "Reset"), ("Prepare", "Open"), ("Finalize", "Reset")]:
        entry = f"profiling::measure(profiling::Metric::Sqlite{metric}, [&]() {{"
        count = sqlite.read_text().count(entry)
        if not count:
            raise ValueError(entry)
        mark(sqlite, entry, stage, count)

    duck = backend / "duckdb"
    manager = duck / "DbManager4Duckdb.h"
    change(manager, "auto result = connection->Query(sql);",
           'auto result = [&]() { sb12::Timer elapsed("Query", sql.c_str()); return connection->Query(sql); }();')
    statement = duck / "DbStatement4Duckdb.h"
    for expr, label, arg in [
        ("connection->Prepare(sql)", "Prepare", "sql.c_str()"),
        ("stmt->Execute(params, false)", "Execute", "stmt->query.c_str()"),
        ("result->Fetch()", "Fetch", "nullptr"),
    ]:
        change(statement, expr + ";", '[&]() { sb12::Scope query(sb12::Statement); '
               f'sb12::Timer elapsed("{label}", {arg} ? {arg} : "-"); return {expr}; }}();')
    for signature in ["bool fetchNull(int index) {", "bool fetchValue(int index, duckdb::Value &value) {",
                      "bool compareKey(int index, const duckdb::Value& parent, int& comparison) {",
                      "bool fetchNullableColumn(int index, T *value, bool &present) {"]:
        mark(statement, signature, "Column")
    batch = duck / "DbAppendBatch.h"
    change(batch, "struct AppendTable {", "struct AppendTable { std::string probeName; size_t pending = 0;")
    change(batch, "auto info = connection.TableInfo", "sb12::Scope probe(sb12::Open); probeName = name; auto info = connection.TableInfo")
    mark(batch, "bool bindColumn(int, const T* value) {", "Bind")
    mark(batch, "bool bindNull(int) {", "Bind")
    change(batch, "table.appender->EndRow();", "{ sb12::Scope row(sb12::Bind); table.appender->EndRow(); } ++table.pending;")
    change(batch, "for (auto* table : tables) table->appender->Flush();", """
        for (auto* table : tables) {
            sb12::Scope flush(sb12::Flush);
            sb12::Timer elapsed(table->pending ? "Flush" : "EmptyFlush", table->probeName.c_str());
            table->appender->Flush();
            table->pending = 0;
        }""")
    insert = duck / "DbTableOpInsert4Duckdb.h"
    change(insert, "target.appender->BeginRow();", "{ sb12::Scope row(sb12::Bind); target.appender->BeginRow(); }")


def build(build_dir, out, split_read=False, release_include=None, adapter_root=None, net_phases=False):
    entries = json.loads((build_dir / "compile_commands.json").read_text())
    out.mkdir()
    if release_include is None:
        instrument(out, split_read or net_phases)
        if net_phases:
            instrument_net(out)
    else:
        shutil.copytree(release_include, out / "include")

    def compile_unit(name):
        unit, = [item for item in entries if item["file"].endswith("/" + name) and Path(item["file"]).is_relative_to(DATABASE)]
        command = shlex.split(unit["command"])
        if "-O3" not in command or "-DEDADB_ENABLE_PROFILING=1" in command:
            raise ValueError(f"expected a non-profiled Release build: {name}")
        command = [item.replace(str(INCLUDE), str(out / "include")) for item in command]
        if adapter_root is not None:
            for folder in ("edadb/idb", "manager/builder/def_builder"):
                command = [arg.replace(str(DATABASE / folder), str(adapter_root / folder)) for arg in command]
        if (out / name).exists():
            command[command.index(unit["file"])] = str(out / name)
        if release_include is None:
            command[1:1] = ["-include", str(HERE / "sb12_probe.h"), "-iquote", str(Path(unit["file"]).parent)]
        else:
            command[1:1] = ["-MD", "-MF", str(out / (name + ".d"))]
        command[command.index("-o") + 1] = str(out / (name + ".o"))
        with (out / (name + ".log")).open("w") as log:
            subprocess.run(command, cwd=unit["directory"], stdout=log, stderr=subprocess.STDOUT, check=True)

    with ThreadPoolExecutor(7) as pool:
        list(pool.map(compile_unit, sum(LIBS.values(), [])))
    cache = (build_dir / "CMakeCache.txt").read_text()
    archiver = re.search(r"^CMAKE_CXX_COMPILER_AR:FILEPATH=(.+)$", cache, re.M)[1]
    for library, names in LIBS.items():
        shutil.copyfile(build_dir / "lib" / library, out / library)
        subprocess.run([archiver, "rs", out / library, *[out / (name + ".o") for name in names]], check=True)
    cwd = build_dir / "src/apps"
    args = shlex.split((cwd / "CMakeFiles/iEDA.dir/link.txt").read_text())
    if not LIBS.keys() <= {Path(arg).name for arg in args}:
        raise ValueError("expected static EDADB and builder libraries")
    args = [str(out / Path(arg).name) if Path(arg).name in LIBS else arg.replace("-flto=auto", "-flto=8") for arg in args]
    args[args.index("-o") + 1] = str(out / "iEDA")
    with (out / "link.log").open("w") as log:
        subprocess.run(args, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--split-read", action="store_true", help="Time ordered loading, sorting and in-memory iDB assembly without per-cell probes")
    mode.add_argument("--net-phases", action="store_true", help="Sample DuckDB operations during ordinary Net loading")
    mode.add_argument("--release-include", type=Path, help="Relink without probes using this EDADB include directory")
    options = parser.parse_args()
    build(options.build.resolve(), options.output.resolve(), options.split_read, options.release_include,
          net_phases=options.net_phases)
