"""Verify the current integrated iEDA executable and all DEF root families before timing."""
import fcntl
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import check
import cross_engine as cross


def identity():
    info = cross.identity()
    retained = cross.HERE / "fetch_once_results"
    prior = json.loads((retained / "gate.json").read_text())
    candidate = prior["identity"]["candidate"]
    build = Path(candidate["path"]).parent
    meta = json.loads((retained / "build.json").read_text())
    frozen = json.loads(Path(info["build"]["path"]).read_text())
    require = cross.require
    require(prior["status"] == "PASS" and candidate["sha256"] == meta["binary"] and
            meta["control"] == info["binary"]["sha256"], "unexpected integrated DuckDB binary")
    trailing_newline = {}
    for path, digest in {**frozen["sources"], **meta["delta"]}.items():
        current = check.HERE.parents[4] / path
        snapshot = build / "source" / path
        cross.common.fingerprint(snapshot, digest)
        if cross.common.sha(current) != digest:
            require(path == "src/database/edadb/idb/edadb_idb_schema.h" and
                    current.read_bytes() + b"\n" == snapshot.read_bytes(), f"changed source: {path}")
            trailing_newline[path] = cross.common.sha(current)
    info["live_trailing_newline_only"] = trailing_newline
    cross.common.fingerprint(build / "build.json", cross.common.sha(retained / "build.json"))
    info["products"]["duckdb"] = cross.common.fingerprint(build / "iEDA", meta["binary"])
    info["candidate_graph"] = cross.common.fingerprint(build / "graph", meta["graph"])
    info["candidate_build"] = cross.common.fingerprint(retained / "build.json")
    return info


def lock(stack):
    for name in cross.bench.LOCKS:
        handle = stack.enter_context(Path(f"/tmp/{name}.lock").open("rb"))
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def run(out):
    info = identity()
    check.pin.fingerprint(check.REFERENCE, check.REFERENCE_SHA)
    reference = json.loads(check.REFERENCE.read_text())
    cases = reference["cases"]
    raw = Path(tempfile.mkdtemp(prefix="sky130-macro-gate-"))
    out.mkdir(parents=True, exist_ok=False)
    args = SimpleNamespace(binary=info["products"]["duckdb"]["path"], graph=info["candidate_graph"]["path"],
                           phase="candidate", cli=info["sql_cli"]["path"], lefs=check.pin.lefs())
    def test(name):
        folder = raw / name
        folder.mkdir()
        result = {}
        check.trial(args, folder, cases[name], None, "single", result)
        query = cross.storage.Oracle(args.cli, info["cpu"], candidate=folder/"candidate.db")
        counts = {key: int(value) for key, value in query.counts("candidate", check.ROOTS).items()}
        cross.common.save(out / (name + ".json"), dict(**result, counts=counts))
        return name, counts
    with ExitStack() as stack, ThreadPoolExecutor(8) as pool:
        lock(stack)
        results = dict(pool.map(test, sorted(cases)))
    covered = {key: [name for name, counts in results.items() if counts[key]] for key in check.ROOTS}
    cross.require(all(covered.values()), f"unexercised roots: {covered}")
    cross.common.save(out / "gate.json", dict(status="PASS", raw=str(raw), products=info["products"],
                      graph=info["candidate_graph"], fixtures=results, nonempty=covered))
    print(f"PASS: {len(results)} native exports and graphs, {len(covered)} nonempty root families", flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
