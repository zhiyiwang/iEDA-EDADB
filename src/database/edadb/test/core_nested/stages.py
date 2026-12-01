"""Independent filler diagnostic using the existing product stage timers."""
import argparse
import csv
import re
import subprocess
from pathlib import Path

from harness import BASE, FILLER, TCL, WORK, clean_env, fresh, strict


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    out = fresh(args.out)
    env = clean_env()
    env.update(WORKSPACE=str(WORK), CONFIG_DIR=str(WORK/"iEDA_config"), TCL_SCRIPT_DIR=str(WORK/"script"),
               DESIGN_TOP="gcd", INPUT_DEF=str(FILLER), NETLIST_FILE="/dev/null", SPEF_FILE="/dev/null",
               EDADB_STAGE_TIMING="1")
    with (out/"stages.tsv").open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["pair","route","command","stage","ms"])
        for pair, routes in enumerate([("rel","nested"),("nested","rel"),("rel","nested")], 1):
            for route in routes:
                label = f"{pair}-{route}"
                db = out/(label+".db")
                export = out/(label+".def")
                for phase in ("write","read"):
                    settings = dict(env, EDADB_DB_PATH=str(db), PERF_MODE=phase, OUTPUT_DEF=str(export))
                    if route=="nested" and phase=="write":
                        settings["EDADB_DUCKDB_NESTED_ROOT"] = "iNetSD"
                    (db if phase=="read" else FILLER).read_bytes()
                    log = out/(label+"-"+phase+".log")
                    with log.open("x") as dest:
                        subprocess.run(["taskset","-c","2",binary,"-script",TCL], cwd=out,
                                       env=settings, stdout=dest, stderr=subprocess.STDOUT, check=True, timeout=600)
                    text = log.read_text()
                    if text.splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") != 1:
                        raise ValueError(log)
                    details = dict(re.findall(r"^EDADB_DETAIL\t"+phase+r"\t([^\t]+)\tns\t(\d+)\t1$", text, re.M))
                    required = {"adapter.root.Net", "adapter.root.Instance"}
                    if phase=="write":
                        required.update(("schema.commit","adapter.transaction.commit"))
                    if not required.issubset(details):
                        raise ValueError(f"Missing stage evidence: {log}, {details.keys()}")
                    if phase=="read":
                        strict(export, BASE["canonical_sha256"])
                    writer.writerows((pair,route,phase,key,int(value)/1e6) for key,value in details.items())
                    stream.flush()
                print(f"diagnostic {label} passed", flush=True)


if __name__=="__main__":
    main()
