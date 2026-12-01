"""Linux: parallel setup, stop the entire ready group, then release one pinned child at a time."""
from contextlib import ExitStack
import os
from pathlib import Path
import select
import signal
import subprocess
import time


def topology(cpu):
    folder = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
    return tuple((folder / name).read_text().strip() for name in ("physical_package_id", "core_id"))


def allocate(cpu, width):
    package, core = topology(cpu)
    seen = {(package, core)}
    cpus = []
    for candidate in sorted(os.sched_getaffinity(0), key=lambda item: (topology(item)[0] != package, item)):
        key = topology(candidate)
        if key not in seen:
            cpus.append(candidate)
            seen.add(key)
    if len(cpus) < width + 1:
        raise ValueError(f"Need {width} distinct staging cores, a coordinator and CPU {cpu}")
    return cpus[:width], cpus[width]


def reap(proc):
    if proc.returncode is None:
        proc.kill()
        proc.wait()


def wave(command, jobs, label, cpu):
    group, results = [], []
    with ExitStack() as stack:
        for folder, setup_cpu, env in jobs:
            reader, notifier = os.pipe()
            ready = stack.enter_context(os.fdopen(reader, "rb", buffering=0))
            log = stack.enter_context((folder / (label + ".log")).open("xb"))
            with os.fdopen(notifier, "wb"):
                launch = time.monotonic_ns()
                proc = subprocess.Popen(["taskset", "-c", str(setup_cpu), *command], cwd=folder, stdin=subprocess.PIPE,
                                        stdout=log, stderr=subprocess.STDOUT, env=dict(env, PAIRS_READY_FD=str(notifier)),
                                        pass_fds=(notifier,))
            stack.enter_context(proc.stdin)
            stack.callback(reap, proc)
            pidfd = stack.enter_context(os.fdopen(os.pidfd_open(proc.pid), "rb"))
            group.append((proc, ready, pidfd, dict(launch_ns=launch, setup_cpu=setup_cpu, timed_cpu=cpu), folder))
        for proc, ready, pidfd, record, folder in group:
            if ready not in select.select([ready, pidfd], [], [], 600)[0] or ready.read(1) != b"R":
                raise RuntimeError(f"{folder}: failed before {label} release")
            record["ready_observed_ns"] = time.monotonic_ns()
            os.kill(proc.pid, signal.SIGSTOP)
            _, status = os.waitpid(proc.pid, os.WUNTRACED)
            if not os.WIFSTOPPED(status):
                proc.returncode = os.waitstatus_to_exitcode(status)
                raise RuntimeError(f"{folder}: child exited before barrier")
            tids = [int(thread.name) for thread in Path(f"/proc/{proc.pid}/task").iterdir()]
            for tid in tids:
                os.sched_setaffinity(tid, {cpu})
            if any(os.sched_getaffinity(tid) != {cpu} for tid in tids):
                raise RuntimeError(f"{folder}: failed to pin entire stopped process")
            record["pinned_threads"] = len(tids)
        barrier = time.monotonic_ns()
        for proc, ready, pidfd, record, folder in group:
            os.kill(proc.pid, signal.SIGCONT)
            release = time.monotonic_ns()
            proc.stdin.write(b"GO\n")
            proc.stdin.flush()
            if not select.select([pidfd], [], [], 600)[0]:
                raise TimeoutError(folder)
            exited = time.monotonic_ns()
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, command)
            results.append(dict(**record, barrier_ns=barrier, release_ns=release, exit_ns=exited,
                                launch_to_exit_ms=(exited-record["launch_ns"])/1e6,
                                release_to_exit_ms=(exited-release)/1e6, peak_rss_kib=usage.ru_maxrss))
    return results
