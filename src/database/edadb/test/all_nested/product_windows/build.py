"""Replay all affected Release translation units in private archives, never overwrite the frozen build."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[5]
DB = Path("src/database")
CORE = DB / "edadb/core"
ADAPTER = DB / "manager/builder/def_builder"
IDB = DB / "edadb/idb"


def replace(path, old, new):
    text = path.read_text()
    if text.count(old) != 1:
        raise ValueError(f"{path}: expected one occurrence of {old}")
    path.write_text(text.replace(old, new))


def trial(source):
    writer, reader = [source / ADAPTER / f"def_{op}_edadb.cpp" for op in ("write", "read")]
    instance = source / IDB / "shadow/shadow_idb_instance.h"
    net = source / IDB / "shadow/shadow_idb_net.h"
    select = source / CORE / "include/edadb/backend/duckdb/DbTableOpSelect4Duckdb.h"
    replace(writer, "constexpr size_t window_size = 512;", 'const size_t window_size = std::getenv("PW_INSTANCE") ? 512 : 128;')
    replace(writer, "}, false, 512);", '}, false, std::getenv("PW_NET") ? 512 : 64);')
    replace(instance, "    bool fromShadow(idb::IdbInstance* obj, uint32_t* idx_ptr = nullptr) {",
            """    bool fromShadow(idb::IdbInstance* obj, uint32_t* idx_ptr = nullptr) {
        idb::IdbCellMaster* last = nullptr;
        return restoreInstance(obj, idx_ptr, last);
    }
    bool restoreInstance(idb::IdbInstance* obj, uint32_t* idx_ptr, idb::IdbCellMaster*& last) {""")
    replace(instance, "            idb::edadb_adapter::EdadbIdbHelper::findIdbCellMasterByName(_cell_master_name_sd);",
            """            last && last->get_name() == _cell_master_name_sd ? last :
            idb::edadb_adapter::EdadbIdbHelper::findIdbCellMasterByName(_cell_master_name_sd);
        last = cell_master;""")
    replace(reader, "    int32_t instance_count = 0;", """    idb::IdbCellMaster* last = nullptr;
    const bool cache = std::getenv("PW_CACHE");
    int32_t instance_count = 0;""")
    replace(reader, "if (!inst_sd.fromShadow(inst))", "if (!(cache ? inst_sd.restoreInstance(inst, nullptr, last) : inst_sd.fromShadow(inst)))")
    replace(reader, "bool DefReadEdadb::readIdbNet(void) {", "bool DefReadEdadb::readIdbNet(void) {\n    net_clock::Session session;")
    replace(select, "                duckdb_nested::readPayloadSlot(*active_payload", "                net_clock::Timer timer(int(this->child_idx));\n                duckdb_nested::readPayloadSlot(*active_payload")
    replace(reader, "        IdbNet* net = net_list->add_net(net_sd._net_name_sd);",
            "        net_clock::Timer total(3);\n        IdbNet* net = net_list->add_net(net_sd._net_name_sd);")
    replace(net, "        for (auto& pin_name_sd : _io_pin_name_list_sd) {", "        { net_clock::Timer pins(4);\n        for (auto& pin_name_sd : _io_pin_name_list_sd) {")
    replace(net, "        idb::IdbRegularWireList* wire_list = obj->get_wire_list();",
            "        }\n        net_clock::Timer wires(5);\n        idb::IdbRegularWireList* wire_list = obj->get_wire_list();")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("freeze", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--trial", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    build = args.freeze.resolve() / "full-duckdb"
    source = out / "source"
    paths = (CORE / "include", CORE / "src/core", IDB, ADAPTER)
    for path in paths:
        shutil.copytree(ROOT / path, source / path)
    if args.trial:
        trial(source)
    archives = {}
    entries = json.loads((build / "compile_commands.json").read_text())
    def compile_one(item):
        name, archive = item
        entry, = [e for e in entries if Path(e["file"]).name == name and name + ".o" in e["command"]]
        cmd = shlex.split(entry["command"])
        obj = out / (name + ".o")
        cmd[cmd.index("-o") + 1] = str(obj)
        for path in paths:
            cmd = [arg.replace(str(ROOT/path), str(source/path)) for arg in cmd]
        cmd[1:1] = ["-I" + str(source/"src"), "-MD", "-MF", str(obj)+".d"]
        if args.trial:
            cmd[1:1] = ["-include", str(HERE/"net_clock.h")]
        subprocess.run(cmd, cwd=entry["directory"], check=True)
        deps = Path(str(obj)+".d").read_text()
        for path in paths:
            if str(ROOT/path) + "/" in deps:
                raise ValueError(f"mixed private and live headers in {name}: {path}")
        return archive, obj
    members = {"def_write_edadb.cpp": "libdef_builder.a", "def_read_edadb.cpp": "libdef_builder.a",
               "edadb_idb_init.cpp": "libdb_edadb.a", "edadb.cpp": "libedadb.a"}
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for archive, obj in pool.map(compile_one, members.items()):
            if archive not in archives:
                archives[archive] = shutil.copyfile(build/"lib"/archive, out/archive)
            subprocess.run(["gcc-ar-10", "rs", out/archive, obj], check=True)
    app = build / "src/apps"
    def link(name):
        cmd = shlex.split((app/"CMakeFiles/iEDA.dir/link.txt").read_text())
        cmd = [str(archives.get(Path(arg).name, arg)) for arg in cmd]
        if name == "graph":
            cmd[cmd.index("-o") - 1] = str(build/"bin/graph.o")
        cmd[cmd.index("-o") + 1] = str(out/name)
        subprocess.run(cmd + ["-flto=4"], cwd=app, check=True)
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        list(pool.map(link, ("iEDA", "graph")))
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    files = {str(p.relative_to(source)): sha(p) for p in source.rglob("*") if p.is_file()}
    (out/"build.json").write_text(json.dumps(dict(trial=args.trial, sources=files, binaries={
        key: sha(out/key) for key in ("graph", "iEDA")}), indent=2)+"\n")


if __name__ == "__main__":
    main()
