"""Relink a SQLite candidate without modifying the frozen binaries or archives."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

build, out = [Path(item).resolve() for item in sys.argv[1:]]
evidence = Path(__file__).with_name("engine-results") / "manifest.json"
if evidence.exists():
    header = Path(__file__).resolve().parents[2] / "core/include/edadb/backend/sqlite/DbStatement4Sqlite.h"
    if hashlib.sha256(header.read_bytes()).hexdigest() != json.loads(evidence.read_text())["source"][header.name]:
        raise SystemExit("Apply engine-results/sqlite-text-key.diff to the clean milestone core before building the candidate")
out.mkdir(parents=True, exist_ok=False)
archives = {"def_read_edadb.cpp": "libdef_builder.a", "def_write_edadb.cpp": "libdef_builder.a",
            "edadb_idb_init.cpp": "libdb_edadb.a", "edadb.cpp": "libedadb.a"}
changed = {path.name.removesuffix(".o.d") for path in (build / "src/database").rglob("*.o.d")
           if "/test/" not in str(path) and "/DbStatement4Sqlite.h" in path.read_text()}
if changed != archives.keys():
    raise RuntimeError(f"Review changed translation units: {changed}")
entries = [entry for entry in json.loads((build / "compile_commands.json").read_text())
           if Path(entry["file"]).name in changed]
if len(entries) != len(changed):
    raise RuntimeError("Ambiguous compile commands")

def compile_unit(entry):
    cmd = shlex.split(entry["command"])
    cmd[cmd.index("-o") + 1] = str(out / (Path(entry["file"]).name + ".o"))
    subprocess.run(cmd, cwd=entry["directory"], check=True)

with concurrent.futures.ThreadPoolExecutor(max_workers=len(entries)) as executor:
    list(executor.map(compile_unit, entries))
for name in set(archives.values()):
    shutil.copyfile(build / "lib" / name, out / name)
    subprocess.run(["gcc-ar-10", "rs", out / name, *(out / (src + ".o") for src, archive in archives.items()
                                                       if archive == name)], check=True)
app = build / "src/apps"
link = shlex.split((app / "CMakeFiles/iEDA.dir/link.txt").read_text())
link[link.index("-o") + 1] = str(out / "iEDA")
link = [str(out / Path(arg).name) if Path(arg).name in archives.values() else arg for arg in link]
subprocess.run(link, cwd=app, check=True)
