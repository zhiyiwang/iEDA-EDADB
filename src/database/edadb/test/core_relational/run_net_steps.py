"""Time matched, serial Ordered Net readers; round zero warms each executable."""
import argparse
import csv
import hashlib
import os
from pathlib import Path
import subprocess


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("programs", nargs="+", type=Path)
    parser.add_argument("--wire", nargs=2, metavar=("LEF", "VIA_DEF"))
    args = parser.parse_args()
    if not args.database.is_file() or (len(args.programs) != 1 if args.wire else len(args.programs) < 2):
        parser.error("expected a Net sample and either multiple readers or one --wire executable")
    source = digest(args.database)
    programs = [(program.parent.parent.name, program, digest(program)) for program in args.programs]
    if args.wire:
        programs = [(name, args.programs[0], programs[0][2]) for name in ("direct", "cache")]
    if len(set(name for name, _, _ in programs)) != len(programs):
        parser.error("expected distinct stage names: STAGE/BACKEND/EXECUTABLE")
    env = dict(os.environ, EDADB_BENCH_DUCKDB_THREADS="1")
    marker = "WIRE_READ" if args.wire else "NET_READ"
    expected = None
    with args.output.open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["round", "stage", "ms", "counts", "binary_sha256", "sample_sha256"])
        for iteration in range(6):
            shift = max(0, iteration - 1) % len(programs)
            for stage, program, binary in programs[shift:] + programs[:shift]:
                command = [program, args.database, *(args.wire + [stage] if args.wire else ["ordered"])]
                lines = subprocess.check_output(command, env=env, text=True).splitlines()
                result, = [line.split("\t") for line in lines if line.startswith(marker + "\t")]
                counts = "/".join(result[3:])
                required = "14002/14001/468703" + ("/679431/195517" if args.wire else "")
                if result[1] != "ordered" or not float(result[2]) > 0 or counts != required:
                    raise ValueError(result)
                if expected is not None and expected != counts:
                    raise ValueError((expected, counts))
                expected = counts
                writer.writerow([iteration, stage, result[2], counts, binary, source])
                stream.flush()
    if digest(args.database) != source:
        raise ValueError("input changed during measurement")


if __name__ == "__main__":
    main()
