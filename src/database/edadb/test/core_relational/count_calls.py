"""Count backend operations in a separate diagnostic, not a timed sample."""
import argparse
import re
from pathlib import Path

from run import BASE, FILLER, audit, fresh, product, save, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("probe", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    folder = fresh(args.out)
    database = folder / "output.db"
    binary = args.binary.resolve()
    product(binary, "write", folder, "write", FILLER, database, duck=True, count_probe=args.probe, cpu=6)
    lines = re.findall(r"^APPEND_CALLS\t(\d+)\t(\d+)\t(\d+)$", (folder / "write.log").read_text(), re.M)
    if len(lines) != 1:
        raise ValueError(f"Expected one completed DuckDB process; found {lines}")
    executions, flushes, appended = map(int, lines[0])
    tables = audit.names(database)
    sql = "SELECT " + "+".join('(SELECT count(*) FROM db.main."' + table.replace('"', '""') + '")' for table in tables)
    stored = int(audit.query({"db": database}, sql)[0])
    baseline = sha(binary) == BASE["binaries"]["duckdb"]["sha256"]
    if (len(tables) != 41 or not stored or executions + appended != stored or
            (baseline and (flushes or appended)) or (not baseline and (executions or not 0 < flushes <= appended))):
        raise ValueError((stored, executions, flushes, appended))
    save(folder / "counts.json", dict(binary=sha(binary), input=sha(FILLER), probe=sha(args.probe),
                                     tables=len(tables), stored_rows=stored, prepared_inserts=executions,
                                     successful_appender_flushes=flushes, appended_rows=appended))


if __name__ == "__main__":
    main()
