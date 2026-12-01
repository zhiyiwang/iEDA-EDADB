"""Independent native-write sensitivity; never substitute these samples for the matched W/D comparison."""
import argparse
import csv
import fcntl
import json
import os
from pathlib import Path
import subprocess

from run import sha


def main():
    parser = argparse.ArgumentParser()
    for name in ("freeze", "tools", "work", "evidence"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    lock = open("/tmp/all-nested-snapshot.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    args.work.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((args.evidence / "manifest.json").read_text())
    rounds = manifest["rounds"]
    chunks = args.tools / "chunks"
    cli = args.freeze / "duck-sql"
    if sha(chunks) != manifest["binaries"]["chunks"] or sha(cli) != manifest["binaries"]["sql"]:
        raise ValueError("executable mismatch")
    samples = []
    for design, reference in manifest["designs"].items():
        seed = args.freeze / "duckdb-roundtrip" / design / "design.db"
        if sha(seed) != reference["seed_sha256"]:
            raise ValueError("different reference DB")
        treatments = {"matched": reference["flushes"], "512": []}
        for table, total in reference["rows"].items():
            treatments["512"].extend((table, min(512, total - offset)) for offset in range(0, total, 512))
        for arm, schedule in treatments.items():
            (args.work / f"{design}.{arm}.tsv").write_text("".join(f"{table}\t{count}\n" for table, count in schedule))
        for iteration in range(rounds + 1):
            arms = list(treatments)
            if (iteration + (design == "routed_irt")) % 2:
                arms.reverse()
            for arm in arms:
                output = args.work / f"{design}.{iteration}.{arm}.db"
                cmd = ["taskset", "-c", str(manifest["cpu"]), chunks, "write", seed, output,
                       args.work / f"{design}.{arm}.tsv"]
                log = subprocess.check_output(cmd, text=True, env={k: v for k, v in os.environ.items() if k != "LD_PRELOAD"})
                counts = []
                for table in reference["rows"]:
                    for left, right in (("main", "proof.main"), ("proof.main", "main")):
                        counts.append(f"(SELECT count(*) FROM (SELECT * FROM {left}.{table} EXCEPT ALL SELECT * FROM {right}.{table}))")
                check = "ATTACH '" + str(output).replace("'", "''") + "' AS proof (READ_ONLY); SELECT " + " + ".join(counts)
                if subprocess.check_output([cli, seed, check], text=True).strip() != "0":
                    raise ValueError("native batch content mismatch")
                values = [line.split("\t") for line in log.splitlines() if line.startswith("REF\tchunk_write\t")]
                if sorted(value[2] for value in values) != ["Instance", "Net"]:
                    raise ValueError("missing family")
                samples.extend((design, iteration, arm, value[2], value[3]) for value in values)
        print(f"{design}: {2 * (rounds + 1)} native-write sensitivities verified", flush=True)
    with (args.evidence / "batches.tsv").open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("design", "round", "batch", "family", "ms"))
        writer.writerows(samples)


if __name__ == "__main__":
    main()
