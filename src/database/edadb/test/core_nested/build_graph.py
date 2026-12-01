"""Build the object-graph oracle using the exact archives in a candidate build manifest."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core_relational"))
from build import BUILD, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate_dir", type=Path)
    args = parser.parse_args()
    candidate = args.candidate_dir.resolve()
    manifest = json.loads((candidate / "build.json").read_text())
    archives = manifest["private_archives"]
    if any(sha(candidate / lib) != digest for lib, digest in archives.items()):
        raise ValueError("private archive changed since build")
    app = BUILD / "src/apps"
    recipe = app / "CMakeFiles/iEDA.dir/link.txt"
    if sha(recipe) != manifest["cache"]["link.txt"]:
        raise ValueError("iEDA link recipe differs from the candidate")
    entries = json.loads((BUILD / "compile_commands.json").read_text())
    entry = next(item for item in entries if item["file"].endswith("/builder.cpp")
                 and "IdbBuilder.dir" in item["command"])
    cmd = shlex.split(entry["command"])
    obj = candidate / "graph.o"
    cmd[cmd.index("-o") + 1] = str(obj)
    cmd[cmd.index("-c") + 1] = str(HERE.parent / "ordered_paths/graph.cpp")
    cmd.insert(1, "-I" + str(Path(entry["file"]).parent))
    subprocess.run(cmd, cwd=entry["directory"], check=True)
    link = [str(candidate / Path(arg).name) if Path(arg).name in archives else arg
            for arg in shlex.split(recipe.read_text())]
    index = link.index("-o")
    if not link[index - 1].endswith(".o"):
        raise ValueError("unexpected iEDA main object")
    link[index - 1], link[index + 1] = str(obj), str(candidate / "graph")
    subprocess.run([*link, "-flto=12"], cwd=app, check=True)


if __name__ == "__main__":
    main()
