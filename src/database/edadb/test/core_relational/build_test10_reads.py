"""Build missing test10 readers in disposable snapshots; never switch the working tree."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import tempfile

from build_sb12_probe import DATABASE, HERE, build
from summarize_superblue12 import digest, require

STEPS = HERE / "results/relational-read"
CORE = Path("src/database/edadb/core/include")


def variants(work):
    current = work / "snapshot"
    for folder in ("edadb/core/include", "edadb/idb", "manager/builder/def_builder"):
        shutil.copytree(DATABASE / folder, current / "src/database" / folder)

    def replay(group, stage, reverse=False):
        directory = current / CORE if group == "steps" else current
        patch = STEPS / group / (stage + ".diff")
        subprocess.run(["git", "apply", "--unidiff-zero", *(["-R"] if reverse else []), str(patch)],
                       cwd=directory, check=True)

    def save(stage):
        shutil.copytree(current / "src/database", work / stage)

    replay("p9-p13", "p12", True)
    save("p10")
    replay("p9-p13", "p10", True)
    save("p9")
    for stage in ("p11", "p13"):
        replay("p9-p13", stage)
        save(stage)
        replay("p9-p13", stage, True)
    replay("p9-p13", "p9", True)
    with (STEPS / "p6-p8/versions.tsv").open() as stream:
        versions = {row["stage"]: row for row in csv.DictReader(stream, delimiter="\t") if row["backend"] == "sqlite"}
    for stage, previous in (("p8", "p7"), ("p73", "p72"), ("p72", "p71"), ("p71", "p6"), ("p6", "before")):
        replay("p6-p8", stage, True)
        if previous in ("p71", "p72"):
            save(previous)
            for name, checksum in versions[previous].items():
                if name.endswith((".h", ".cpp")):
                    source, = (work / previous).rglob(name)
                    require(digest(source) == checksum, f"{previous} mismatch: {name}")
    replay("steps", "p3", True)
    save("p2")
    replay("steps", "p3")
    for stage in ("p4", "p5", "p5b"):
        replay("steps", stage)
        save(stage)
        replay("steps", stage, True)
    with (STEPS / "versions.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if row["stage"] in ("p2", "p4", "p5", "p5b"):
                for name in ("DbTableOpSelect4Duckdb.h", "DbStatement4Duckdb.h"):
                    source, = (work / row["stage"]).rglob(name)
                    require(digest(source) == row[name + "_sha256"], str(source))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sqlite", type=Path)
    parser.add_argument("duckdb", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    base = args.output.resolve()
    base.mkdir()
    work = Path(tempfile.mkdtemp(prefix="versions-", dir="/tmp"))
    print("snapshots:", work, flush=True)
    variants(work)

    def compile_stage(task):
        backend, stage = task
        source = work / stage
        out = base / (backend + "-" + stage)
        print("building", out.name, flush=True)
        build(getattr(args, backend).resolve(), out, release_include=source / "edadb/core/include",
              adapter_root=source)
        dependencies = (out / "def_read_edadb.cpp.d").read_text()
        for file in (source / "edadb/idb/shadow/shadow_idb_net.h", out / "include/edadb/DbChildReadTraversal.h"):
            require(str(file) in dependencies, f"wrong build inputs: {out.name} {file}")
        print("built", out.name, digest(out / "iEDA"), flush=True)

    tasks = [(backend, stage) for stage in ("p9", "p10", "p11", "p13") for backend in ("sqlite", "duckdb")]
    tasks += [("sqlite", stage) for stage in ("p71", "p72")]
    tasks += [("duckdb", stage) for stage in ("p2", "p4", "p5", "p5b")]
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(compile_stage, tasks))


if __name__ == "__main__":
    main()
