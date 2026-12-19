"""Untimed release gate: two real iEDA backends, strict DEF round trips and DuckDB rollback/retry."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess

from compare_family import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sqlite", "duckdb", "duck-sql", "fixtures", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--net-insertion", action="store_true", help="use insertion-order Net cursors on DuckDB reads")
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    root = here.parents[4]
    design = root / "scripts/design/sky130_gcd"
    driver = root / "scripts/edadb/performance/benchmark.tcl"
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("IEDA_", "EDADB_", "NET_WRITE_")) and key != "LD_PRELOAD"}
    env.update(WORKSPACE=str(design), CONFIG_DIR=str(design / "iEDA_config"),
               DESIGN_TCL_SCRIPT_DIR=str(design / "script"), TCL_SCRIPT_DIR=str(design / "script"),
               DESIGN_TOP="gcd", FOUNDRY_DIR=str(root / "scripts/foundry/sky130"),
               SDC_FILE="/dev/null", NETLIST_FILE="/dev/null", SPEF_FILE="/dev/null",
               IEDA_EDADB_READ_MODE="ordered", EDADB_BENCH_DUCKDB_THREADS="1", EDADB_STAGE_TIMING="0")
    bins = {name: getattr(args, name).resolve(strict=True) for name in ("sqlite", "duckdb")}
    out = args.out.resolve()
    out.mkdir()

    def product(engine, phase, source, db, output, label, *, reject=False, retry=None):
        settings = dict(env, INPUT_DEF=str(source), OUTPUT_DEF=str(output), EDADB_DB_PATH=str(db), PERF_MODE=phase)
        if args.net_insertion and engine == "duckdb" and phase == "read":
            settings["IEDA_EDADB_NET_INSERTION_SCAN"] = "1"
        script = driver
        if retry is not None:
            script = here / "failure_retry.tcl"
            settings.update(POPULATED_DB=str(db), RETRY_DB=str(retry))
        log = db.parent / (label + ".log")
        with log.open("x") as stream:
            proc = subprocess.run([bins[engine], "-script", script], cwd=db.parent, env=settings,
                                  stdout=stream, stderr=subprocess.STDOUT, timeout=600)
        content = log.read_text(errors="replace")
        if reject:
            ok = proc.returncode > 0 and "duplicate key" in content.lower() and "while executing" in content
        elif retry is not None:
            ok = (proc.returncode == 0 and "EDADB_RETRY_OK" in content.splitlines()
                  and "DuckDB output requires a new database path:" in content)
        else:
            expected = ["native_def_read", "native_def_write"] if phase == "native" else ["edadb_" + phase]
            ok = proc.returncode == 0 and re.findall(r"^EDADB_PERF\t(\w+)\t\d+$", content, re.M) == expected
        if not ok:
            raise RuntimeError(f"{engine} {phase} failed its check: {log}")

    def verify_case(name):
        folder = out / name
        folder.mkdir()
        source = (args.fixtures / (name + ".def")).resolve(strict=True)
        native = folder / "native.def"
        product("sqlite", "native", source, folder / "unused", native, "native")
        expected = digest(native)
        hashes = {}
        for engine in bins:
            db, exported = folder / (engine + ".db"), folder / (engine + ".def")
            for phase in ("write", "read"):
                product(engine, phase, source, db, exported, engine + "-" + phase)
            hashes[engine] = digest(exported)
            if hashes[engine] != expected:
                raise ValueError(f"{name}: {engine} differs from native DEF")
        return name, dict(input=digest(source), native=expected, **hashes)

    cases = [case["case"] for case in json.loads((here.parent / "acceptance/regression.json").read_text())["results"]]
    if len(set(cases)) != 15 or len(cases) != 15:
        raise ValueError("Expected the 15 DEF regression cases")
    with ThreadPoolExecutor(args.jobs) as pool:
        results = dict(pool.map(verify_case, cases))
    filler = design / "result/iPL_filler_result.def"
    original = filler.read_text()
    first = re.search(r"^COMPONENTS 2604 ;\n(\s*- .*?;)", original, re.M | re.S)
    if not first or original.count("END COMPONENTS") != 1:
        raise ValueError("Review the duplicate Instance fixture")
    invalid = out / "duplicate.def"
    invalid.write_text(original.replace("COMPONENTS 2604 ;", "COMPONENTS 2605 ;").replace(
        "END COMPONENTS", first[1] + "\nEND COMPONENTS"))
    db = out / "rejected.db"
    product("duckdb", "write", invalid, db, out / "unused", "reject", reject=True)
    sql = args.duck_sql.resolve(strict=True)
    def query(statement):
        path = str(db).replace("'", "''")
        return subprocess.check_output([sql, ":memory:", f"ATTACH '{path}' AS target (READ_ONLY); " + statement],
                                       text=True).splitlines()
    names = query("SELECT table_name FROM duckdb_tables() WHERE database_name='target'")
    if len(names) != 41:
        raise ValueError("Rollback must retain all 41 schema tables")
    counts = query(" UNION ALL ".join('SELECT count(*) FROM target.main."' + name.replace('"', '""') + '"'
                                      for name in names))
    if counts != ["0"] * 41:
        raise ValueError("Failed transaction left design rows")
    populated, retry = out / "populated.db", out / "retry.db"
    product("duckdb", "write", filler, populated, out / "unused", "populate")
    product("duckdb", "write", filler, populated, out / "unused", "retry", retry=retry)
    product("sqlite", "native", filler, out / "unused", out / "gold.def", "gold")
    product("duckdb", "read", filler, retry, out / "retry.def", "reopen")
    if digest(out / "gold.def") != digest(out / "retry.def"):
        raise ValueError("Same-process retry does not reproduce the native DEF")
    report = dict(binaries={name: digest(binary) for name, binary in bins.items()}, cases=results,
                  net_insertion=args.net_insertion,
                  rollback_empty_tables=len(names), retry_def_sha256=digest(out / "retry.def"))
    (out / "verified.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PASS: 15/15 strict DEF for each backend; DuckDB rollback and retry verified")


if __name__ == "__main__":
    main()
