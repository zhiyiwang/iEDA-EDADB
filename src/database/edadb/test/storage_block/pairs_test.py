"""Exercise the clock, protocol and pairing with Tcl stand-ins, never iEDA."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pairs


class FormalPairsTest(unittest.TestCase):
    def test_process_boundary(self):
        popen = subprocess.Popen

        def tcl_popen(argv, **kwargs):
            self.assertEqual(argv[-2], "-script")
            return popen([*argv[:3], "tclsh", argv[-1]], **kwargs)

        with tempfile.TemporaryDirectory() as tmp, patch.object(subprocess, "Popen", side_effect=tcl_popen):
            folder = Path(tmp)
            scripts = folder / "DB_script"
            scripts.mkdir()
            (scripts / "db_path_setting.tcl").touch()
            (scripts / "db_init_lef.tcl").touch()
            mock = ('proc def_init {args} {}\nproc def_save {args} {close [open $::env(OUTPUT_DEF) w]}\n'
                    'proc operation {} {puts "EDADB_BENCH_CONFIG\\tduckdb\\tthreads\\t1"; after 2}\n'
                    'proc edadb_write {args} {operation}\nproc edadb_read {args} {operation}\n'
                    'proc flow_exit {} {after 20; exit 0}\n')
            for gated in (False, True):
                text = pairs.bench.TCL.read_text()
                driver = folder / "driver.tcl"
                driver.write_text(mock + (pairs.completion_driver(text) if gated else text))
                for mode in pairs.bench.COMMANDS:
                    label = f"{gated}-{mode}"
                    export = folder / (label + ".def")
                    env = dict(pairs.bench.environment(), INPUT_DEF="stand-in", DESIGN_TCL_SCRIPT_DIR=tmp,
                               EDADB_DB_PATH="stand-in", PERF_MODE=mode, OUTPUT_DEF=str(export))
                    result = pairs.execute("stand-in", driver, folder, label, env, min(os.sched_getaffinity(0)), gated)
                    self.assertEqual(export.exists(), not gated and mode == "read")
                    self.assertGreater(result["peak_rss_kib"], 0)
                    if gated:
                        self.assertGreater(result["release_to_exit_ms"], result["tcl_ms"] + 15)
                    else:
                        self.assertIsNone(result["release_to_exit_ms"])
            driver.write_text("exit 1\n")
            with self.assertRaisesRegex(RuntimeError, "before command entry"):
                pairs.execute("stand-in", driver, folder, "early_failure", env, min(os.sched_getaffinity(0)), True)

    def test_denominators_and_order(self):
        self.assertEqual(pairs.settings(None), {})
        self.assertEqual(pairs.settings(None, True), {"EDADB_DUCKDB_THREADS": "1"})
        self.assertEqual(pairs.settings(65536), {"EDADB_DUCKDB_BLOCK_SIZE": "65536"})
        for design in pairs.bench.DESIGNS:
            orders = [pairs.bench.order(index, design) for index in range(1, 7)]
            self.assertEqual(orders.count(pairs.ROLES), 3)
            self.assertTrue(all(left == right[::-1] for left, right in zip(orders, orders[1:])))
        rows = [dict(design="filler", pair=1, sample="formal", route=role, lane=lane, command=command, ms=ms)
                for role, ms in zip(pairs.ROLES, (12, 8)) for lane in pairs.LANES for command in pairs.bench.COMMANDS]
        paired = pairs.paired_rows(rows)
        self.assertEqual(len(paired), 6)
        for row in paired:
            self.assertEqual(row["A_over_B"], 1.5)
            self.assertEqual(row["B_ms"], 16 if row["command"] == "write+read" else 8)
            self.assertAlmostEqual(row["reduced_fraction_of_A"], 1 / 3)

    def test_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = Path(tmp) / "gate.json"
            args = argparse.Namespace(gate=gate)
            roles = {key: dict(binary={"sha256": key}, build={"sha256": "build"}, expected_block_bytes=size)
                     for key, size in zip(pairs.ROLES, (262144, 262144))}
            roles["control"]["env"] = {}
            roles["candidate"]["env"] = pairs.settings(None, True)
            info = dict(roles=roles, inputs={"filler": dict(sha256="def", native_export_sha256="native")})
            with patch.object(pairs, "GATE", gate):
                with self.assertRaisesRegex(ValueError, "Missing product gate"):
                    pairs.check_gate(args, info)
                record = dict(phase="check", status="PASS", candidate_build=roles["candidate"]["build"],
                              control_sha256="control", candidate_sha256="candidate", block_size=262144,
                              candidate_env=pairs.settings(None, True),
                              default_block_size=262144, cases=dict(filler=dict(status="PASS",
                              source={"sha256": "def"}, native_def={"sha256": "native"})))
                gate.write_text(json.dumps(record))
                self.assertEqual(pairs.check_gate(args, info)["gate"]["path"], str(gate))
                gate.write_text(json.dumps(dict(record, block_size=16384)))
                with self.assertRaisesRegex(ValueError, "block size"):
                    pairs.check_gate(args, info)
                gate.write_text(json.dumps(dict(record, status="FAIL")))
                with self.assertRaisesRegex(ValueError, "not PASS"):
                    pairs.check_gate(args, info)
                gate.write_text(json.dumps(dict(record, candidate_env={})))
                with self.assertRaisesRegex(ValueError, "environment"):
                    pairs.check_gate(args, info)


if __name__ == "__main__":
    unittest.main()
