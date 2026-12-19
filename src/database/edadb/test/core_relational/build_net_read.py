"""Build the existing Net-only reader against a selected EDADB header tree."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from build_sb12_probe import HERE, INCLUDE

build, headers, output = [Path(arg).resolve() for arg in sys.argv[1:4]]
main_source = Path(sys.argv[4]).resolve() if len(sys.argv) == 5 else HERE.parent / "ordered_paths/filler_net_read.cpp"
output.mkdir()
shutil.copytree(headers, output / "include")
entries = json.loads((build / "compile_commands.json").read_text())


def compile_object(source):
    entry = next(item for item in entries if item["file"].endswith("/edadb_idb_init.cpp"))
    if source == main_source and source.name == "sample_wire_restore.cpp":
        entry = next(item for item in entries if item["file"].endswith("/builder.cpp")
                     and "IdbBuilder.dir" in item["command"])
    flags = shlex.split(entry["command"])
    if "-O3" not in flags or "-DEDADB_ENABLE_PROFILING=0" not in flags:
        raise ValueError("expected Release without profiling")
    flags = [arg.replace(str(INCLUDE), str(output / "include")) for arg in flags]
    obj = output / (source.name + ".o")
    flags[flags.index("-o") + 1] = str(obj)
    flags[flags.index(entry["file"])] = str(source)
    flags += ["-ffunction-sections", "-fdata-sections", "-fno-lto", "-MD", "-MF", str(obj) + ".d"]
    subprocess.run(flags, cwd=entry["directory"], check=True)
    return str(obj)


with ThreadPoolExecutor(2) as pool:
    objects = list(pool.map(compile_object, (main_source,
                                             HERE.parents[1] / "idb/edadb_idb_init.cpp")))
app = build / "src/apps"
link = shlex.split((app / "CMakeFiles/iEDA.dir/link.txt").read_text())
main = link.index("-o") - 1
link[link.index("-o") + 1] = str(output / "net_read")
link[main:main+1] = [*objects, "-Wl,--gc-sections"]
subprocess.run(link, cwd=app, check=True)
