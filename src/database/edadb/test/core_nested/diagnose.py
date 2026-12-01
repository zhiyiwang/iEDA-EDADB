"""Count successful DuckDB engine operations outside the performance samples."""
import argparse
from pathlib import Path
import re

from harness import FILLER, fresh, product, save, sha
from storage import Oracle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("binary", "append_probe", "select_probe", "cli", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    folder = fresh(args.out)
    result = {}
    for route in ("rel", "nested"):
        db = folder/(route+".db")
        product(args.binary,"write",folder,route+"-write",FILLER,db,duck=True,cpu=6,
                count_probe=args.append_probe,nested_root="iNetSD" if route=="nested" else None)
        product(args.binary,"read",folder,route+"-read",FILLER,db,duck=True,cpu=6,count_probe=args.select_probe)
        matches = re.findall(r"^APPEND_CALLS\t(\d+)\t(\d+)\t(\d+)$",
                             (folder/(route+"-write.log")).read_text(),re.M)
        statements = [line[9:] for line in (folder/(route+"-read.log")).read_text().splitlines()
                      if line.startswith("PATH_SQL\t")]
        oracle = Oracle(args.cli,6,audit=db)
        tables = oracle.schema("audit")
        physical_rows = sum(map(int,oracle.counts("audit", tables).values()))
        if len(matches)!=1 or not statements:
            raise ValueError(f"Missing counters: {route}")
        executed,flushes,rows = map(int,matches[0])
        net = [stmt for stmt in statements if ' FROM "iNetSD' in stmt]
        if executed or not flushes or rows!=physical_rows or len(net)!=(8 if route=="rel" else 1):
            raise ValueError((route,executed,flushes,rows,physical_rows,net))
        result[route] = dict(tables=len(tables),rows=physical_rows,nonempty_flushes=flushes,
                             prepared_inserts=executed,net_selects=net,selects=len(statements),size=db.stat().st_size,
                             export_sha256=sha(folder/(route+"-read.def")))
    if result["rel"]["export_sha256"]!=result["nested"]["export_sha256"]:
        raise ValueError("Diagnostic export mismatch")
    save(folder/"counts.json",dict(binary=sha(args.binary),input=sha(FILLER),
                                   append_probe=sha(args.append_probe),select_probe=sha(args.select_probe),result=result))


if __name__ == "__main__":
    main()
