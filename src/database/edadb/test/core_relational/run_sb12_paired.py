"""Run original round trips and all read stops on each freshly written database."""
import argparse
import csv
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from time import strftime
from types import SimpleNamespace

from paired_dataset import INPUT_FILES, INPUTS, INSTANCES, IO, NATIVE, NETS, TEST10, VIAS
from run_sb12_methods import ENGINES, HERE, digest
from run_sb12_replay import QUERY_HASH, STEPS, replay
from run_sb12_stops import queries, run_rounds
from summarize_sb12_layers import records, stages


def append(path, **sample):
    header = not path.exists()
    with path.open("a") as stream:
        writer = csv.DictWriter(stream, fieldnames=sample, delimiter="\t", lineterminator="\n")
        if header:
            writer.writeheader()
        writer.writerow(sample)


def export_original(args, number, folder, expected):
    target = args.out / f"original-{number}"
    target.mkdir()
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("EDADB_", "IEDA_", "NET_WRITE_")) and key not in ("LD_PRELOAD", "NESTED_BIN")}
    env.update(SOURCE=str(args.source), SQLITE_BIN=str(args.original / "sqlite/iEDA"),
               DUCKDB_BIN=str(args.original / "duckdb/iEDA"),
               RELATIONAL_ORDER="sqlite-first" if number % 2 else "duckdb-first")
    print(strftime("%T"), number, "original", env["RELATIONAL_ORDER"], flush=True)
    try:
        subprocess.run(["taskset", "-c", args.cpu, "bash", HERE / "physical_roundtrip.sh", folder],
                       env=env, check=True)
    finally:
        for path in folder.glob("*"):
            if path.suffix in (".time", ".counts", ".sha256"):
                shutil.copyfile(path, target / path.name)
            elif path.suffix == ".log":
                with (target / path.name).open("xb") as compact:
                    subprocess.run(["grep", "-aE", "^(EDADB_STAGE|EDADB_DETAIL|ELAPSED_US|ROUND_COMPLETE)", path],
                                   stdout=compact, env={"LC_ALL": "C"})
    counts = dict(line.split() for line in (target / "native.counts").read_text().splitlines())
    if counts != {"COMPONENTS": str(INSTANCES), "NETS": str(NETS), "PINS": str(IO), "SPECIALNETS": "2", "VIAS": str(VIAS)}:
        raise ValueError(counts)
    for route in ("native", "reopened", *ENGINES):
        exported = digest(folder / (route + ".def"))
        if exported != expected:
            raise ValueError(f"wrong exported DEF: {route}")
        if route in ENGINES:
            times = {}
            for mode in ("read", "write"):
                values = stages(records(target / f"{route}-{mode}.log"), mode)
                append(args.out / "stages.tsv", round=number, backend=route, mode=mode,
                       **{key + "_ns": value for key, value in values.items()})
                times[mode] = values["total"]
            binary = args.original / route / "iEDA"
            output = folder / (route + ".db")
        else:
            lines = records(target / ("native.log" if route == "native" else "reopen.log"))
            times = {row[1][4:]: int(row[2]) * 1000 for row in lines
                     if row[0] == "ELAPSED_US" and row[1].startswith("def_")}
            binary = args.original / "sqlite/iEDA"
            output = folder / (route + ".def")
        resources = {}
        if TEST10:
            for mode in ("read", "write"):
                label = f"{route}-{mode}" if route in ENGINES else "native" if route == "native" else "reopen"
                peak, = [int(line.split()[-1]) for line in (target / f"{label}.time").read_text().splitlines()
                         if "Maximum resident set size (kbytes)" in line]
                resources[mode + "_rss_kib"] = peak
        append(args.out / "original.tsv", round=number, route=route, read_ns=times["read"],
               write_ns=times["write"], bytes=output.stat().st_size, output_sha256=digest(output),
               binary_sha256=digest(binary), def_sha256=exported, **resources)
        print(strftime("%T"), number, route, "read/write (s)", times["read"]/1e9, times["write"]/1e9, flush=True)


def replay_round(args, index):
    config = SimpleNamespace(sql=args.out / "sql", builds=args.replay, databases=args.databases, cpu=args.cpu)
    fields = "init_s read_s cpu_s read_bytes rows cells nulls string_bytes digest calls samples hits exclusive_ns"
    for engine in ENGINES if index % 2 == 0 else ENGINES[::-1]:
        modes = STEPS[:5] + (("vector",) if engine == "duckdb" else ())
        modes = modes[index:] + modes[:index]
        for mode in modes if index % 2 == 0 else modes[::-1]:
            key = dict(round=index + 1, backend=engine, variant=mode)
            checks = (False, True) if mode in ("borrowed", "scalar", "vector") else (False,)
            for verify in checks if index % 2 == 0 else checks[::-1]:
                values, details = replay(config, engine, mode, field_hash=verify)
                label = "verify" if verify else "perf"
                print(strftime("%T"), index + 1, engine, mode, label, values[1], flush=True)
                if not verify:
                    values[8] = "-"
                    for query, elapsed, rows in details:
                        append(args.out / "sql.tsv", **key, query=query, elapsed_ns=elapsed, rows=rows)
                append(args.out / ("db-verify.tsv" if verify else "db.tsv"), **key, field_mode=label,
                       **dict(zip(fields.split(), values, strict=True)))


def fresh_rounds(args, expected, reader):
    for index in range(5):
        required = 48 if TEST10 else 3
        if shutil.disk_usage(args.out).free < required * 1024**3:
            raise RuntimeError(f"need {required} GiB free for one temporary round")
        with tempfile.TemporaryDirectory(dir=args.out) as scratch:
            args.databases = Path(scratch) / "design"
            export_original(args, index + 1, args.databases, expected)
            for route in ("native", "reopened", *ENGINES):
                (args.databases / (route + ".def")).unlink()
            paths = [args.databases / (engine + ".db") for engine in ENGINES]
            before = {path: digest(path) for path in paths}
            replay_round(args, index)
            reader.databases = args.databases
            yield index
            for path, checksum in before.items():
                after = digest(path)
                append(args.out / "databases.tsv", round=index + 1, backend=path.stem,
                       before_sha256=checksum, after_sha256=after)
                if checksum != after:
                    raise ValueError(f"database changed during read runs: {path}")
        print(strftime("%T"), "completed round", index + 1, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "original", "builds", "replay", "out"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--cpu", default="2")
    args = parser.parse_args()
    args.out.mkdir()
    sql = args.out / "sql"
    sql.mkdir()
    for engine in ENGINES:
        path = sql / f"1-{engine}.sql"
        path.write_text("\n".join(queries(engine)) + "\n")
        if digest(path) != QUERY_HASH[engine]:
            raise ValueError(f"SQL mismatch: {engine}")
    files = [args.source / name for name in INPUT_FILES]
    files.extend(args.original / engine / "iEDA" for engine in ENGINES)
    files.extend(args.replay / name for name in ("base", "perf"))
    hashes = {path: digest(path) for path in files}
    if any(hashes[path] != INPUTS[path.name] for path in files[:len(INPUT_FILES)]):
        raise ValueError("unexpected LEF/DEF")
    for path, value in hashes.items():
        print(value, path, flush=True)
    reader = SimpleNamespace(source=args.source, builds=args.builds, cpu=args.cpu,
                             out=args.out / "run", stop_mode="perf", rn_rounds=None)
    run_rounds(reader, NATIVE, fresh_rounds(args, NATIVE, reader))
    if any(digest(path) != value for path, value in hashes.items()):
        raise ValueError("input or executable changed during run")


if __name__ == "__main__":
    main()
