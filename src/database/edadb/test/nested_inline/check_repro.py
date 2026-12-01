"""Isolate a failed product writer with the same build, private files and no LD_PRELOAD."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
from check import NET_PIN, PREVIOUS, PREVIOUS_SHA, check_env, empty_port_source, pin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--case", default="design_fields")
    parser.add_argument("--candidate", type=Path, default=Path("/tmp/nested-inline-duck-v1/iEDA"))
    parser.add_argument("--stack", action="store_true")
    parser.add_argument("--graph-seed", action="store_true", help="seed the empty-Port/multi-rect graph fixture instead of running Tcl")
    args = parser.parse_args()
    folder, binary = args.out.resolve(), args.candidate.resolve()
    pin.require(Path("/tmp") in folder.parents,"Use fresh /tmp output")
    folder.mkdir()
    pin.fingerprint(PREVIOUS,PREVIOUS_SHA)
    reference = json.loads(PREVIOUS.read_bytes())["cases"]["default_ipl" if args.graph_seed else args.case]
    release = json.loads((binary.parent/"build.json").read_bytes())
    report = dict(candidate=pin.fingerprint(binary,release["binary_sha256"]),source=pin.locked(reference["source"]),
                  debugger=args.stack,session_threads=1,session_threads_setting="post-open",runs={})
    if args.graph_seed:
        source = folder/"empty-ports.def"
        empty_port_source(Path(report["source"]["path"]),source)
        report["source"] = pin.fingerprint(source)
        binary = binary.parent/"graph"
        report["graph"] = pin.fingerprint(binary,release["graph_sha256"])
    for label,selector in (("net-only",pin.NET),("net-pin",NET_PIN)):
        out = folder/label
        out.mkdir()
        db = out/"candidate.db"
        env = check_env()
        pin.require("LD_PRELOAD" not in env,"Unexpected probe")
        env.update(INPUT_DEF=report["source"]["path"],OUTPUT_DEF=str(out/"unused.def"),EDADB_DB_PATH=str(db),
                   PB_MODE="write",EDADB_DUCKDB_NESTED_ROOT=selector)
        command = ["taskset","-c",str(min(os.sched_getaffinity(0)))]
        if args.stack:
            command.extend(["gdb","-q","-nx","-batch","-ex","set disable-randomization off","-ex",
                            "set print thread-events off","-ex","run","-ex","bt 45","--args"])
        if args.graph_seed:
            env.update(PATHS_MULTI_RECT="1",PATHS_SEED_DB=str(db))
            command.extend([binary,"native",report["source"]["path"],out/"graph.def",*pin.lefs()])
        else:
            command.extend([binary,"-script",pin.HERE/"check.tcl"])
        log = out/"write.log"
        with log.open("x") as stream:
            code = subprocess.run(command,cwd=out,env=env,
                                  stdout=stream,stderr=subprocess.STDOUT,timeout=300).returncode
        lines = log.read_text(errors="replace").splitlines()
        row = report["runs"][label] = dict(tcl_ok="PB_OK" in lines,graph_ok="GRAPH PASS" in lines,log=pin.fingerprint(log))
        if args.stack:
            row.update(debugger_exit=code,signals=[line for line in lines if "received signal" in line],
                       inferior_exited_normally=any("exited normally]" in line for line in lines))
        else:
            row["process_exit"] = code
        for file in (db,Path(str(db)+".wal")):
            if file.is_file():
                row[file.name] = pin.fingerprint(file)
        pin.save(folder/"manifest.json",report)
        print(label,row,flush=True)


if __name__ == "__main__":
    main()
