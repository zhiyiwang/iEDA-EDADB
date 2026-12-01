"""Separate cold-file stage and atomicity diagnostics; never reuse formal samples."""
import argparse
import csv
import json
import os
from pathlib import Path
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument("binary", type=Path)
parser.add_argument("manifest", type=Path, help="validated run manifest supplying LEFs in load order")
parser.add_argument("out", type=Path)
parser.add_argument("defs", nargs="+", type=Path)
parser.add_argument("--route", default="nested")
parser.add_argument("--rollback-cli", type=Path)
args = parser.parse_args()
args.out.mkdir()
lefs = list(json.loads(args.manifest.read_text())["lefs"])
ddl = Path(__file__).with_name("duckdb.sql").resolve()
def write(source, database, **extra):
    return subprocess.run(["taskset","-c","2",args.binary.resolve(),"write",args.route,database.resolve(),
                           source.resolve(),"-",ddl,*lefs],cwd=args.out,capture_output=True,text=True,
                          env=dict(os.environ,**extra),timeout=120)

with (args.out/"stages.tsv").open("x") as stream:
    table = csv.writer(stream,delimiter="\t",lineterminator="\n")
    table.writerow(("fixture","round","stage","ms"))
    for index in range(4):
        for source in (args.defs if index%2==0 else reversed(args.defs)):
            database = args.out/f"{source.stem}-{index}.db"
            result = write(source,database,NET_WRITE_STAGES="1")
            result.check_returncode()
            for line in result.stderr.splitlines():
                if line.startswith("STAGE\t"):
                    table.writerow((source.stem,index,*line.split("\t")[1:]))
            sample = next(line for line in result.stdout.splitlines() if line.startswith("SAMPLE\t"))
            table.writerow((source.stem,index,"total",sample.split("\t")[-1]))
            stream.flush()
if args.rollback_cli:
    source = args.defs[-1]
    failed = args.out/"failure.db"
    result = write(source,failed,NET_WRITE_FAIL_AFTER_APPEND="1")
    if result.returncode!=1 or "injected after appender close" not in result.stderr:
        raise RuntimeError("unexpected fault outcome: "+result.stderr[-500:])
    def query(db,sql):
        return subprocess.check_output([args.rollback_cli.resolve(),db.resolve(),sql],text=True).strip()
    present = int(query(failed,"SELECT count(*) FROM duckdb_tables() WHERE table_name='Net'"))
    count = int(query(failed,"SELECT count(*) FROM Net")) if present else 0
    if count: raise RuntimeError("partial commit")
    retry = args.out/"retry.db"
    write(source,retry).check_returncode()
    restored = int(query(retry,"SELECT count(*) FROM Net"))
    if restored<=0: raise RuntimeError("empty retry")
    (args.out/"rollback.json").write_text(json.dumps(dict(injected_after="Appender.Close before data COMMIT",
        exit=result.returncode,table_present=present,committed_rows=count,fresh_file_retry_rows=restored),indent=2)+"\n")
