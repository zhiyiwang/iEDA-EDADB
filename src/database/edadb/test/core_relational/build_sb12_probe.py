"""Relink a diagnostic iEDA using a matching, completed CMake Makefiles Release build."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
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


def instrument(out, split_read=False, method=None):
    headers = out / "include"
    shutil.copytree(INCLUDE, headers)
    recorder = "DirectReport" if method == "m7" else "Sampler"
    for name, signature in [
        ("def_read_edadb.cpp", "bool DefReadEdadb::createDbByEdadb(const char* edadb_path) {"),
        ("def_write_edadb.cpp", "bool DefWriteEdadb::writeChip2Edadb() {"),
    ]:
        shutil.copyfile(BUILDER / "def_builder" / name, out / name)
        if not split_read:
            change(out / name, signature, signature + f" sb12::{recorder} report; sb12::Scope adapter(sb12::Adapter);")
    shutil.copyfile(BUILDER / "builder.cpp", out / "builder.cpp")
    if not method:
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
    for signature in methods:
        mark(api, signature, "Core")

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
    if not method:
        change(manager, "auto result = connection->Query(sql);",
               'auto result = [&]() { sb12::Timer elapsed("Query", sql.c_str()); return connection->Query(sql); }();')
    statement = duck / "DbStatement4Duckdb.h"
    for expr, label, arg in [
        ("connection->Prepare(sql)", "Prepare", "sql.c_str()"),
        ("stmt->Execute(params, false)", "Execute", "stmt->query.c_str()"),
        ("result->Fetch()", "Fetch", "nullptr"),
    ]:
        timer = "" if method else f'sb12::Timer elapsed("{label}", {arg} ? {arg} : "-"); '
        change(statement, expr + ";", '[&]() { sb12::Scope query(sb12::Statement); ' + timer + f'return {expr}; }}();')
    for signature in ["bool fetchNull(int index) {", "bool fetchValue(int index, duckdb::Value &value) {",
                      "bool compareKey(int index, const duckdb::Value& parent, int& comparison) {",
                      "bool fetchNullableColumn(int index, T *value, bool &present) {"]:
        mark(statement, signature, "Column")
    batch = duck / "DbAppendBatch.h"
    mark(batch, "bool bindColumn(int, const T* value) {", "Bind")
    mark(batch, "bool bindNull(int) {", "Bind")
    insert = duck / "DbTableOpInsert4Duckdb.h"
    change(insert, "target.appender->BeginRow();", "{ sb12::Scope row(sb12::Bind); target.appender->BeginRow(); }")
    flush = "for (auto* table : tables) table->appender->Flush();"
    end_row = "{ sb12::Scope row(sb12::Bind); table.appender->EndRow(); }"
    if method:
        change(batch, "auto info = connection.TableInfo", "sb12::Scope probe(sb12::Open); auto info = connection.TableInfo")
        change(batch, "table.appender->EndRow();", end_row)
        change(batch, flush, "for (auto* table : tables) { sb12::Scope flush(sb12::Flush); table->appender->Flush(); }")
        return
    change(batch, "struct AppendTable {", "struct AppendTable { std::string probeName; size_t pending = 0;")
    change(batch, "auto info = connection.TableInfo", "sb12::Scope probe(sb12::Open); probeName = name; auto info = connection.TableInfo")
    change(batch, "table.appender->EndRow();", end_row + " ++table.pending;")
    change(batch, flush, """
        for (auto* table : tables) {
            sb12::Scope flush(sb12::Flush);
            sb12::Timer elapsed(table->pending ? "Flush" : "EmptyFlush", table->probeName.c_str());
            table->appender->Flush();
            table->pending = 0;
        }""")


NET_VARIANTS = ("keys", "shadow", "sorted", "restore")


def ablate_net(out, variant):
    reader = out / "def_read_edadb.cpp"
    shutil.copyfile(BUILDER / "def_builder" / reader.name, reader)
    if variant == "keys":
        child = out / "include/edadb/DbChildReadTraversal.h"
        change(child, "namespace edadb {", """namespace idb::edadb_adapter {
class NetPinRef;
inline std::size_t matched_refs = 0;
}
namespace edadb {""")
        fetch = "if (op.template fetchVectorRow<Trait>(&fetched, parents, positions) < 0)"
        change(child, fetch, """if constexpr (std::is_same_v<typename Trait::VecCppType, idb::edadb_adapter::NetPinRef>) {
                    ++idb::edadb_adapter::matched_refs;
                } else """ + fetch)
    start = "auto reader = edadb::makeReadAllOp<Store>(edadb::ReadMode::OrderedCursor);"
    change(reader, start, """constexpr bool net_family = std::is_same_v<Store, edadb::Shadow<idb::IdbNet>>;
    std::size_t pin_refs = 0;
    """ + start)
    order = "const auto order = row->_order_sd;"
    change(reader, order, """if constexpr (net_family) pin_refs += row->_instance_pin_list_sd.size();
        """ + order)
    sort = "std::stable_sort(rows.begin(), rows.end(),"
    if variant in ("keys", "shadow"):
        change(reader, sort, "if constexpr (!net_family) " + sort)
    matched = "idb::edadb_adapter::matched_refs" if variant == "keys" else "pin_refs"
    loop = "for (auto& entry : rows) {"
    change(reader, loop, f"""if constexpr (net_family) {{
        const std::size_t matched = {matched};
        const bool sorted = std::is_sorted(rows.begin(), rows.end(),
            [](const auto& left, const auto& right) {{ return left.first < right.first; }});
        std::fprintf(stderr, "\\nM9_NET\\t%zu\\t%zu\\t%d\\n", rows.size(), matched, int(sorted));
        if (rows.size() != 1293413 || matched != 4767082) return false;
    }}
    """ + loop)
    if variant != "restore":
        restore = "if (!restoreRoot(*entry.second)) return false;"
        change(reader, restore, "if constexpr (!net_family) { " + restore + " }")
        builder = out / "builder.cpp"
        shutil.copyfile(BUILDER / builder.name, builder)
        change(builder, "    buildNet();\n    buildBus();\n    log();\n\n    return _def_service;",
               "    return _def_service;")


def build(build_dir, out, split_read=False, method=None, ablation=None, stop_mode="perf"):
    entries = json.loads((build_dir / "compile_commands.json").read_text())
    out.mkdir()
    if ablation:
        shutil.copytree(INCLUDE, out / "include")
        if ablation in STOPS:
            instrument_stops(out, ablation)
        elif ablation == "n2-vector":
            ablate_pin_refs(out, "n2")
            vector_pin_refs(out)
        elif ablation in PIN_VARIANTS:
            ablate_pin_refs(out, ablation)
        else:
            ablate_net(out, ablation)
    elif method == "baseline":
        shutil.copytree(INCLUDE, out / "include")
    else:
        instrument(out, split_read, method)

    def compile_unit(name):
        unit, = [item for item in entries if item["file"].endswith("/" + name) and Path(item["file"]).is_relative_to(DATABASE)]
        command = shlex.split(unit["command"])
        if "-O3" not in command or "-DEDADB_ENABLE_PROFILING=1" in command:
            raise ValueError(f"expected a non-profiled Release build: {name}")
        command = [item.replace(str(INCLUDE), str(out / "include")) for item in command]
        if (out / name).exists():
            command[command.index(unit["file"])] = str(out / name)
        if ablation:
            command[1:1] = ["-iquote", str(Path(unit["file"]).parent)]
            if ablation in STOPS:
                command[1:1] = [f"-DSB12_VERIFY_FIELDS={int(stop_mode == 'verify')}", "-include", str(out / "sb12_stops.h")]
        elif method != "baseline":
            command[1:1] = ["-include", str(HERE / "sb12_probe.h"), "-iquote", str(Path(unit["file"]).parent)]
        if method == "m7":
            command.insert(1, "-DSB12_DIRECT=1")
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
    args = [str(out / Path(arg).name) if Path(arg).name in LIBS else arg for arg in args]
    args[args.index("-o") + 1] = str(out / "iEDA")
    with (out / "link.log").open("w") as log:
        subprocess.run(args, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=True)


PIN_VARIANTS = ("n0", "n1", "n2")


def ablate_pin_refs(out, variant):
    child = out / "include/edadb/DbChildReadTraversal.h"
    change(child, "namespace edadb {", """#include <chrono>
#include <functional>
namespace idb::edadb_adapter { class NetPinRef; }
namespace sb12_pin {
using Clock = std::chrono::steady_clock;
inline long long ns(Clock::duration duration) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(duration).count();
}
inline std::size_t matched = 0;
inline std::size_t digest = 0;
template <typename Ref>
void consume(const Ref& ref) {
    digest = digest * 1000003 + ref._order_sd;
    digest = digest * 1000003 + std::hash<std::string>{}(ref.instance_name);
    digest = digest * 1000003 + std::hash<std::string>{}(ref.pin_name);
}
}
namespace edadb {""")
    fetch = "if (op.template fetchVectorRow<Trait>(&fetched, parents, positions) < 0)"
    action = {
        "n0": "",
        "n1": """typename Trait::VecCppType ref{};
                    if (op.readFetchedObject(&ref, parents) < 0) {
                        op.status = -1;
                        break;
                    }
                    sb12_pin::consume(ref);""",
        "n2": fetch + """ {
                        op.status = -1;
                        break;
                    }
                    sb12_pin::consume(fetched.back());""",
    }[variant]
    change(child, fetch, """if constexpr (std::is_same_v<typename Trait::VecCppType, idb::edadb_adapter::NetPinRef>) {
                    ++sb12_pin::matched;
                    """ + action + """
                } else """ + fetch)
    reader = out / "def_read_edadb.cpp"
    shutil.copyfile(BUILDER / "def_builder" / reader.name, reader)
    start = "auto reader = edadb::makeReadAllOp<Store>(edadb::ReadMode::OrderedCursor);"
    change(reader, start, """constexpr bool net_family = std::is_same_v<Store, edadb::Shadow<idb::IdbNet>>;
    using Clock = sb12_pin::Clock;
    Clock::time_point loaded;
    const auto started = Clock::now();
    """ + start)
    change(reader, "if (status == 0) break;\n        const auto order = row->_order_sd;",
           """if (status == 0) {
            loaded = Clock::now();
            break;
        }
        const auto order = row->_order_sd;""")
    report = r'''if constexpr (net_family) {
        std::fprintf(stderr, "\nM9_NETPIN\t%zu\t%zu\t%zu\t%lld\t%lld\t%lld\n",
            rows.size(), sb12_pin::matched, sb12_pin::digest,
            sb12_pin::ns(loaded - started), order_ns, restore_ns);
    }'''
    if variant != "n2":
        sort = "std::stable_sort(rows.begin(), rows.end(),"
        change(reader, sort, """if constexpr (net_family) {
        constexpr long long order_ns = 0, restore_ns = 0;
        """ + report + """
        return true;
    }
    """ + sort)
        builder = out / "builder.cpp"
        shutil.copyfile(BUILDER / builder.name, builder)
        change(builder, "    buildNet();\n    buildBus();\n    log();\n\n    return _def_service;",
               "    return _def_service;")
    else:
        sort = "std::stable_sort(rows.begin(), rows.end(),"
        change(reader, sort, "const auto sorting = Clock::now();\n    " + sort)
        loop = "for (auto& entry : rows) {"
        change(reader, loop, "const auto sorted = Clock::now();\n    " + loop)
        end = "entry.second.reset();\n    }"
        change(reader, end, end + """
    const auto finished = Clock::now();
    const auto order_ns = sb12_pin::ns(sorted - sorting);
    const auto restore_ns = sb12_pin::ns(finished - sorted);
    """ + report)


def vector_pin_refs(out):
    statement = out / "include/edadb/backend/duckdb/DbStatement4Duckdb.h"
    state = "bool have_row = false, executed = false, done = false, failed = false;"
    change(statement, state, state + """
    bool pin_refs = false;
    inline static std::size_t pin_reads[3]{};""")
    prepare = "auto candidate = connection->Prepare(sql);"
    change(statement, prepare, prepare + r'''
            pin_refs = sql.find("FROM \"iNetSD__instance_pin_list_sd_iNetPinRef\"") != std::string::npos;''')
    cell = "const auto cell = chunk->GetValue(index, row);"
    change(statement, cell, """if (pin_refs && index < 3) {
                const auto& column = chunk->data[index];
                const auto type = column.GetType().id();
                if (column.GetVectorType() != duckdb::VectorType::FLAT_VECTOR)
                    return fail("SB12 expected a flat column");
                ++pin_reads[index];
                present = duckdb::FlatVector::Validity(column).RowIsValid(row);
                if (!present) return true;
                if constexpr (std::is_same_v<T, uint64_t>) {
                    if (index != 0 || type != duckdb::LogicalTypeId::UBIGINT)
                        return fail("unexpected SB12 order column");
                    *value = duckdb::FlatVector::GetData<uint64_t>(column)[row];
                } else if constexpr (std::is_same_v<T, std::string>) {
                    if (index == 0 || type != duckdb::LogicalTypeId::VARCHAR)
                        return fail("unexpected SB12 name column");
                    *value = duckdb::FlatVector::GetData<duckdb::string_t>(column)[row].GetString();
                } else return fail("unexpected SB12 field type");
                return true;
            }
            """ + cell)
    done = "done = true;\n                return DbFetchStepResult::Done;"
    change(statement, done, r'''if (pin_refs)
                    std::fprintf(stderr, "\nM9_NETVECTOR\t%zu\t%zu\t%zu\n", pin_reads[0], pin_reads[1], pin_reads[2]);
                ''' + done)


STOPS = ("inst0", "net0", "pin0", "pin1", "stages", "stages-vector")


def instrument_stops(out, variant):
    shutil.copyfile(HERE / "sb12_stops.h", out / "sb12_stops.h")
    routed = os.environ.get("M9_DESIGN") == "test10"
    if routed:
        change(out / "sb12_stops.h", "bool routed = false;", "bool routed = true;")
    headers = out / "include/edadb"
    for backend, header, sql, site in (
        ("sqlite", "DbStatement4Sqlite.h", "sql", "return sqlite3_prepare_v2(db, sql.c_str(), -1, &(stmt), 0);"),
        ("duckdb", "DbStatement4Duckdb.h", "stmt->query", "result = stmt->Execute(params, false);"),
    ):
        change(headers / "backend" / backend / header, site,
               f'if ({sql}.rfind("SELECT ", 0) == 0) std::fprintf(stderr, "\\nM9_SQL\\t%s\\n", {sql}.c_str());\n            ' + site)
    if variant == "stages-vector":
        vector_pin_refs(out)
    if variant in ("inst0", "net0"):
        traverser = headers / "DbObjectTraverser.h"
        scalars = "travObjectMemberScalars<TypeStack, TableDefT, ObjT, Op>("
        skip = ("if constexpr (Op == DbOperation::READ_ALL && std::is_same_v<ObjT, sb12_stops::Instance>) return;"
                if variant == "inst0" else
                "if constexpr (!(Op == DbOperation::READ_ALL && std::is_same_v<ObjT, sb12_stops::Net>))")
        if routed and variant == "net0":
            skip = """if constexpr (!((Op == DbOperation::READ_ALL && std::is_same_v<ObjT, sb12_stops::Net>) ||
              (Op == DbOperation::QUERY_BY_FK && (std::is_same_v<ObjT, sb12_stops::Wire> ||
               std::is_same_v<ObjT, sb12_stops::Segment>))))"""
        change(traverser, scalars, skip + "\n        " + scalars)
    child = headers / "DbChildReadTraversal.h"
    fetch = "op.template fetchVectorRow<Trait>(&fetched, parents, positions)"
    ref_mode = {"net0": 0, "pin0": 0, "pin1": 1}.get(variant, 2)
    route_step = ""
    if routed:
        descend = """typename Trait::VecCppType parent{};
                            return op.readFetchedObject(&parent, parents);""" if variant == "net0" else ""
        route_step = """
                        } else if constexpr (std::is_same_v<typename Trait::VecCppType, sb12_stops::Wire>) {
                            ++sb12_stops::wires;
                            """ + descend + """
                        } else return -1;
                    } else if constexpr (std::is_same_v<Stack, TypeStack<sb12_stops::Net, sb12_stops::Wire>>) {
                            ++sb12_stops::segments;
                            """ + descend + """
                    } else if constexpr (std::is_same_v<Stack, TypeStack<sb12_stops::Net, sb12_stops::Wire, sb12_stops::Segment>>) {
                        using Child = typename Trait::VecCppType;
                        if constexpr (std::is_same_v<Child, idb::edadb_adapter::RegularWireViaRef>) ++sb12_stops::vias;
                        else if constexpr (std::is_same_v<Child, uint64_t>) ++sb12_stops::virtual_points;
                        else ++sb12_stops::points;
                        """ + ("return 0;" if variant == "net0" else "")
    else:
        route_step = "} else return -1;"
    change(child, "if (" + fetch + " < 0)", """
                auto readMatchedRow = [&]() -> int {
                    if constexpr (std::is_same_v<Stack, TypeStack<sb12_stops::Net>>) {
                        if constexpr (std::is_same_v<typename Trait::VecCppType, idb::edadb_adapter::NetPinRef>) {
                            ++sb12_stops::refs;
                            constexpr int mode = """ + str(ref_mode) + """;
                            if constexpr (mode == 0) return 0;
                            if constexpr (mode == 1) {
                                typename Trait::VecCppType ref{};
                                if (op.readFetchedObject(&ref, parents) < 0) return -1;
                                sb12_stops::consumePin(ref);
                                return 0;
                            }
                            if (""" + fetch + """ < 0) return -1;
                            if constexpr (sb12_stops::verify_fields) sb12_stops::consumePin(fetched.back());
                            return 0;
                        } else if constexpr (std::is_same_v<typename Trait::VecCppType, std::string>) {
                            ++sb12_stops::io;
                            """ + ("return 0;" if variant == "net0" else "") + """
                        """ + route_step + """
                    }
                    return """ + fetch + """;
                };
                if (readMatchedRow() < 0)""")
    reader = out / "def_read_edadb.cpp"
    shutil.copyfile(BUILDER / "def_builder" / reader.name, reader)
    start = "auto reader = edadb::makeReadAllOp<Store>(edadb::ReadMode::OrderedCursor);"
    change(reader, start, """return sb12_stops::selectStop<Store>([&](auto selected) -> bool {
    constexpr int Stop = decltype(selected)::value;
    sb12_stops::FamilySample<Store, Stop> sample;
    if constexpr (Stop >= 0) sample.start = sb12_stops::Clock::now();
    """ + start)
    order = "const auto order = row->_order_sd;"
    change(reader, order, """if constexpr (Stop >= 0) {
            if (!sample.observe(*row)) return false;
            if constexpr (Stop <= 1) continue;
        }
        """ + order)
    sort = "std::stable_sort(rows.begin(), rows.end(),"
    change(reader, sort, """if constexpr (Stop >= 0) {
        if constexpr (Stop == 2 || Stop == 3) sb12_stops::keepDecoded(rows);
        sample.loaded = sample.sorted = sb12_stops::Clock::now();
        if constexpr (Stop <= 2) return sample.report(rows, sample.loaded);
    }
    """ + sort)
    restore = "for (auto& entry : rows) {"
    change(reader, restore, """if constexpr (Stop >= 3) {
        sample.sorted = sb12_stops::Clock::now();
        if constexpr (Stop == 3) return sample.report(rows, sample.sorted);
    }
    """ + restore)
    change(reader, "entry.second.reset();\n    }\n    return true;", """entry.second.reset();
    }
    if constexpr (Stop == 4) return sample.report(rows, sb12_stops::Clock::now());
    return true;
    });""")
    pin = 'CHECK_READ_PROFILE("adapter.root.Pin",'
    change(reader, pin, "if (sb12_stops::stopAtInstance()) return true;\n    " + pin)
    builder = out / "builder.cpp"
    shutil.copyfile(BUILDER / builder.name, builder)
    original = "    buildNet();\n    buildBus();\n    log();\n\n    return _def_service;"
    change(builder, original, """    if (sb12_stops::mode() != "r5") return _def_service;
    sb12_stops::post("buildNet", [&] { buildNet(); });
    sb12_stops::post("buildBus", [&] { buildBus(); });
    sb12_stops::post("log", [&] { log(); });
    return _def_service;""")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stop-mode", choices=("perf", "verify"), default="perf",
                        help="M9 R/N builds only: omit field hashes (default) or compute them for verification")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--split-read", action="store_true", help="Time ordered loading, sorting and in-memory iDB assembly without per-cell probes")
    mode.add_argument("--method", choices=("baseline", "m6", "m7"), help="Isolate the unprobed, sampling or direct-timing build")
    mode.add_argument("--ablation", choices=NET_VARIANTS + PIN_VARIANTS + ("n2-vector",) + STOPS, help="Build an SB12 read variant")
    options = parser.parse_args()
    build(options.build.resolve(), options.output.resolve(), options.split_read, options.method, options.ablation, options.stop_mode)
