"""Harness checks only; never launch iEDA. BENCH_TEST_PROBES=1 adds a disposable DuckDB probe check."""
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
import bench


class HarnessTest(unittest.TestCase):
    def test_group_barrier(self):
        available = sorted(os.sched_getaffinity(0))
        if len({bench.barrier.topology(cpu) for cpu in available}) < 10:
            self.skipTest("requires staging cores")
        cpu = available[-1]
        setup, _ = bench.barrier.allocate(cpu, 8)
        child = """
import os, sys, threading
stop = threading.Event()
thread = threading.Thread(target=stop.wait, daemon=True)
thread.start()
assert len(os.sched_getaffinity(0)) == 1
os.write(int(os.environ["PAIRS_READY_FD"]), b"R")
assert sys.stdin.readline().strip() == "GO"
target = {int(sys.argv[1])}
assert os.sched_getaffinity(0) == os.sched_getaffinity(thread.native_id) == target
stop.set()
thread.join()
"""
        with tempfile.TemporaryDirectory(prefix="barrier-", dir=bench.HERE / "bench-work") as directory:
            jobs = []
            for idx, setup_cpu in enumerate(setup):
                folder = Path(directory) / str(idx)
                folder.mkdir()
                jobs.append((folder, setup_cpu, bench.common.environment()))
            receipts = bench.barrier.wave([sys.executable, "-B", "-c", child, str(cpu)], jobs, "mock", cpu)
            barriers = {row["barrier_ns"] for row in receipts}
            self.assertEqual(len(barriers), 1)
            self.assertLessEqual(max(row["ready_observed_ns"] for row in receipts), min(barriers))
            last = min(barriers)
            for row in receipts:
                self.assertGreaterEqual(row["pinned_threads"], 2)
                self.assertLessEqual(last, row["release_ns"])
                last = row["exit_ns"]
            with self.assertRaises(RuntimeError):
                bench.barrier.wave([sys.executable, "-B", "-c", "raise SystemExit(3)"], jobs[:2], "abort", cpu)

    def test_schedule_and_positions(self):
        for layouts in (list(bench.SELECTORS), ["all", "mixed"]):
            for design_idx in (0, 1):
                positions = Counter()
                for block in range(1, 5):
                    order = list(bench.schedule(block, design_idx, layouts))
                    self.assertCountEqual(order, [(role, *cell) for role in layouts for cell in bench.CELLS])
                    for pos, treatment in enumerate(order):
                        positions[treatment, pos % len(layouts)] += 1
                self.assertEqual(len(positions), len(bench.CELLS) * len(layouts) ** 2)
                self.assertLessEqual(max(positions.values()) - min(positions.values()), 1)
        anchored = list(bench.schedule(1, 0, list(bench.SELECTORS), anchor=True))
        self.assertEqual(len(anchored), 9)
        self.assertEqual([entry for entry in anchored if entry[0] == "rel"], [("rel", "split", 16)])

    def test_write_only_settings(self):
        inherited = dict(EDADB_DUCKDB_NESTED_ROOT="unexpected", IEDA_EDADB_SNAPSHOT_TXN="split",
                         BENCH_CHECKPOINT_MIB="999", LD_PRELOAD="/unwanted", NI_FAIL_PIN_FLUSH="1")
        with patch.dict(os.environ, inherited):
            for mode in ("write", "read", "native"):
                for layout, selector in bench.SELECTORS.items():
                    env = bench.environment(bench.HERE, {"path": "fixture"}, mode, layout, "single", 1, "probe.so")
                    self.assertEqual(env.get("EDADB_DUCKDB_NESTED_ROOT"), selector if mode == "write" else None)
                    self.assertEqual(env.get("IEDA_EDADB_SNAPSHOT_TXN"), "single" if mode == "write" else None)
                    self.assertEqual(env.get("LD_PRELOAD"), "probe.so" if mode == "write" else None)
                    self.assertEqual(env.get("BENCH_CHECKPOINT_MIB"), "1" if mode == "write" else None)
                    self.assertNotIn("NI_FAIL_PIN_FLUSH", env)

    def test_gate_is_specific(self):
        stamp = {"path": "fake", "sha256": "hash"}
        inputs = {"filler": dict(sha256="source", native_export_sha256="native")}
        row = dict(status="PASS", write_env={}, source=dict(sha256="source"), native_sha256="native",
                   catalog=dict(tables=bench.ROOTS, payloads=bench.COLLECTIONS), ordered={"def": {"sha256": "native"}})
        gate = dict(status="PASS", phase="candidate", binary=stamp, build=stamp,
                    cases={"filler": row, "rollback-single": {"status": "PASS"}, "rollback-split": {"status": "PASS"}})
        bench.accepted(gate, stamp, stamp, inputs)
        for change in ({"phase": "preflight"}, {"status": "RUNNING"}, {"binary": {}}, {"build": {}}):
            with self.assertRaises(ValueError):
                bench.accepted(gate | change, stamp, stamp, inputs)
        wrong = deepcopy(gate)
        wrong["cases"]["filler"]["ordered"]["def"]["sha256"] = "raw_def"
        with self.assertRaises(ValueError):
            bench.accepted(wrong, stamp, stamp, inputs)

    def test_receipts_and_reduction(self):
        lines = ["BENCH_CHECKPOINT\t1.0 MiB", "BENCH_TXN\tBEGIN TRANSACTION;", "BENCH_TXN\tCOMMIT;"]
        bench.write_receipt(lines, "single", 1)
        bench.write_receipt(lines + lines[1:], "split", 1)
        for txn, mib in (("split", 1), ("single", 16)):
            with self.assertRaises(ValueError):
                bench.write_receipt(lines, txn, mib)
        rows = [dict(design="fixture", command="write", txn="single", mib=1, layout=role, block=block,
                     tcl_ms=value, release_to_exit_ms=value)
                for block, values in enumerate(((1000, 1), (1, 2), (8, 4), (2, 4), (100, 100)))
                for role, value in zip(("all", "mixed"), values)]
        summary = bench.summarize(rows)
        self.assertEqual(summary["paired"][0]["median_ratio"], 0.75)
        self.assertTrue(all(row["n"] == 4 for row in summary["cells"]))

    @unittest.skipUnless(os.getenv("BENCH_TEST_PROBES") == "1", "optional: compile probes and use duck-sql only")
    def test_duckdb_probes(self):
        ref = bench.workloads()
        with tempfile.TemporaryDirectory(prefix="synthetic-", dir=bench.HERE / "bench-work") as directory:
            folder = Path(directory)
            probes = bench.probes(folder, True)
            preload = ":".join(item["path"] for item in probes)
            for mib in (1, 16):
                case = folder / str(mib)
                case.mkdir()
                env = bench.environment(case, ref["inputs"]["filler"], "write", "all", "single", mib, preload)
                def sql(path, query):
                    return subprocess.run([ref["cli"]["path"], path, query], cwd=case, env=env,
                                          check=True, text=True, capture_output=True).stderr.splitlines()
                self.assertEqual(sql(":memory:", "SET threads = 1"), [f"BENCH_CHECKPOINT\t{mib}.0 MiB"])
                self.assertEqual(sql(":memory:", "BEGIN TRANSACTION;"), ["BENCH_TXN\tBEGIN TRANSACTION;"])
                db = case / "design.db"
                counts = bench.sync_counts(sql(db, "CREATE TABLE tiny AS SELECT 42 AS n"), db)
                self.assertGreater(counts["total_sync"], 0)


if __name__ == "__main__":
    unittest.main()
