"""Replay the accepted five Release recipes from fixed private sources, never the live headers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nested_inline.build import APP, dep_paths, frozen, run

BASE = Path("/tmp/all-nested-snapshot-v1")
BUILD_SHA = "2b0625afc85c90e7a642fa81bc09e237c19a023c8e3bfdc5a42df2328d1d792c"
CONTROL = "f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0"
PATCH = HERE / "fetch_once.diff"
CORE = Path("src/database/edadb/core")
HEADERS = {str(CORE / "include/edadb/backend/duckdb" / name)
           for name in ("DbStatement4Duckdb.h", "DbTableOpSelect4Duckdb.h")}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def build(out):
    sha = frozen.sha
    require(sha(BASE / "build.json") == BUILD_SHA and sha(BASE / "iEDA") == CONTROL, "wrong baseline")
    record = frozen.load(BASE / "build.json")
    link = frozen.accepted("duckdb")["link_command"]
    def check_link():
        require(frozen.link_inputs(link, APP) == record["frozen_link_inputs_sha256"], "link inputs changed")
    check_link()
    out = frozen.fresh(out)
    source = out / "source"
    shutil.copytree(BASE / "source", source)
    def hashes():
        return {str(path.relative_to(source)): sha(path) for path in source.rglob("*") if path.is_file()}
    require(hashes() == record["sources"], "incomplete or modified accepted snapshot")
    for key in HEADERS:
        (source / key).chmod(0o644)
    run(["patch", "--batch", "--fuzz=0", "-p1", "-i", PATCH], source / CORE, out / "patch.log")
    for key in HEADERS:
        (source / key).chmod(0o444)
    candidate = hashes()
    delta = {key: value for key, value in candidate.items() if record["sources"].get(key) != value}
    require(delta.keys() == HEADERS and candidate.keys() == record["sources"].keys(), "unexpected source delta")
    def private(argv):
        return [arg.replace(str(BASE) + "/", str(out) + "/") for arg in argv]
    def link_recipe(key):
        return ["-flto=3" if arg == "-flto=auto" else arg for arg in private(record[key])]
    def compile_unit(name):
        cwd, recipe = record["commands"][name]
        argv = private(recipe)
        run(argv, cwd, out / (name + ".log"))
        deps = name + ".o.d"
        expected = {Path(private([str(path)])[0]) for path in dep_paths(BASE / deps, cwd)}
        require(dep_paths(out / deps, cwd) == expected, "changed dependencies: " + name)
        return cwd, argv
    print(f"Compiling private Release in {out}, CPUs {sorted(os.sched_getaffinity(0))}", flush=True)
    with ThreadPoolExecutor(2) as pool:
        commands = dict(zip(record["commands"], pool.map(compile_unit, record["commands"])))
    for name, digest in record["private_archives"].items():
        archive = out / name
        shutil.copyfile(BASE / name, archive)
        require(sha(archive) == digest, "wrong baseline archive")
        members = [out / (unit + ".o") for unit, lib in frozen.ARCHIVES.items() if lib == name]
        run(["gcc-ar-10", "rs", archive, *members], out, out / (name + ".log"))
        for member in members:
            data = subprocess.check_output(["gcc-ar-10", "p", archive, member.name])
            require(hashlib.sha256(data).hexdigest() == sha(member), "wrong archive member")
    for product, key in (("iEDA", "link_command"), ("graph", "graph_link_command")):
        argv = link_recipe(key)
        run(argv, APP, out / (product + ".link.log"))
        (out / (product + ".pending")).rename(out / product)
    check_link()
    require(candidate == hashes(), "snapshot changed while building")
    manifest = dict(control=CONTROL, control_build=BUILD_SHA, patch=sha(PATCH), delta=delta,
                    commands=commands, frozen_link_inputs=record["frozen_link_inputs_sha256"],
                    links={key: link_recipe(key) for key in ("link_command", "graph_link_command")},
                    binary=sha(out / "iEDA"), graph=sha(out / "graph"))
    (out / "build.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Ready: {manifest['binary']}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    build(parser.parse_args().out)
