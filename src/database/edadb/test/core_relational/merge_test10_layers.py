"""Merge one test10 baseline per host. Keep independent diagnostics out of command medians."""
import argparse
import csv
from pathlib import Path
import shutil

from report_test10_layers import table
from run_test10_layers import FAMILIES, INPUTS, NATIVE_HASH
from summarize_sb12_layers import records, stages
from summarize_superblue12 import log, require


def save(path, rows):
    with path.open("x") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def check_host(folder):
    require((folder / "test.exit").read_text().strip() == "0", f"failed run: {folder}")
    require((folder / "machine.txt").read_text().splitlines()[0] == folder.name, f"wrong host: {folder}")


def collect(hosts, output):
    samples, checks = [], []
    require(len({host.name for host in hosts}) == len(hosts), "duplicate host")
    for number, host in enumerate(hosts, 1):
        check_host(host)
        for name in ("base.sha256", "code.sha256"):
            reference = hosts[0] / name
            if reference.exists() or (host / name).exists():
                require((host / name).read_bytes() == reference.read_bytes(), f"{host}: different {name}")
        source = host / "input"
        hashes = [line.split()[0] for line in (source / "inputs.sha256").read_text().splitlines()]
        require(len(hashes) == 4 and hashes[2:] == list(INPUTS.values()), f"{host}: wrong inputs")
        if number == 1:
            binaries = hashes[:2]
        require(hashes[:2] == binaries, f"{host}: different iEDA binaries")
        run = (host / "test.log").read_text()
        first = "sqlite" if run.index("1 sqlite-write") < run.index("1 duckdb-write") else "duckdb"
        rows = table(source / "stages.tsv")
        require(len(rows) == 6 and all(row["round"] == "1" for row in rows), f"{host}: expected one pair")
        work = source / "1"
        for label in ("native", "reopen", "sqlite-write", "sqlite-read", "duckdb-write", "duckdb-read"):
            data = log(work, label)
            counters = (work / (label + ".time")).read_text().splitlines()
            peak, = [int(line.split()[-1]) for line in counters if "Maximum resident set size" in line]
            inputs, = [int(line.split()[-1]) for line in counters if "File system inputs" in line]
            checks.append(dict(host=host.name, label=label, max_rss_kib=peak, fs_inputs=inputs,
                               tech_lef_us=data["tech_lef"], read_us=data.get("def_read", data.get("db_read", "")),
                               write_us=data.get("def_write", data.get("db_write", "")), exit=0,
                               def_sha256="-" if label.endswith("-write") else NATIVE_HASH))
            if label == "reopen":
                continue
            engine, _, operation = label.partition("-")
            for mode in ([operation] if operation else ["read", "write"]):
                row, = [item for item in rows if item["backend"] == engine and item["mode"] == mode]
                require(row["def_sha256"] == NATIVE_HASH and int(row["output_bytes"]) > 0, f"{host}: {label} output")
                require(int(row["max_rss_kib"]) == peak, f"{host}: {label} RSS")
                timing = ({"total": data["def_" + mode] * 1000} if engine == "native"
                          else stages(records(work / (label + ".log")), mode))
                require(all(int(row[key + "_ns"]) == value for key, value in timing.items()), f"{host}: {label} timing")
                samples.append(dict(row, round=number, host=host.name, first_db=first))
    save(output / "stages.tsv", samples)
    save(output / "checks.tsv", checks)


def split_reads(hosts, output):
    samples, costs = [], []
    require(len({host.name for host in hosts}) == 3, "expected three different read hosts")
    snapshot = (hosts[0] / "received.sha256").read_bytes()
    for number, host in enumerate(hosts, 1):
        check_host(host)
        require((host / "received.sha256").read_bytes() == snapshot, f"{host}: different snapshots")
        folder = host / "split"
        hashes = (folder / "outputs.sha256").read_text().splitlines()
        for engine in ("sqlite", "duckdb"):
            label = f"{number}-{engine}"
            require(f"{NATIVE_HASH}  {label}.def" in hashes, f"{host}: {label} DEF")
            sql = folder / (engine + ".sql")
            require(sql.read_bytes() == (hosts[0] / "split" / sql.name).read_bytes(), f"{host}: changed SQL")
            lines = records(folder / (label + ".log"))
            timing = stages(lines, "read")
            require({line[1]: int(line[2]) for line in lines if line[0] == "SB_ROWS"} == FAMILIES, label)
            row = dict(round=number, backend=engine, host=host.name, def_sha256=NATIVE_HASH)
            for key in ("total", "init", "roots"):
                row[key + "_ns"] = timing[key]
            for line in lines:
                if line[0] == "SB_TIME":
                    _, part, duration, family = line
                    key = (family + "." if family != "-" else "") + part + "_ns"
                    require(key not in row, f"{label}: duplicate {key}")
                    row[key] = int(duration)
            parts = ("shadow", "order", "restore")
            for part in parts:
                row[part + "_ns"] = sum(row[family + "." + part + "_ns"] for family in FAMILIES)
            require(sum(row[part + "_ns"] for part in parts) <= timing["roots"], f"{label}: overlapping timers")
            samples.append(row)
        replay = table(host / "db-read.tsv")
        expected = {(engine, mode) for engine in ("sqlite", "duckdb") for mode in ("file", "cursor", "scalar")}
        expected.add(("duckdb", "vector"))
        require(len(replay) == 7 and {(item["engine"], item["mode"]) for item in replay} == expected, host)
        for item in replay:
            require(int(item["round"]) == number and int(item["read_bytes"]) == 0, f"{host}: wrong pair or cold read")
            if item["mode"] != "file":
                require((item["rows"], item["cells"]) == ("93571096", "748963075"), f"{host}: replay size")
            if item["mode"] in ("scalar", "vector"):
                require((item["nulls"], item["string_bytes"], item["digest"]) ==
                        ("138557632", "1168853065", "6390469076413214917"), f"{host}: field digest")
            costs.append(dict(item, host=host.name))
    save(output / "idb-read.tsv", samples)
    save(output / "db-read.tsv", costs)
    (output / "db.sha256").write_bytes(snapshot)
    for engine in ("sqlite", "duckdb"):
        shutil.copyfile(hosts[0] / "split" / (engine + ".sql"), output / (engine + ".sql"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new output directory")
    parser.add_argument("hosts", nargs="+", type=Path, help="one baseline folder per host")
    parser.add_argument("--split", nargs=3, type=Path, help="three read folders in round order")
    parser.add_argument("--probe", type=Path, help="independent read/write probe folder")
    parser.add_argument("--replay", type=Path, help="SQL and DataChunk replay folder")
    args = parser.parse_args()
    if args.replay and not args.split:
        parser.error("--replay requires --split")
    output = args.output
    output.mkdir()
    collect(args.hosts, output)
    if args.split:
        split_reads(args.split, output)
    if args.probe:
        check_host(args.probe)
        rows = table(args.probe / "diagnostic.tsv")
        counts = {(row["backend"], row["operation"]): int(row["calls"]) for row in rows
                  if row["kind"] == "estimate" and row["mode"] == "write"}
        require(counts["sqlite", "step"] == 93571082 and counts["sqlite", "bind"] == 748963061
                and counts["duckdb", "bind"] == 748963061 + 2 * 93571082, "unexpected write counts")
        save(output / "diagnostic.tsv", rows)
    if args.replay:
        check_host(args.replay)
        require((args.replay / "duckdb.sql").read_bytes() == (output / "duckdb.sql").read_bytes(), "replay SQL")
        for name in ("operators.tsv", "chunk-read.txt", "replay/queries.tsv"):
            shutil.copyfile(args.replay / name, output / Path(name).name)


if __name__ == "__main__":
    main()
