"""Native filler diagnostic. Default: prepare only; --go requires a released host slot."""
import argparse
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import socket
from statistics import mean
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
import cross_engine as cross
from bench import HERE, LOCKS, barrier, clock, common, environment, require

REFERENCE = HERE / "cross_engine_results_dkqx8fa8/manifest.json"
NATIVE_SHA = "de00f3c2306292c1a7c557948dcce302d4911c042b5bbb267ffa32683f80edf3"
COUNTS = {"Instance": 2604, "IO Pins": 56, "Nets": 677, "Special Nets": 2,
          "Nets segment": 8997, "Special Nets segment": 639}
ROLES = ("normal", "durable")


def identity():
    reference = common.fingerprint(REFERENCE, "0062f1f44de5b1d491651d9cb96f32ef24d29e4f9252d39fd0d94ed7a14adb5e")
    prior = json.loads(REFERENCE.read_bytes())
    native = prior["products"]["native"]
    require(prior["status"] == "PASS" and native["sha256"] == NATIVE_SHA, "Wrong reference")
    require(socket.gethostname() == prior["host"] and prior["cpu"] in os.sched_getaffinity(0), "Wrong host/CPU")
    source = prior["inputs"]["filler"]
    for item in [native, source, *prior["drivers"]]:
        common.fingerprint(Path(item["path"]), item["sha256"])
    return dict(reference=reference, product=native, source=source, cpu=prior["cpu"], host=prior["host"],
                drivers=prior["drivers"], native_driver_sha=prior["drivers_generated"][1]["sha256"])


def edit(text, old, new):
    require(text.count(old) == 1, f"Review changed native driver: {old}")
    return text.replace(old, new)


def prepare(raw, info):
    probe = raw / "def_boundary_probe.so"
    src = HERE / "def_boundary_probe.c"
    build = ["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared", "-I/usr/include/tcl",
             str(src), "-o", str(probe), "-ltclstub8.6", "-ldl"]
    subprocess.run(build, env=dict(os.environ, TMPDIR=str(raw)), check=True)
    cross.drivers(raw)
    driver = raw / "native.tcl"
    common.fingerprint(driver, info["native_driver_sha"])
    text = driver.read_text()
    text = edit(text, "  set result [uplevel 1 $command]",
                "  set before [def_boundary_ns]\n  set result [uplevel 1 $command]\n  set after [def_boundary_ns]")
    text = edit(text, "  flush stdout", '  puts "DEF_COMMAND\\t$before\\t$after"\n  flush stdout')
    marker = "    time_command native_def_write [list def_save -path $::env(OUTPUT_DEF)]"
    require(text.count(marker) == 2, "Review native write branches")
    text = text[:text.rindex(marker)] + text[text.rindex(marker):].replace(marker, """
    if {$::env(DEF_BOUNDARY_ROLE) eq "durable"} {
        time_command native_def_write [list def_boundary_save]
    } else {
        time_command native_def_write [list def_save -path $::env(OUTPUT_DEF)]
    }""", 1)
    driver.write_text("""load $::env(DEF_BOUNDARY_SO) Defboundary
proc def_boundary_save {} {
    set temp $::env(DEF_BOUNDARY_TARGET)
    close [open $temp {WRONLY CREAT EXCL} 0600]
    def_save -path $temp
    def_boundary_publish
}
""" + text)
    return dict(build=build, artifacts=[common.fingerprint(path) for path in
                (probe, driver, src, Path(__file__).resolve(), Path(barrier.__file__), Path(cross.__file__),
                 Path(clock.__file__), Path(common.__file__))])


def receipts(log, op, role, folder, observation):
    lines = log.read_text(errors="replace").splitlines()
    def tagged(tag):
        return [line.split("\t")[1:] for line in lines if line.startswith(tag + "\t")]
    [(start, end)] = [list(map(int, item)) for item in tagged("DEF_COMMAND")]
    require(observation["release_ns"] <= start <= end <= observation["exit_ns"], "Command outside release")
    records = tagged("DEF_STREAM")
    require([record[0] for record in records] == (["w+", "w+"] if op == "write" else ["r"]), "Wrong DEF stream count")
    streams = [list(map(int, record[1:])) for record in records]
    previous = start
    for enter, opened, closing, closed, error, rc in streams:
        require(previous <= enter <= opened <= closing <= closed <= end and error == rc == 0, f"Bad stream: {log}")
        previous = closed
    io = [(name, int(first), int(last), int(rc), path) for name, first, last, rc, path in tagged("DEF_IO")
          if start <= int(first) <= end]
    expected = [("fsync", folder / ".new.def"), ("rename", folder / "public.def"), ("fsync", folder)]
    require([(name, Path(path)) for name, _, _, _, path in io] ==
            (expected if role == "durable" and op == "write" else []), f"Wrong sync/publication receipts: {io}")
    for name, first, last, rc, path in io:
        require(previous <= first <= last <= end and rc == 0, "Failed or unordered publication")
        previous = last
    for key, count in COUNTS.items():
        require(re.findall(rf"^{key} :  number : (\d+)$", "\n".join(lines), re.M) == [str(count)], f"Bad {key}: {log}")
    enter, opened, closing, closed, _, _ = streams[-1]
    times = [(last - first) / 1e6 for _, first, last, _, _ in io]
    file_sync, rename, dir_sync = times or (0., 0., 0.)
    return dict(public_tcl_ms=cross.elapsed(folder, "native", op, op), command_ms=(end-start)/1e6,
                pre_payload_ms=(enter-start)/1e6, payload_open_ms=(opened-enter)/1e6, body_ms=(closing-opened)/1e6,
                payload_close_ms=(closed-closing)/1e6, post_payload_ms=(end-closed)/1e6,
                all_fopen_ms=sum(row[1]-row[0] for row in streams)/1e6,
                all_fclose_ms=sum(row[3]-row[2] for row in streams)/1e6, fopen_n=len(streams), fclose_n=len(streams),
                fsync_n=sum(name == "fsync" for name, *_ in io), fdatasync_n=sum(name == "fdatasync" for name, *_ in io),
                publish_rename_n=sum(name == "rename" for name, *_ in io),
                file_fsync_ms=file_sync, publish_rename_ms=rename, dir_fsync_ms=dir_sync)


def persist_directory(directory):
    descriptor = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def measure(raw, info, block, cpus):
    order = ROLES if block % 2 else ROLES[::-1]
    source = info["source"]
    folders = [raw / f"{block}-{role}" for role in order]
    for folder in folders:
        folder.mkdir(mode=0o700)
    persist_directory(raw)
    rows = []
    for op in ("write", "read"):
        jobs = []
        warm = [Path(item["path"]) for item in info["drivers"] if Path(item["path"]).suffix in (".lef", ".tlef")]
        for role, folder, cpu in zip(order, folders, cpus, strict=True):
            final, temp = folder / "public.def", folder / ".new.def"
            require(not os.path.lexists(temp) and (op == "read") == final.is_file(), f"Unexpected target: {folder}")
            if op == "read":
                common.fingerprint(final, source["native_export_sha256"])
            input_def = Path(source["path"]) if op == "write" else final
            warm.append(input_def)
            env = environment(folder, source, "read")
            probe = str(raw / "def_boundary_probe.so")
            env.update(PERF_MODE=op, INPUT_DEF=str(input_def), OUTPUT_DEF=str(final),
                       LD_PRELOAD=probe, DEF_BOUNDARY_SO=probe, DEF_BOUNDARY_ROLE=role,
                       DEF_BOUNDARY_TARGET=str(temp if op == "write" and role == "durable" else final))
            jobs.append((folder, cpu, env))
        clock.prewarm(dict.fromkeys(warm))
        measurements = barrier.wave([info["product"]["path"], "-script", raw / "native.tcl"], jobs, op, info["cpu"])
        for pos, (role, folder, timing) in enumerate(zip(order, folders, measurements, strict=True), 1):
            final = folder / "public.def"
            export = common.fingerprint(final, source["native_export_sha256"])
            require(final.stat().st_size == source["def_bytes"] and not os.path.lexists(folder / ".new.def"), "Bad snapshot")
            log = folder / (op + ".log")
            metrics = receipts(log, op, role, folder, timing)
            require(metrics["command_ms"] <= metrics["public_tcl_ms"] + .001 <= timing["release_to_exit_ms"] + .002,
                    f"Bad independent clocks: {log}")
            rows.append(dict(block=block, sample="formal" if block else "warmup", position=pos, role=role, op=op,
                             **metrics, **timing, **COUNTS, bytes=final.stat().st_size, sha256=export["sha256"],
                             log=str(log), log_sha256=common.sha(log)))
    return rows


def run(raw, info, prep):
    cpus, coordinator = barrier.allocate(info["cpu"], 2)
    original = os.sched_getaffinity(0)
    os.sched_setaffinity(0, {coordinator})
    context = dict(**info, **prep, raw=str(raw), locks=LOCKS, cpus=cpus, coordinator=coordinator, start=cross.now())
    manifest = raw / "manifest.json"
    common.save(manifest, dict(**context, status="RUNNING"))
    try:
        mount = subprocess.check_output(["findmnt", "-T", str(raw), "-no", "FSTYPE,SOURCE,TARGET"], text=True).strip()
        require(mount.split()[0] == "ext4", f"Unexpected filesystem: {mount}")
        context["mount"] = mount
        rows = []
        with (raw / "samples.tsv").open("x") as stream:
            for block in range(5):
                chunk = measure(raw, info, block, cpus)
                clock.record(stream, chunk)
                rows.extend(chunk)
                print(f"{cross.now()} block {block}: both publications and fresh readers passed", flush=True)
        cells = {}
        for op in ("write", "read"):
            for role in ROLES:
                formal = [row for row in rows if row["op"] == op and row["role"] == role and row["block"]]
                require([row["block"] for row in formal] == [1, 2, 3, 4], "Incomplete pairs")
                cells[f"{op}_{role}"] = {key: mean(row[key] for row in formal) for key in formal[0]
                                         if key.endswith(("_ms", "_n"))}
        common.save(raw / "means.json", cells)
        for item in prep["artifacts"]:
            common.fingerprint(Path(item["path"]), item["sha256"])
        os.sched_setaffinity(0, original)
        require(info == identity(), "Product or workload changed")
        common.save(manifest, dict(**context, status="PASS", finish=cross.now(), rows=len(rows),
                                   samples_sha=common.sha(raw / "samples.tsv"), means_sha=common.sha(raw / "means.json")))
    except BaseException as error:
        common.save(manifest, dict(**context, status="FAILED", error=repr(error)))
        raise


def reserve(wait):
    deadline = time.monotonic() + wait
    while True:
        with ExitStack() as trial:
            try:
                for name in LOCKS:
                    handle = trial.enter_context(Path(f"/tmp/{name}.lock").open("rb"))
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return trial.pop_all()
            except BlockingIOError:
                pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Host still reserved; no samples started")
        time.sleep(min(1, remaining))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", action="store_true", help="the operator explicitly released the slot")
    parser.add_argument("--wait-seconds", type=int, default=0)
    args = parser.parse_args()
    with ExitStack() as stack:
        require(0 <= args.wait_seconds <= 180, "Wait must be at most three minutes")
        if args.go:
            lockset = reserve(args.wait_seconds)
            stack.callback(lambda: print(f"{cross.now()} all timing locks released", flush=True))
            stack.enter_context(lockset)
            print(f"{cross.now()} all timing locks acquired; native slot started", flush=True)
        info = identity()
        raw = Path(tempfile.mkdtemp(prefix="def-boundary-", dir="/tmp"))
        prep = prepare(raw, info)
        print(f"{'RUN' if args.go else 'PREP ONLY'}: {raw} (probe {prep['artifacts'][0]['sha256']})", flush=True)
        if args.go:
            run(raw, info, prep)


if __name__ == "__main__":
    main()
