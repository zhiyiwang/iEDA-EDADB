"""Relink private Net-window products from the accepted Instance-window link commands.

    python3 build.py both                 # one read-only snapshot, both backends
    python3 build.py duckdb /tmp/other    # optional fresh single-engine build
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from core_relational.build import ARCHIVES, BUILD, CORE, ROOT, fresh, git, sha

HISTORY = HERE.parent / "instance_window/results"
WRITER = ROOT / "src/database/manager/builder/def_builder/def_write_edadb.cpp"
SCHEMA = ROOT / "src/database/edadb/idb/edadb_idb_schema.h"
ENGINES = {"duckdb": "duck", "sqlite": "sqlite"}
FINAL_CORE = {
    "include/edadb.h": "080c400fda8b6782355fff6d03253de2009eade5e376920aedc3daff26646b13",
    "include/edadb/backend/duckdb/DbNestedWrite.h": "176ee043d97fe5240ebddc59376191b4e5e3d60746c4defee812f5002d52af12",
    "include/edadb/backend/duckdb/DbTableOpInsert4Duckdb.h": "2045547574e3b67ae9360a5091049504606a4de115b6e0b73857ff88e57ece53",
}
FINAL_WRITER = "fdd5b9407fb73b31a0ec6d1944b52ec4a8ed6c4d8c847dd26864da335b2133c1"
FROZEN = {
    "duckdb": ("d52c2f276a44de1a9bf75a8d24cee805b4d2bfe89ffc1b21c0f546369dc7f011",
               "954bd635c194ada987652ded0f7c386b18df5105139fb6d8d098bb054a85771d"),
    "sqlite": ("a01cafa2a861677d96f349b5a8f85870c4b6a0fbc715a83f8dcb1185416e8a49",
               "cba39956a023d2cebbebfd191b1ec63672ee46dccc14a5d5311d0d1de614fa7d"),
}


def product_dir(engine, reference=False):
    prefix, version = ("instance", 1) if reference else ("net", 2)
    return Path(f"/tmp/{prefix}-window-{ENGINES[engine]}-v{version}")


def load(path):
    return json.loads(path.read_text())


def accepted(engine):
    folder = product_dir(engine, reference=True)
    record = load(HISTORY / f"build-{engine}.json")
    check = load(HISTORY / f"{engine}-check.json")
    if engine == "duckdb":
        if check["status"] != "PASS":
            raise ValueError("Missing accepted DuckDB control")
        digest = check["identity"]["candidate"]["sha256"]
    else:
        digest = check["candidate"]
    if (record != load(folder / "build.json") or record["engine"] != engine
            or record["binary_sha256"] != digest or sha(folder / "iEDA") != digest):
        raise ValueError(f"Unexpected {engine} control: {folder}")
    return record


def core_hashes(folder):
    return {str(path.relative_to(folder)): sha(path) for tree in ("include", "src")
            for path in (folder / tree).rglob("*") if path.is_file()}


def snapshot():
    previous = load(HERE.parent / "core_nested/results/build.json")["snapshot"]
    hashes = core_hashes(CORE)
    changed = {name for name in hashes.keys() | previous.keys() if hashes.get(name) != previous.get(name)}
    if {name: hashes.get(name) for name in changed} != FINAL_CORE:
        raise ValueError(f"Unexpected core delta from accepted control: {sorted(changed)}")
    control = load(HISTORY / "build-duckdb.json")
    old = git(ROOT, "show", f"{control['parent']}:{WRITER.relative_to(ROOT)}")
    pattern = rb"^int32_t DefWriteEdadb::writeIdbNet\(void\) \{.*?^\}"
    old_net, = re.findall(pattern, old, re.M | re.S)
    writer = WRITER.read_bytes()
    restored, count = re.subn(pattern, lambda _: old_net, writer, flags=re.M | re.S)
    if (count != 1 or hashlib.sha256(writer).hexdigest() != FINAL_WRITER
            or hashlib.sha256(restored).hexdigest() != control["writer_sha256"]
            or sha(SCHEMA) != control["schema_sha256"]):
        raise ValueError("Expected only writeIdbNet to change in the writer, and no schema change")
    folder = Path(tempfile.mkdtemp(prefix="net-window-source-", dir="/tmp"))
    for tree in ("include", "src"):
        shutil.copytree(CORE / tree, folder / tree)
    (folder / WRITER.name).write_bytes(writer)
    if core_hashes(folder) != hashes:
        raise ValueError("Core changed during snapshot")
    for path in folder.rglob("*"):
        path.chmod(0o555 if path.is_dir() else 0o444)
    folder.chmod(0o555)
    return folder, hashes


def units(build, engine):
    database = build / "compile_commands.json"
    if sha(database) != FROZEN[engine][0]:
        raise ValueError(f"Compile database changed: {database}")
    needle = (str(CORE) + "/").encode()
    test_root = build / CORE.relative_to(ROOT) / "test"
    deps = {path.with_suffix("") for path in build.rglob("*.o.d")
            if test_root not in path.parents and needle in path.read_bytes()}
    result = {}
    for entry in load(database):
        source = Path(entry["file"])
        if source.name not in ARCHIVES:
            continue
        argv = shlex.split(entry["command"])
        obj = Path(entry["directory"]) / argv[argv.index("-o") + 1]
        if source.name in result or obj not in deps or "-O3" not in argv or (
                "-DEDADB_BACKEND_DUCKDB=1" in argv) != (engine == "duckdb"):
            raise ValueError(f"Unexpected production compile recipe: {obj}")
        deps.remove(obj)
        result[source.name] = (entry["directory"], argv)
    if deps or result.keys() != ARCHIVES.keys():
        raise ValueError(f"Review production TU closure: {deps}, {result.keys()}")
    return result


def link_inputs(argv, cwd):
    output = argv.index("-o") + 1
    paths = sorted({(cwd / arg).resolve() for index, arg in enumerate(argv)
                    if index != output and not arg.startswith("-")})
    return hashlib.sha256("".join(f"{sha(path)}  {path}\n" for path in paths).encode()).hexdigest()


def build_product(engine, out, source, hashes, jobs):
    control = accepted(engine)
    build = BUILD if engine == "duckdb" else ROOT / "build-release"
    cwd = build / "src/apps"
    link = control["link_command"].copy()
    if link_inputs(link, cwd) != FROZEN[engine][1]:
        raise ValueError(f"{engine}: frozen link inputs changed")
    recipes = units(build, engine)
    out = fresh(out)
    print(f"{engine}: compiling {', '.join(recipes)}, log: {out / 'build.log'}", flush=True)
    with (out / "build.log").open("x", buffering=1) as log:
        def run(argv, directory):
            print(shlex.join(map(str, argv)), file=log, flush=True)
            subprocess.run(argv, cwd=directory, stdout=log, stderr=subprocess.STDOUT, check=True)

        def compile_unit(name):
            directory, recipe = recipes[name]
            argv = [arg.replace(str(CORE) + "/", str(source) + "/") for arg in recipe]
            if name == WRITER.name:
                argv[argv.index("-c") + 1] = str(source / name)
                argv[1:1] = ["-iquote", str(WRITER.parent)]
            argv[argv.index("-o") + 1] = str(out / (name + ".o"))
            run(argv, directory)
            return [directory, argv]

        with ThreadPoolExecutor(jobs) as pool:
            commands = dict(zip(recipes, pool.map(compile_unit, recipes)))
        for archive in sorted(set(ARCHIVES.values())):
            original, = {(cwd / arg).resolve() for arg in link if Path(arg).name == archive}
            target = out / archive
            shutil.copyfile(original, target)
            members = [out / (name + ".o") for name, lib in ARCHIVES.items() if lib == archive]
            run(["gcc-ar-10", "rs", target, *members], out)
            for obj in members:
                member = subprocess.check_output(["gcc-ar-10", "p", target, obj.name])
                if hashlib.sha256(member).hexdigest() != sha(obj):
                    raise ValueError(f"Archive member mismatch: {obj.name}")
            link = [str(target) if Path(arg).name == archive else arg for arg in link]
        link[link.index("-o") + 1] = str(out / "iEDA.pending")
        run(link, cwd)
    if core_hashes(source) != hashes or sha(source / WRITER.name) != FINAL_WRITER:
        raise ValueError("Read-only source no longer matches the final snapshot")
    (out / "iEDA.pending").rename(out / "iEDA")
    manifest = dict(engine=engine, parent=git(ROOT, "rev-parse", "HEAD").decode().strip(),
                    core=git(CORE, "rev-parse", "HEAD").decode().strip(), core_path=str(source),
                    snapshot=hashes, core_changes=sorted(FINAL_CORE), writer_sha256=sha(source / WRITER.name),
                    schema_sha256=sha(SCHEMA), reference_sha256=control["binary_sha256"],
                    frozen_link_inputs_sha256=FROZEN[engine][1], commands=commands, link_command=link,
                    private_objects={name + ".o": sha(out / (name + ".o")) for name in recipes},
                    private_archives={name: sha(out / name) for name in set(ARCHIVES.values())},
                    binary_sha256=sha(out / "iEDA"))
    pending = out / "build.pending.json"
    pending.write_text(json.dumps(manifest, indent=2) + "\n")
    pending.rename(out / "build.json")
    print(f"{engine}: {out / 'iEDA'} {manifest['binary_sha256']}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("engine", choices=(*ENGINES, "both"))
    parser.add_argument("out", nargs="?", type=Path, help="new directory under /tmp (single engine only)")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4, help="compile jobs per engine")
    args = parser.parse_args()
    if args.out and args.engine == "both":
        parser.error("both uses separate default output directories")
    engines = list(ENGINES) if args.engine == "both" else [args.engine]
    outputs = [args.out or product_dir(engine) for engine in engines]
    if any(out.exists() for out in outputs):
        parser.error(f"refusing existing output: {outputs}")
    source, hashes = snapshot()
    print(f"Read-only ready source: {source}", flush=True)
    with ThreadPoolExecutor(len(engines)) as pool:
        tasks = [pool.submit(build_product, engine, out, source, hashes, args.jobs)
                 for engine, out in zip(engines, outputs)]
        for task in tasks:
            task.result()


if __name__ == "__main__":
    main()
