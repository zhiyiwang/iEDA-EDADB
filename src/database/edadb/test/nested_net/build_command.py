"""Relink an experimental iEDA; replace only ordinary Net dispatch in temporary source copies."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess

parser = argparse.ArgumentParser()
for key in ("duck_build","out","store_object"):
    parser.add_argument(key,type=Path)
parser.add_argument("--instance-appender", action="store_true",
                    help="replay the archived Instance writer against the milestone core headers")
args = parser.parse_args()
build,out,storage = (value.resolve() for value in (args.duck_build, args.out, args.store_object))
out.mkdir()
here = Path(__file__).resolve().parent
prototype = here/"instance_append"
core = here.parents[1]/"core"
if args.instance_appender:
    milestone = json.loads((prototype/"results/source.json").read_text())["core_checkout"]
    headers = subprocess.check_output(["git", "-C", core, "archive", milestone, "include"])
    subprocess.run(["tar", "-x", "-C", out], input=headers, check=True)
entries=json.loads((build/"compile_commands.json").read_text())
def compile_unit(unit):
    target="builder.cpp" if unit=="snapshot" else unit+".cpp"
    entry=next(row for row in entries if Path(row["file"]).name==target and
               (unit!="snapshot" or "IdbBuilder.dir" in row["command"]))
    original=Path(entry["file"])
    source=here/"snapshot.cpp"
    if unit!="snapshot":
        archived = args.instance_appender and unit=="def_write_edadb"
        code=((prototype/original.name) if archived else original).read_text()
        if unit=="def_read_edadb":
            definition="bool readNestedNetCommand(const std::function<bool(edadb::Shadow<idb::IdbNet>&)>&);"
            before="readShadowFamily<edadb::Shadow<idb::IdbNet>>(_ordered_scan, "
            after="readNestedNetCommand("
        else:
            definition="bool writeNestedNetCommand(idb::IdbNetList*);"
            start=code.index("    vector<idb::IdbNet*>& net_vec",code.index("int32_t DefWriteEdadb::writeIdbNet("))
            end=code.index("\n}",start)
            before=code[start:end]
            if "insert_op.insert(&net_sd)" not in before: raise RuntimeError("review writer")
            after="    return writeNestedNetCommand(net_list) ? kDbSuccess : kDbFail;"
        anchor='#include "edadb_idb_schema.h"'
        if code.count(before)!=1 or code.count(anchor)!=1: raise RuntimeError("review adapter")
        source=out/original.name
        source.write_text(code.replace(before,after).replace(anchor,anchor+'\n#include <functional>\n'+definition))
    obj=out/(unit+".o")
    cmd=shlex.split(entry["command"])
    if args.instance_appender:
        cmd=[arg.replace("-I"+str(core)+"/include", "-I"+str(out)+"/include") for arg in cmd]
        cmd.insert(1,"-I"+str(prototype))
    cmd[cmd.index("-c")+1]=str(source)
    cmd[cmd.index("-o")+1]=str(obj)
    cmd[1:1]=["-I"+str(original.parent),"-I"+str(here/"frozen-codec"),"-DNET_COMMAND_HOOK"]
    subprocess.run(cmd,cwd=entry["directory"],check=True)
    return str(obj)
with ThreadPoolExecutor(3) as pool:
    objects=list(pool.map(compile_unit,("snapshot","def_read_edadb","def_write_edadb")))
app=build/"src/apps"
cmd=shlex.split((app/"CMakeFiles/iEDA.dir/link.txt").read_text())
cmd[cmd.index("-o")+1]=str(out/"iEDA")
cmd[cmd.index("-o"):cmd.index("-o")]=[*objects,str(storage)]
cmd+=["-lsqlite3"]
subprocess.run(cmd,cwd=app,check=True)
