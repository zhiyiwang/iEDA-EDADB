"""Scout-only product (explore-block.diff): compare physical sizes, not timing samples."""
import argparse
import json
from pathlib import Path
import resource
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from instance_window import time_pairs as bench
from build import HEADER, VARIANTS


def scout(binary, out):
    out.mkdir()
    ref = json.loads((HERE.parent / "pin_batch/results/formal/manifest.json").read_text())
    design = ref["inputs"]["filler"]
    sql = Path(ref["duck_sql"]["path"])
    bench.fingerprint(sql, ref["duck_sql"]["sha256"])
    bench.fingerprint(Path(design["path"]), design["sha256"])
    result = {"binary": bench.fingerprint(binary), "input": design, "files": []}
    for block in (262144, 131072, 65536, 32768, 16384):
        db = out / f"b{block}.db"
        env = dict(bench.environment(), INPUT_DEF=design["path"], EDADB_DB_PATH=str(db),
                   EDADB_STAGE_TIMING="0", EDADB_DUCKDB_NESTED_ROOT="iNetSD", PERF_MODE="write")
        if block != 262144:
            env["EDADB_DUCKDB_BLOCK_SIZE"] = str(block)
        log = db.with_suffix(".log")
        with log.open("x") as stream:
            subprocess.run(["taskset", "-c", "25", binary, "-script", bench.TCL], env=env, cwd=out,
                           check=True, stdout=stream, stderr=subprocess.STDOUT, timeout=180)
        bench.parse(log, "write", False)
        statement = "SELECT to_json([block_size,total_blocks,used_blocks,free_blocks]) FROM pragma_database_size()"
        layout = json.loads(subprocess.check_output([sql, db, statement], text=True))
        if layout[0] != block:
            raise ValueError(f"Unexpected physical block: {layout}")
        result["files"].append(dict(block=block, total_blocks=layout[1], used_blocks=layout[2],
                                    free_blocks=layout[3], bytes=db.stat().st_size))
        bench.save(out / "sizes.json", result)
        print(result["files"][-1], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--check-stress", action="store_true")
    args = parser.parse_args()
    binary, out = args.binary.resolve(), args.out.resolve()
    built = json.loads((binary.parent / "build.json").read_text())
    pin = json.loads((HERE.parent / "pin_batch/results/build-duckdb.json").read_text())
    bench.fingerprint(binary, built["binary_sha256"])
    if (built["snapshot"] != {**pin["snapshot"], HEADER: VARIANTS["explore-block"]}
            or built["schema_sha256"] != pin["schema_sha256"] or built["writer_sha256"] != pin["writer_sha256"]):
        raise ValueError("Expected the isolated explore-block product")
    if not args.check_stress:
        scout(binary, out)
    else:
        out.mkdir()
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        source = Path("/tmp/pin-batch-check-v1/fault-second-batch/stress.def")
        accepted = json.loads((HERE.parent / "pin_batch/results/check/manifest.json").read_text())
        bench.fingerprint(source, accepted["rollback"]["fault-second-batch"]["source"]["sha256"])
        runs = []
        for size in (32768, 65536, 131072, 262144):
            db = out / f"b{size}.db"
            log = db.with_suffix(".log")
            env = dict(bench.environment(), INPUT_DEF=str(source), EDADB_DB_PATH=str(db),
                       EDADB_DUCKDB_BLOCK_SIZE=str(size), EDADB_DUCKDB_NESTED_ROOT="iNetSD",
                       PERF_MODE="write", EDADB_STAGE_TIMING="0")
            with log.open("x") as stream:
                rc = subprocess.run(["taskset", "-c", "24", binary, "-script", bench.TCL], cwd=out, env=env,
                                    stdout=stream, stderr=subprocess.STDOUT, timeout=180).returncode
            runs.append(dict(block=size, returncode=rc, log=bench.fingerprint(log)))
        bench.save(out / "stress.json", dict(binary=bench.fingerprint(binary), input=bench.fingerprint(source),
                                             driver=bench.fingerprint(bench.TCL), probe=False, runs=runs))
