"""Sample the active DEF input offset. ETA is to EOF, never a completed benchmark."""
import collections
import csv
import json
import os
from pathlib import Path
import sys
import time


def active(work):
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            folder = Path(os.readlink(proc / "cwd"))
            if folder.parent != work:
                continue
            if folder.name in ("native", "auto", "no_fsst", "sqlite"):
                design = work / "design.def"
            elif folder.name.startswith(("100mb-", "1gb-", "10gb-", "20gb-")):
                scale = folder.name.split("-")[0]
                design = (work / f"gcd-{scale}.def").resolve()
            else:
                continue
            if b"-script" not in (proc / "cmdline").read_bytes().split(b"\0"):
                continue
            for handle in (proc / "fd").iterdir():
                if os.readlink(handle) == str(design):
                    offset = int(next(line.split()[1] for line in (proc / "fdinfo" / handle.name).read_text().splitlines()
                                      if line.startswith("pos:")))
                    return proc.name, folder.name, offset, design.stat().st_size
            return proc.name, folder.name, None, None
        except (OSError, StopIteration):
            continue
    return None, None, None, None


def watch(work, owner_pid=None):
    window = collections.deque(maxlen=5)
    previous = None
    output = work / "eta.tsv"
    with output.open("a", buffering=1) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        if output.stat().st_size == 0:
            writer.writerow(("北京时间", "运行目录或状态", "DEF输入偏移B", "输入B", "按近期速度至EOF分钟_不含导出和校验"))
        while True:
            if owner_pid is None:
                status = json.loads((work / "followup-state.json").read_text())["phase"]
            else:
                status = "active" if Path(f"/proc/{owner_pid}").exists() else "complete"
            pid, route, offset, size = active(work)
            now = time.monotonic()
            if pid != previous or offset is None or (window and offset < window[-1][1]):
                window.clear()
            previous = pid
            remaining = None
            if offset is not None and offset < size:
                window.append((now, offset))
                delta = offset - window[0][1]
                seconds = now - window[0][0]
                if delta > 0 and seconds >= 100:
                    remaining = round((size - offset) * seconds / delta / 60, 1)
            writer.writerow((time.strftime("%F %T", time.localtime()), route or status, offset, size, remaining))
            if status == "complete":
                break
            time.sleep(120)


if __name__ == "__main__":
    os.environ["TZ"] = "Asia/Shanghai"
    time.tzset()
    watch(Path(sys.argv[1]).resolve(), int(sys.argv[2]) if len(sys.argv)>2 else None)
