"""Finish a single-design scale matrix without overlapping the original timed jobs."""
import argparse
import fcntl
import json
import os
import shutil
import time
from pathlib import Path

from gb_fixture import digest, generate
from gb_trial import GIB, append, native_or_db

ROLES = ("native", "auto", "no_fsst", "sqlite")


def load_rows(path):
    if not path.is_file():
        return {}
    return {(row["scale"], row["role"]): row for line in path.read_text().splitlines()
            if line.endswith("}") for row in [json.loads(line)]}


def publish(path, payload):
    tmp = path.with_suffix(".writing")
    tmp.write_text(json.dumps(payload, indent=2) + "\n")
    tmp.replace(path)


def run(args):
    work = args.work
    lock = (work / "followup.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    labels = {0.1: "100mb", 10: "10gb", 20: "20gb"}
    layouts = {str(scale): json.loads((work / f"layout-{labels[scale]}.json").read_text()) for scale in (0.1, 20)}
    scope = [0.01, 0.1, 1, 10, 20]
    physical = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                        if line.startswith("MemTotal:"))) * 1024
    host = os.uname().nodename

    def state(phase):
        publish(work / "followup-state.json", dict(host=host, phase=phase, time_unix=time.time(),
                physical_bytes=physical, scope_gb=scope, layouts=layouts))
        print(time.strftime("%F %T %z"), phase, flush=True)

    state("waiting_for_1gb_and_10gb")
    while True:
        primary = load_rows(work / "trials.jsonl")
        probes = load_rows(work / "capacity.jsonl")
        deferred = {key for key, row in primary.items() if key[0] == 10 and row["status"] == "not_run"}
        if all((scale, role) in primary for scale in (1, 10) for role in ROLES) and deferred <= probes.keys():
            break
        time.sleep(30)
    records = primary | probes | load_rows(work / "followup.jsonl")
    args.capacity = True
    prior_followup = load_rows(work / "followup.jsonl")
    for scale, label in labels.items():
        output = work / f"gcd-{label}.def"
        if scale != 10:
            layout = layouts[str(scale)]
            state("preparing_" + label)
            manifest = output.with_suffix(".json")
            if not manifest.exists():
                if shutil.disk_usage(work).free < layout["bytes"] + 32 * GIB:
                    raise RuntimeError("insufficient disk for " + label)
                actual = generate(args.seed, output, layout["target_bytes"], args.workers)
                publish(manifest, actual)
            else:
                actual = json.loads(manifest.read_text())
                if digest(output) != actual["sha256"]:
                    raise ValueError("fixture hash mismatch")
            if any(actual[key] != value for key, value in layout.items()) or output.stat().st_size != actual["bytes"]:
                raise ValueError("generated fixture differs from layout")
            layouts[str(scale)] = actual
        for role in ROLES:
            key = (scale, role)
            if key in prior_followup or (key in records and records[key]["status"] != "not_run"):
                continue
            row = dict(host=host, scale=scale, role=role, capacity_probe=scale>=10)
            if records[1, role]["status"] != "verified":
                row.update(status="not_run", reason="1 GB validation unavailable")
            elif role != "native" and records[scale, "native"]["status"] != "verified":
                row.update(status="not_run", reason=f"{label} native reference unavailable after actual trial")
            elif shutil.disk_usage(work).free < 8 * output.stat().st_size:
                row.update(status="not_run", reason="insufficient disk headroom")
            else:
                state(label + "_" + role)
                folder = work / f"{label}-guarded-{role}"
                folder.mkdir()
                try:
                    row.update(native_or_db(args, scale, role, output, folder))
                except Exception as err:
                    row.update(status="failed", reason=repr(err))
                    monitor = folder / "monitor.jsonl"
                    if monitor.is_file():
                        last = json.loads(monitor.read_text().splitlines()[-1])
                        row.update(last_phase=last["phase"], sampled_peak_bytes=last["peak"])
            append(work / "followup.jsonl", row)
            records[key] = row
    state("complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("work", "pack", "add", "codec", "seed"):
        parser.add_argument(field, type=lambda path: Path(path).resolve())
    parser.add_argument("--workers", type=int, required=True)
    run(parser.parse_args())
