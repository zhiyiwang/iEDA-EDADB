import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

parser = argparse.ArgumentParser()
for name in ("out", "sqlite_build", "duck_build", "sdk", "codec"):
    parser.add_argument(name, type=Path)
args = parser.parse_args()
out, sqlite, duck, sdk, codec = (value.resolve() for value in vars(args).values())
here = Path(__file__).resolve().parent
out.mkdir(parents=True, exist_ok=True)
for name, digest in {"model.hpp": "cdf12ab5a53b07e280b5eb8e5dc1b69ba27a590acf0c0b62d82713889b51536d",
                     "codec.hpp": "8b47a30ebb46b823ee9e20a576caf24fdaa673f116b228b082412624ddf8691b"}.items():
    if hashlib.sha256((codec / name).read_bytes()).hexdigest() != digest:
        raise RuntimeError(f"unexpected historical source {name}")

def compile_main(item):
    tag, build = item
    entry = next(row for row in json.loads((build / "compile_commands.json").read_text())
                 if row["file"].endswith("/builder.cpp") and "IdbBuilder.dir" in row["command"])
    cmd = shlex.split(entry["command"])
    cmd[cmd.index("-o")+1] = str(out / (tag+".o"))
    cmd[cmd.index("-c")+1] = str(here / "snapshot.cpp")
    cmd[1:1] = ["-I"+str(Path(entry["file"]).parent), "-I"+str(codec)]
    subprocess.run(cmd, cwd=entry["directory"], check=True)
    return tag, build

def compile_store():
    subprocess.run(["g++","-std=c++20","-O3","-DNDEBUG","-I"+str(sdk),"-I"+str(codec),
                    "-c",here/"store.cpp","-o",out/"store.o"],check=True)

with concurrent.futures.ThreadPoolExecutor(3) as pool:
    storage = pool.submit(compile_store)
    mains = list(pool.map(compile_main,[("sqlite",sqlite),("duckdb",duck)]))
    storage.result()

def link(item):
    tag, build = item
    app = build/"src/apps"
    cmd = shlex.split((app/"CMakeFiles/iEDA.dir/link.txt").read_text())
    cmd[cmd.index("-o")-1] = str(out/(tag+".o"))
    cmd[cmd.index("-o")+1] = str(out/tag)
    cmd += [str(out/"store.o"),"-L"+str(sdk),"-Wl,-rpath,"+str(sdk),"-lduckdb","-lsqlite3"]
    subprocess.run(cmd,cwd=app,check=True)
with concurrent.futures.ThreadPoolExecutor(2) as pool:
    list(pool.map(link,mains))
