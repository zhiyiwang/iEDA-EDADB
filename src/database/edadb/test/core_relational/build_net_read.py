"""Build the existing Net-only reader against a selected EDADB header tree."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import shutil
import subprocess

from build_sb12_probe import HERE, INCLUDE, LIBS

adapter = HERE.parents[1] / "idb"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("build", type=Path)
parser.add_argument("headers", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("program", type=Path, nargs="?", default=HERE.parent / "ordered_paths/filler_net_read.cpp")
parser.add_argument("--adapter", type=Path, default=adapter)
parser.add_argument("--libraries", type=Path, help="matching Release archives from build_sb12_probe.py")
parser.add_argument("--count-new", action="store_true", help="count C++ allocations in the geometry probe instead of timing")
args = parser.parse_args()
build, headers, output = args.build.resolve(), args.headers.resolve(), args.output.resolve()
main_source, source_adapter = args.program.resolve(), args.adapter.resolve()
if args.count_new and main_source.name != "sample_net_geometry.cpp":
    parser.error("--count-new requires sample_net_geometry.cpp")
output.mkdir()
shutil.copytree(headers, output / "include")
entries = json.loads((build / "compile_commands.json").read_text())


def compile_object(source):
    entry = next(item for item in entries if item["file"].endswith("/edadb_idb_init.cpp"))
    if source == main_source and source.name in ("sample_wire_restore.cpp", "sample_net_geometry.cpp"):
        entry = next(item for item in entries if item["file"].endswith("/builder.cpp")
                     and "IdbBuilder.dir" in item["command"])
    flags = shlex.split(entry["command"])
    if "-O3" not in flags or "-DEDADB_ENABLE_PROFILING=0" not in flags:
        raise ValueError("expected Release without profiling")
    flags = [arg.replace(str(INCLUDE), str(output / "include")) for arg in flags]
    obj = output / (source.name + ".o")
    flags[flags.index("-o") + 1] = str(obj)
    flags[flags.index(entry["file"])] = str(source)
    flags = [arg.replace(str(adapter), str(source_adapter)) for arg in flags]
    if args.count_new and source == main_source:
        flags.append("-DCOUNT_NET_ALLOCATIONS")
    flags += ["-ffunction-sections", "-fdata-sections", "-fno-lto", "-MD", "-MF", str(obj) + ".d"]
    subprocess.run(flags, cwd=entry["directory"], check=True)
    return str(obj)


with ThreadPoolExecutor(2) as pool:
    objects = list(pool.map(compile_object, (main_source,
                                             HERE.parents[1] / "idb/edadb_idb_init.cpp")))
app = build / "src/apps"
link = shlex.split((app / "CMakeFiles/iEDA.dir/link.txt").read_text())
if args.libraries:
    link = [str(args.libraries.resolve() / Path(arg).name) if Path(arg).name in LIBS else arg for arg in link]
if args.count_new:
    link.append("-Wl,--wrap=_Znwm")
main = link.index("-o") - 1
link[link.index("-o") + 1] = str(output / "net_read")
link[main:main+1] = [*objects, "-Wl,--gc-sections"]
subprocess.run(link, cwd=app, check=True)
