"""Run in the isolated build directory, independently of the timed processes."""
from datetime import datetime, timedelta
from pathlib import Path
import re
from statistics import median
import time
from zoneinfo import ZoneInfo


def read(name):
    path = Path(name)
    return path.read_text(errors="replace").strip() if path.exists() else ""


def progress(engine):
    if read("build.exit") == "0":
        return "完成"
    marks = re.findall(r"\[\s*(\d+)%\]", read(engine + ".log"))
    return marks[-1] + "%" if marks else "准备中"


def estimate(now, log):
    marks = re.findall(r"^(\d\d:\d\d:\d\d) (?:1 original |completed round )", log, re.M)
    times = [datetime.strptime(value, "%H:%M:%S") for value in marks]
    durations = [(end - start).seconds for start, end in zip(times, times[1:])]
    if len(durations) >= 5:
        return "五轮结束，等待校验、发布和清理"
    if durations:
        elapsed = (now.replace(tzinfo=None) - times[-1]).seconds
        seconds = median(durations) * (5 - len(durations)) - elapsed
        if seconds <= 0:
            return "本轮超出估计，等待新进度"
        return f"按已完成轮次预计 {now + timedelta(seconds=seconds):%m-%d %H:%M} 跑完，另需校验"
    if marks:
        started = now - timedelta(seconds=(now.replace(tzinfo=None) - times[0]).seconds)
        return f"按历史耗时粗估 {started + timedelta(hours=10):%m-%d %H:%M} 至 {started + timedelta(hours=14):%m-%d %H:%M}，首轮后校正"
    return "test10 预计开测后约 10–14 小时，首轮后校正"


def heartbeat():
    deadline = 0
    while True:
        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        state = read("state")
        failed = "FAILED" in state or any(read(name) not in ("", "0") for name in ("build.exit", "run.exit"))
        done = state.endswith(" COMPLETE") and read("run.exit") == "0"
        if failed or done or time.monotonic() >= deadline:
            log = read("experiment.log")
            rounds = log.count("completed round ")
            stage = state.partition(" ")[2] or "启动中"
            linked = read("progress.log").count(" linked ")
            last = log.splitlines()[-1][:110] if log else "尚未计时"
            if failed:
                status = "失败，请检查 progress.log 和对应阶段日志"
            elif done:
                status = "已校验、发布并清理"
            else:
                status = estimate(now, log)
            print(f"{now:%F %T} 北京时间 | {stage} | SQLite {progress('sqlite')} DuckDB {progress('duckdb')} | "
                  f"对照版 {linked}/13 | 正式轮次 {rounds}/5 | 最近记录 {last} | {status}", flush=True)
            if done or failed:
                return
            deadline = time.monotonic() + 900
        time.sleep(30)


if __name__ == "__main__":
    heartbeat()
