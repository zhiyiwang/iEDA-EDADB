"""Privately build DuckDB iEDA and its graph oracle from one ready source snapshot.

    python3 -B build.py                 # read-only preflight, no compiler
    python3 -B build.py --build         # only after the candidate sources are ready
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from net_window import build as frozen

APP = frozen.BUILD / "src/apps"
GRAPH = HERE.parent / "ordered_paths/graph.cpp"
OUT = Path("/tmp/nested-inline-duck-v1")
PIN = HERE.parent / "pin_batch/results/build-duckdb.json"


def preflight():
    control = frozen.accepted("duckdb")
    link = control["link_command"]
    if frozen.link_inputs(link, APP) != frozen.FROZEN["duckdb"][1]:
        raise ValueError("Frozen Release link inputs changed")
    main = link.index("-o") - 1
    if Path(link[main]).name != "ieda_main.cpp.o" or link.count(link[main]) != 1:
        raise ValueError("Review the graph main substitution")
    recipes = frozen.units(frozen.BUILD, "duckdb")
    schema_users = {path.name.removesuffix(".o.d") for path in frozen.BUILD.rglob("*.o.d")
                    if os.fsencode(frozen.SCHEMA) in path.read_bytes()}
    if schema_users != recipes.keys() - {"edadb.cpp"}:
        raise ValueError(f"Review production schema dependencies: {schema_users}")
    entry, = [item for item in frozen.load(frozen.BUILD / "compile_commands.json")
              if Path(item["file"]).name == "builder.cpp" and "IdbBuilder.dir" in item["command"]]
    argv = shlex.split(entry["command"])
    argv.insert(1, "-I" + str(Path(entry["file"]).parent))
    argv[argv.index("-c") + 1] = str(GRAPH)
    recipes[GRAPH.name] = (entry["directory"], argv)
    print("DuckDB Release: frozen link inputs OK; rebuild", ", ".join(recipes), flush=True)
    return recipes, link


def dep_paths(depfile, cwd):
    body = depfile.read_text().replace("\\\n", " ").split(":", 1)[1]
    return {Path(os.path.normpath(Path(cwd) / name)) for name in shlex.split(body)}


def run(argv, cwd, log):
    with log.open("x") as stream:
        print(shlex.join(map(str, argv)), file=stream, flush=True)
        subprocess.run(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, check=True)


def build(out, jobs):
    recipes, link = preflight()
    before = frozen.load(PIN)
    core = frozen.core_hashes(frozen.CORE)
    delta = sorted(key for key in core.keys() | before["snapshot"].keys()
                   if core.get(key) != before["snapshot"].get(key))
    if not delta and frozen.sha(frozen.SCHEMA) == before["schema_sha256"]:
        raise ValueError("Only the old Pin baseline is present; wait for nested-inline sources")
    if any(name.endswith("CMakeLists.txt") or name.endswith(".cpp") and name not in core.keys() & before["snapshot"].keys()
           for name in delta):
        raise ValueError("Core build graph changed; do not reuse these frozen compile recipes")
    out = frozen.fresh(out)
    snapshot = out / "source"
    print(f"Building in {out}; per-step logs are in this directory", flush=True)

    def scan(name):
        cwd, command = recipes[name]
        if command[-4] != "-o" or command[-2] != "-c":
            raise ValueError(f"Unexpected compiler command: {name}")
        depfile = out / (name + ".scan.d")
        run([*command[:-4], "-M", "-MF", depfile, "-MT", name, command[-1]], cwd, out / (name + ".scan.log"))
        return {path for path in dep_paths(depfile, cwd) if frozen.ROOT in path.parents}

    with ThreadPoolExecutor(jobs) as workers:
        deps = dict(zip(recipes, workers.map(scan, recipes)))
    paths = set().union(*deps.values(), (frozen.CORE / key for key in core))
    sources = {str(path.relative_to(frozen.ROOT)): frozen.sha(path) for path in sorted(paths)}
    for name, digest in sources.items():
        dest = snapshot / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(frozen.ROOT / name, dest)
        if frozen.sha(dest) != digest:
            raise ValueError(f"Source changed during snapshot: {name}")
        dest.chmod(0o444)
    for _, command in recipes.values():
        for index, arg in enumerate(command):
            path = Path(command[index + 1] if arg == "-isystem" else arg.removeprefix("-I"))
            if (arg == "-isystem" or arg.startswith("-I")) and path.is_relative_to(frozen.ROOT) and path.is_dir():
                (snapshot / path.relative_to(frozen.ROOT)).mkdir(parents=True, exist_ok=True)

    def compile_unit(name):
        cwd, argv = recipes[name]
        argv = [arg.replace(str(frozen.ROOT), str(snapshot)) for arg in argv]
        obj, depfile = out / (name + ".o"), out / (name + ".o.d")
        argv[argv.index("-o") + 1] = str(obj)
        argv[1:1] = ["-MD", "-MF", str(depfile)]
        run(argv, cwd, out / (name + ".log"))
        used = dep_paths(depfile, cwd)
        private = {frozen.ROOT / path.relative_to(snapshot) for path in used if snapshot in path.parents}
        if any(frozen.ROOT in path.parents for path in used) or private != deps[name]:
            raise ValueError(f"{name} did not compile from exactly the scanned private project dependencies")
        return [cwd, argv]

    with ThreadPoolExecutor(jobs) as workers:
        commands = dict(zip(recipes, workers.map(compile_unit, recipes)))
    archives = {}
    for lib in sorted(set(frozen.ARCHIVES.values())):
        original, = {(APP / arg).resolve() for arg in link if Path(arg).name == lib}
        target = out / lib
        shutil.copyfile(original, target)
        members = [out / (name + ".o") for name, archive in frozen.ARCHIVES.items() if archive == lib]
        inventory = subprocess.check_output(["gcc-ar-10", "t", target], text=True).splitlines()
        if any(inventory.count(obj.name) != 1 for obj in members):
            raise ValueError(f"Unexpected archive members: {lib}")
        run(["gcc-ar-10", "rs", target, *members], out, out / (lib + ".log"))
        for obj in members:
            member = subprocess.check_output(["gcc-ar-10", "p", target, obj.name])
            if hashlib.sha256(member).hexdigest() != frozen.sha(obj):
                raise ValueError(f"{lib} member mismatch: {obj.name}")
        archives[lib] = frozen.sha(target)
    shared = [str(out / Path(arg).name) if Path(arg).name in archives else arg for arg in link]

    def link_binary(name):
        argv = shared.copy()
        index = argv.index("-o")
        if name == "graph":
            argv[index - 1] = str(out / (GRAPH.name + ".o"))
        argv[index + 1] = str(out / (name + ".pending"))
        run(argv, APP, out / (name + ".link.log"))
        return argv

    products = ("iEDA", "graph")
    with ThreadPoolExecutor(2) as workers:
        links = dict(zip(products, workers.map(link_binary, products)))
    if (any(frozen.sha(frozen.ROOT / name) != digest for name, digest in sources.items())
            or frozen.core_hashes(frozen.CORE) != core or frozen.link_inputs(link, APP) != frozen.FROZEN["duckdb"][1]):
        raise ValueError("Source or frozen link inputs changed before publication")
    for name in products:
        (out / (name + ".pending")).rename(out / name)
    record = dict(engine="duckdb", parent=frozen.git(frozen.ROOT, "rev-parse", "HEAD").decode().strip(),
                  core=frozen.git(frozen.CORE, "rev-parse", "HEAD").decode().strip(), snapshot=core,
                  core_path=str(snapshot / frozen.CORE.relative_to(frozen.ROOT)), core_changes=delta,
                  sources=sources, schema_sha256=frozen.sha(frozen.SCHEMA), writer_sha256=frozen.sha(frozen.WRITER),
                  pin_reference_sha256=before["binary_sha256"], frozen_link_inputs_sha256=frozen.FROZEN["duckdb"][1],
                  commands=commands, link_command=links["iEDA"], graph_link_command=links["graph"],
                  private_objects={name + ".o": frozen.sha(out / (name + ".o")) for name in recipes},
                  private_archives=archives, binary_sha256=frozen.sha(out / "iEDA"), graph_sha256=frozen.sha(out / "graph"))
    pending = out / "build.pending.json"
    pending.write_text(json.dumps(record, indent=2) + "\n")
    pending.rename(out / "build.json")
    for name in products:
        print(out / name, frozen.sha(out / name), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build", action="store_true", help="compile and link the ready sources")
    parser.add_argument("--out", type=Path, default=OUT, help="new private directory under /tmp")
    parser.add_argument("--jobs", type=int, choices=range(1, 6), default=4)
    args = parser.parse_args()
    if args.build:
        build(args.out, args.jobs)
    else:
        preflight()
        print(f"No compilation. Planned products: {args.out}/iEDA and {args.out}/graph")
