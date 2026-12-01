"""Build only the core-dependent production units. Never run make in the baseline tree."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
CORE = ROOT / "src/database/edadb/core"
BUILD = Path("/tmp/edadb-sky130-duckdb-20261117/build")
MILESTONE = "03b43ee471467e8318510500d980721cddb8596b"
ARCHIVES = {"edadb.cpp": "libedadb.a", "edadb_idb_init.cpp": "libdb_edadb.a",
            "def_read_edadb.cpp": "libdef_builder.a", "def_write_edadb.cpp": "libdef_builder.a"}


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            digest.update(block)
    return digest.hexdigest()


def fresh(path):
    path = path.resolve()
    if Path("/tmp") not in path.parents:
        raise ValueError("Use a new output directory under /tmp")
    path.mkdir()
    return path


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", type=Path, default=CORE)
    parser.add_argument("--out", type=Path, help="omit for read-only preflight")
    parser.add_argument("--resume-link", action="store_true", help="reuse the private TUs from an interrupted link")
    parser.add_argument("--lto-jobs", type=int, choices=range(1,17), default=1)
    parser.add_argument("--jobs", type=int, choices=range(1,5), default=1)
    args = parser.parse_args()
    source = args.core.resolve()
    entries = json.loads((BUILD / "compile_commands.json").read_text())
    deps = {path.name.removesuffix(".o.d") for path in BUILD.rglob("*.o.d")
            if (str(CORE) + "/").encode() in path.read_bytes()}
    units = [entry for entry in entries if Path(entry["file"]).name in ARCHIVES]
    if deps != ARCHIVES.keys() or len(units) != len(deps):
        raise ValueError(f"Review the dependency closure before reusing this build: {deps}")
    for name in ("def_read_edadb.cpp", "def_write_edadb.cpp"):
        path = Path(next(entry["file"] for entry in units if Path(entry["file"]).name == name))
        if path.read_bytes() != git(ROOT, "show", f"HEAD:{path.relative_to(ROOT)}"):
            raise ValueError(f"Production adapter is not HEAD: {path}")
    shape = ["CMakeLists.txt", *(str(path.relative_to(source)) for path in (source/"src").rglob("*") if path.is_file())]
    base_shape = git(CORE, "ls-tree", "-r", "--name-only", MILESTONE, "CMakeLists.txt", "src").decode().splitlines()
    if sorted(shape) != sorted(base_shape) or any((source/name).read_bytes() != git(CORE, "show", f"{MILESTONE}:{name}")
            for name in shape if name.endswith("CMakeLists.txt")):
        raise ValueError("Build inputs/flags changed; review the core build graph first")
    app = BUILD / "src/apps"
    link_file = app / "CMakeFiles/iEDA.dir/link.txt"
    inputs = [link_file, *(BUILD / "lib" / name for name in sorted(set(ARCHIVES.values())))]
    fingerprints = {path.name: sha(path) for path in inputs}
    if fingerprints != json.loads((HERE/"cache.json").read_text()):
        raise ValueError("Frozen link recipe or archives changed")
    print("Core dependency closure:", ", ".join(sorted(deps)), flush=True)
    if args.out is None:
        return
    out = args.out.resolve() if args.resume_link else fresh(args.out)
    if Path("/tmp") not in out.parents or (out/"build.json").exists():
        raise ValueError("Not an unpublished private build")
    linkdir = out/f"link-{args.lto_jobs}"
    linkdir.mkdir()
    env = dict(os.environ, TMPDIR=str(linkdir))
    snapshot = out / "core"
    for tree in ("include", "src"):
        if not args.resume_link:
            shutil.copytree(source/tree, snapshot/tree)
        elif {path.relative_to(source):sha(path) for path in (source/tree).rglob("*") if path.is_file()} != {
                path.relative_to(snapshot):sha(path) for path in (snapshot/tree).rglob("*") if path.is_file()}:
            raise ValueError(f"Ready source changed since compilation: {tree}")
    manifest = dict(core_path=str(source), core_head=git(source, "rev-parse", "HEAD").decode().strip(),
                    core_status=git(source, "status", "--short").decode(), cache=fingerprints,
                    ieda_head=git(ROOT, "rev-parse", "HEAD").decode().strip(),
                    idb_schema_sha256=sha(ROOT / "src/database/edadb/idb/edadb_idb_schema.h"),
                    snapshot={str(path.relative_to(snapshot)):sha(path) for path in snapshot.rglob("*") if path.is_file()},
                    commands=[])
    def execute(command, cwd, reuse=False):
        manifest["commands"].append([str(cwd), shlex.join([str(arg) for arg in command])])
        if not reuse:
            subprocess.run(command, cwd=cwd, env=env, check=True)
    def compile_unit(entry):
        name = Path(entry["file"]).name
        command = [arg.replace(str(CORE)+"/", str(snapshot)+"/") for arg in shlex.split(entry["command"])]
        if "-DEDADB_BACKEND_DUCKDB=1" not in command or "-O3" not in command:
            raise ValueError(f"Not DuckDB Release: {name}")
        command[command.index("-o")+1] = str(out / (name+".o"))
        execute(command, entry["directory"],args.resume_link)
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(compile_unit,units))
    for name in set(ARCHIVES.values()):
        objects = [out/(src+".o") for src,lib in ARCHIVES.items() if lib==name]
        if not args.resume_link:
            shutil.copyfile(BUILD/"lib"/name, out/name)
        execute(["gcc-ar-10", "rs", out/name, *objects], out,args.resume_link)
        for obj in objects:
            member = subprocess.check_output(["gcc-ar-10","p",out/name,obj.name])
            if hashlib.sha256(member).hexdigest()!=sha(obj):
                raise ValueError(f"Mismatched member: {obj}")
    link = shlex.split(link_file.read_text())
    if not set(ARCHIVES.values()) <= {Path(arg).name for arg in link}:
        raise ValueError("Archive missing in link recipe")
    link = [str(out/Path(arg).name) if Path(arg).name in ARCHIVES.values() else arg for arg in link]
    link[link.index("-o")+1] = str(linkdir/"iEDA")
    execute([*link, f"-flto={args.lto_jobs}"], app)
    (linkdir/"iEDA").replace(out/"iEDA")
    manifest["resumed_link"] = args.resume_link
    manifest["private_objects"] = {obj.name:sha(obj) for obj in out.glob("*.cpp.o")}
    manifest["private_archives"] = {name:sha(out/name) for name in set(ARCHIVES.values())}
    manifest["binary_sha256"] = sha(out/"iEDA")
    pending = out/"build.pending.json"
    pending.write_text(json.dumps(manifest, indent=2)+"\n")
    pending.rename(out/"build.json")


if __name__ == "__main__":
    main()
