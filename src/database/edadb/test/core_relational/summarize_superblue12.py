"""Validate five Superblue12 round trips and emit one TSV row per backend and round."""
import csv
import hashlib
from pathlib import Path
import sys


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            result.update(block)
    return result.hexdigest()


def log(directory, label):
    values = {}
    complete = 0
    with (directory / (label + ".log")).open("rb") as stream:
        for line in stream:
            if line.startswith(b"ELAPSED_US\t"):
                _, name, value = line.split()
                values[name.decode()] = int(value)
            elif line.startswith(b"EDADB_DETAIL\twrite\tadapter.transaction.commit\t"):
                values["commit_ns"] = int(line.split()[4])
            elif line.rstrip() == b"ROUND_COMPLETE":
                complete += 1
    require(complete == 1 and "Exit status: 0" in (directory / (label + ".time")).read_text(), label)
    return values


def summarize(base):
    manifest = (base / "1" / "inputs.sha256").read_bytes()
    expected_counts = {"COMPONENTS": 1287037, "NETS": 1293413, "PINS": 5908, "SPECIALNETS": 2, "VIAS": 297}
    expected_sha = "df87396ecbe7c5cf32eb04072aba29017c749b008d2e023c42d3cd22fd35f4d7"
    rows = []
    for number in range(1, 6):
        directory = base / str(number)
        require((directory / "inputs.sha256").read_bytes() == manifest, f"round {number}: inputs changed")
        for filename in ("input.counts", "native.counts"):
            counts = dict(line.split() for line in (directory / filename).read_text().splitlines())
            require({key: int(value) for key, value in counts.items()} == expected_counts, filename)
        for route in ("native", "reopened", "sqlite", "duckdb"):
            require(digest(directory / (route + ".def")) == expected_sha, f"round {number}: {route} DEF")
        log(directory, "reopen")
        native = log(directory, "native")
        for route in ("native", "sqlite", "duckdb"):
            if route == "native":
                read, write, commit = native["def_read"], native["def_write"], ""
            else:
                read = log(directory, route + "-read")["db_read"]
                writer = log(directory, route + "-write")
                write, commit = writer["db_write"], writer["commit_ns"]
            rows.append((number, route, read, write, commit, expected_sha))
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(("round", "route", "read_us", "write_us", "design_commit_ns", "def_sha256"))
    writer.writerows(rows)


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
