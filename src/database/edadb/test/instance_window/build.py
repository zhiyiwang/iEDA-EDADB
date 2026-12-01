"""Relink a private Release iEDA, replacing only the Instance writer's object file."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"core_relational"))
from build import BUILD, CORE, ROOT, fresh, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=("duckdb","sqlite"))
    parser.add_argument("out", type=Path)
    parser.add_argument("--reference", type=Path, default=Path("/tmp/ieda-core-nested-v2"))
    args = parser.parse_args()
    out = fresh(args.out)
    writer = ROOT/"src/database/manager/builder/def_builder/def_write_edadb.cpp"
    archive = "libdef_builder.a"
    duck = args.engine=="duckdb"
    build = BUILD if duck else ROOT/"build-release"
    cached = args.reference.resolve()
    reference = cached/"iEDA" if duck else ROOT/"bin-release/iEDA"
    expected = json.loads((HERE.parent/"core_nested/results/manifest.json").read_text())["identity"]["binaries"]
    if sha(reference) != expected["nested" if duck else "sqlite"]["sha256"]:
        raise ValueError("reference binary differs from verified batch")
    entry, = [item for item in json.loads((build/"compile_commands.json").read_text()) if Path(item["file"])==writer]
    command = shlex.split(entry["command"])
    recipe = build/"src/apps/CMakeFiles/iEDA.dir/link.txt"
    link = shlex.split(recipe.read_text())
    original = build/"lib"/archive
    if duck:
        base = json.loads((cached/"build.json").read_text())
        if base["cache"]["link.txt"]!=sha(recipe) or sha(ROOT/"src/database/edadb/idb/edadb_idb_schema.h")!=base["idb_schema_sha256"]:
            raise ValueError("link inputs or mappings changed")
        for name, digest in base["snapshot"].items():
            if sha(CORE/name)!=digest or sha(cached/"core"/name)!=digest:
                raise ValueError(f"core changed: {name}")
        for name,digest in base["private_archives"].items():
            if sha(cached/name)!=digest:
                raise ValueError(f"reference archive changed: {name}")
        original = cached/archive
        link = [str(cached/Path(arg).name) if Path(arg).name in base["private_archives"] else arg for arg in link]
        command = [arg.replace(str(CORE)+"/", str(cached/"core")+"/") for arg in command]
    if ("-DEDADB_BACKEND_DUCKDB=1" in command)!=duck or "-O3" not in command:
        raise ValueError("unexpected backend or build type")
    obj = out/"def_write_edadb.cpp.o"
    command[command.index("-o")+1] = str(obj)
    subprocess.run(command, cwd=entry["directory"], check=True)
    shutil.copyfile(original,out/archive)
    subprocess.run(["gcc-ar-10","rs",out/archive,obj],check=True)
    member = subprocess.check_output(["gcc-ar-10","p",out/archive,obj.name])
    if hashlib.sha256(member).hexdigest()!=sha(obj):
        raise ValueError("writer object not replaced")
    index, = [idx for idx,arg in enumerate(link) if Path(arg).name==archive]
    link[index] = str(out/archive)
    link[link.index("-o")+1] = str(out/"iEDA")
    link.append("-flto=12")
    subprocess.run(link,cwd=recipe.parent.parent.parent,check=True)
    manifest = dict(engine=args.engine, parent=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
                    core=subprocess.check_output(["git","rev-parse","HEAD"],cwd=CORE,text=True).strip(),
                    writer_sha256=sha(writer), object_sha256=sha(obj), schema_sha256=sha(ROOT/"src/database/edadb/idb/edadb_idb_schema.h"),
                    reference_sha256=sha(reference), binary_sha256=sha(out/"iEDA"), reference_archive_sha256=sha(original),
                    archive_sha256=sha(out/archive), build_command=command, link_command=link)
    (out/"build.json").write_text(json.dumps(manifest,indent=2)+"\n")


if __name__=="__main__":
    main()
