"""Untimed product commands, independently reopened SQL and pinned previous-round oracles."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent))
from net_window.check import DUCK, INSTANCE, NET, audit_pair, clean_env, def_count, fingerprint, lefs, require, run_graph, save

OUT = Path("/tmp/pin-batch-check-v1")
CACHE = Path("/tmp/net-window-check-v1")
BASE = HERE.parent/"net_window/results/duckdb-check.json"
BASE_SHA = "bd823f62e8fcde22b95b8f89e0c7ceccc15121dc3cc8d9926bc9db8af15ad147"
CONTROL = Path("/tmp/net-window-duck-v2/iEDA")
CANDIDATE = Path("/tmp/pin-batch-duck-v1/iEDA")
ROOT = "iPinSD"
PORT = ROOT+"__io_term_sd_iTermSD__port_list_sd_iPortSD"
SHAPE = PORT+"__layer_shape_list_sd_iLayerShapeSD"
RECT = SHAPE+"__rect_list_sd_IdbRectSD"
PATHS = (ROOT, PORT, SHAPE, RECT)


def locked(entry):
    return fingerprint(Path(entry["path"]), entry["sha256"])


def identity(expected=None):
    fingerprint(BASE, BASE_SHA)
    baseline = json.loads(BASE.read_bytes())
    prior = baseline["identity"]
    require(baseline["status"] == "PASS" and len(baseline["cases"]) == 16, "Incomplete baseline")
    require(Path(prior["candidate"]["path"]) == CONTROL, "Wrong cached product")
    control = locked(prior["candidate"])
    meta = CANDIDATE.parent/"build.json"
    meta_fp = fingerprint(meta)
    build = json.loads(meta.read_bytes())
    candidate = fingerprint(CANDIDATE, expected or build["binary_sha256"])
    require(build["engine"] == "duckdb" and build["reference_sha256"] == control["sha256"]
            and build["binary_sha256"] == candidate["sha256"] != control["sha256"]
            and build["input_build_sha256"] == locked(prior["candidate_build"])["sha256"], "Build identity mismatch")
    return dict(control=control, candidate=candidate, candidate_build=meta_fp), baseline


def command(binary, mode, folder, label, source, db, cpu, *, probe=False, fail=None):
    env = clean_env()
    env.pop("PB_FAIL_LEAF", None)
    env.update(INPUT_DEF=str(source), OUTPUT_DEF=str(folder/(label+".def")), EDADB_DB_PATH=str(db), PB_MODE=mode)
    if mode == "write":
        env["EDADB_DUCKDB_NESTED_ROOT"] = NET
    if probe or fail:
        env["LD_PRELOAD"] = str(OUT/"fault.so")
    if fail:
        env["PB_FAIL_LEAF"] = str(fail)
    log = folder/(label+".log")
    with log.open("x") as stream:
        proc = subprocess.run(["taskset", "-c", str(cpu), binary, "-script", HERE/"check.tcl"], cwd=folder,
                              env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=600)
    lines = log.read_text(errors="replace").splitlines()
    if mode != "native":
        require(lines.count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") == 1, f"Wrong engine/threads: {log}")
    if fail:
        require(proc.returncode > 0 and "PB_OK" not in lines and any("PB injected after successful Pin rect flush"
                in line for line in lines) and re.search(r'while executing\s+"edadb_write -edadb_db_path',
                "\n".join(lines)), f"Not the required Tcl fault: {log}")
    else:
        require(proc.returncode == 0 and lines.count("PB_OK") == 1, f"Product failed: {log}")
    return proc.returncode


def events(log, prefix):
    result = []
    for line in log.read_bytes().splitlines():
        if line.startswith(prefix.encode()):
            match = re.fullmatch(prefix+r"\t([^\t]+)\t([1-9]\d*)", line.decode())
            require(match, f"Malformed flush record: {log} {line}")
            result.append((match[1], int(match[2])))
    require(result, f"No flushes: {log}")
    return result


def totals(trace):
    counts = Counter()
    for table, count in trace:
        counts[table] += count
    return dict(counts)


def cache_case(name, baseline):
    case = baseline["cases"][name]
    folder = CACHE/name
    source = locked(baseline["identity"]["inputs"][name])
    native = locked(case["native"])
    graph = case["graph"]["native"]
    graph_log = folder/"native-graph.log"
    lines = graph_log.read_bytes().splitlines()
    trace = [line for line in lines if line.startswith((b"BACKLINK\t", b"VIRTUAL\t"))]
    require(lines.count(b"GRAPH PASS") == 1 and sum(line.startswith(b"BACKLINK\t") for line in trace)
            == graph["backlinks"] and len(trace) == graph["backlinks"] + graph["virtual"]
            and hashlib.sha256(b"\n".join(trace)+b"\n").hexdigest() == graph["trace_sha256"], f"Stale graph: {name}")
    db = folder/"candidate.db"
    ref = case["candidate"]["database"]
    require(Path(ref["path"]) == db and not Path(str(db)+".wal").exists(), f"Unverified cached db/WAL: {db}")
    return dict(source=source, native=native, native_graph=graph, native_graph_log=fingerprint(graph_log),
                graph_def=fingerprint(folder/"native-graph.def", native["sha256"]), control_db=locked(ref),
                control_flush_log=fingerprint(folder/"candidate-write.log"))


def verify_case(args, name, folder, cached, cpu, entry):
    source = Path(cached["source"]["path"])
    native = Path(cached["native"]["path"])
    expected = cached["native"]["sha256"]
    control = Path(cached["control_db"]["path"])
    candidate = folder/"candidate.db"
    command(CANDIDATE, "write", folder, "write", source, candidate, cpu, probe=True)
    command(CANDIDATE, "read", folder, "ordered", source, candidate, cpu)
    entry.update(ordered_def=fingerprint(folder/"ordered.def", expected), database=fingerprint(candidate),
                 graph=run_graph(args, folder, "candidate", source, expected, cpu))
    require(entry["graph"] == cached["native_graph"], f"Live graph differs: {name}")
    audit_pair(args, cpu, control, candidate, entry)
    sql = {table: diff[1] for table, diff in entry["tables"].items() if diff[1]}
    require({table for table in entry["tables"] if table.startswith(ROOT)} == set(PATHS), "Wrong Pin schema")
    before = events(Path(cached["control_flush_log"]["path"]), "NW_FLUSH")
    after = events(folder/"write.log", "PB_FLUSH")
    require(totals(before) == totals(after) == sql, f"SQL vs flush totals: {name}")
    require([row for row in after if row[0] not in PATHS] == [row for row in before if row[0] not in PATHS],
            f"Non-Pin flush distribution changed: {name}")
    root_count = def_count(native, "PINS")
    require([count for table, count in before if table == ROOT] == [1]*root_count, f"Control not per-Pin: {name}")
    require([row for row in after if row[0] in PATHS] == [(table, sql[table]) for table in PATHS]
            and sql[ROOT] == root_count and sum(sql[table] for table in PATHS) <= 2048, f"Pin batch/order: {name}")
    entry["pin_flush"] = {table: dict(control_sizes=[count for rel, count in before if rel == table],
                                     candidate_sizes=[sql[table]]) for table in PATHS}
    entry["write_log"] = fingerprint(folder/"write.log")


def stress_source(template, destination):
    text = template.read_text()
    pins, nets = def_count(template, "PINS"), def_count(template, "NETS")
    require(pins == 56 and "pb_extra_" not in text, "Unexpected stress seed")
    names = [f"pb_extra_{index:04d}" for index in range(1025-pins)]
    records = [f" - {name} + NET {name} + DIRECTION INPUT + USE SIGNAL\n"
               f" + LAYER met5 ( -10 -10 ) ( 10 10 ) + PLACED ( {1000+100*index} 1000 ) N ;\n"
               for index, name in enumerate(names)]
    for section, original, extras in (("PINS", pins, records),
            ("NETS", nets, [f"- {name} ( PIN {name} ) + USE SIGNAL ;\n" for name in names])):
        text, count = re.subn(rf"^{section}\s+{original}\s*;$", f"{section} {original+len(extras)} ;", text, flags=re.M)
        require(count == 1 and text.count("END "+section) == 1, f"Invalid DEF section: {section}")
        text = text.replace("END "+section, "".join(extras)+"END "+section)
    destination.write_text(text)
