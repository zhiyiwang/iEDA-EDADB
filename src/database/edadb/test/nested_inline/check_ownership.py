"""Link only a test main against a published nested-inline build, then check writer ownership.

    python3 -B check_ownership.py /tmp/nested-inline-duck-v2 /tmp/ownership-new
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent))
from pin_batch.check_product import clean_env, lefs
from core_relational.build import BUILD, fresh, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--def-file", type=Path, default=Path("/tmp/ieda-core-relational.c96GGbgb/fixtures/design_fields.def"))
    parser.add_argument("--cpu", type=int, default=16)
    args = parser.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    os.nice(10)
    package, out = args.build.resolve(), fresh(args.out)
    manifest = package / "build.json"
    build = json.loads(manifest.read_bytes())
    source = HERE / "check_ownership.cpp"
    driver, obj = out / "ownership", out / "ownership.o"
    cwd, compile_cmd = build["commands"]["graph.cpp"]
    for flag, path in (("-MF", out / "ownership.d"), ("-c", source), ("-o", obj)):
        compile_cmd[compile_cmd.index(flag) + 1] = str(path)
    link = build["graph_link_command"]
    for name, digest in build["private_archives"].items():
        archive = package / name
        if str(archive) not in link or sha(archive) != digest:
            raise ValueError(f"Archive does not match published build: {archive}")
    if link[link.index("-o") - 1] != str(package / "graph.cpp.o"):
        raise ValueError("Unexpected graph main")
    link[link.index("-o") - 1] = str(obj)
    link[link.index("-o") + 1] = str(driver)
    link.append("-flto=1")
    env = clean_env()
    env.update(EDADB_DUCKDB_THREADS="1", EDADB_DUCKDB_NESTED_ROOT="iNetSD,iPinSD")
    fixture = args.def_file.resolve()
    run = [str(driver), str(fixture), *map(str, lefs())]
    result = dict(build=str(manifest), build_sha256=sha(manifest), writer_sha256=build["writer_sha256"],
                  fixture_sha256=sha(fixture), driver_source_sha256=sha(source), cpu=args.cpu)
    for step, cmd, directory in (("compile", compile_cmd, cwd), ("link", link, BUILD / "src/apps"), ("run", run, out)):
        with (out / (step + ".log")).open("x") as log:
            proc = subprocess.run(cmd, cwd=directory, env=env, stdout=log, stderr=subprocess.STDOUT)
        result[step] = dict(argv=cmd, cwd=str(directory), returncode=proc.returncode)
        (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        proc.check_returncode()
    markers = [line for line in (out / "run.log").read_text().splitlines() if line.startswith("PASS ")]
    if markers != ["PASS owned successive files", "PASS borrowed same file", "PASS borrowed memory"]:
        raise ValueError("Incomplete ownership run")
    print(*markers, sep="\n")


if __name__ == "__main__":
    main()
