"""Expected inputs and independent reference counts for the five-round read stops."""
import os
from pathlib import Path

DESIGN = os.environ.get("M9_DESIGN", "sb12")
if DESIGN not in ("sb12", "test10"):
    raise ValueError("M9_DESIGN must be sb12 or test10")
TEST10 = DESIGN == "test10"
RESULTS = Path(__file__).resolve().parent / "results"
ARCHIVE = RESULTS / ("ispd19-test10-layers" if TEST10 else "sb12-layers")
SQL_DIR = ARCHIVE / "paired" if TEST10 else ARCHIVE
INPUT_FILES = ("tech.lef", "15.t10.def") if TEST10 else ("tech.lef", "cells.lef", "floorplan.def")
MANIFEST = ARCHIVE / ("inputs.sha256" if TEST10 else "read-inputs.sha256")
INPUTS = {Path(name).name: value for value, name in
          (line.split() for line in MANIFEST.read_text().splitlines())}
ROWS = [int(line.split("\t")[1]) for line in (SQL_DIR / "queries.tsv").read_text().splitlines()]
ROUTE_FIELDS = ("wires", "segments", "via_refs", "virtual_points", "points")
if TEST10:
    NATIVE = "aece6252030b08d49082ea98267819ec56dabe33c31f85c56c12d567aef96bee"
    QUERY_HASH = {
        "sqlite": "8fd999ebd3690c93f225e3637a811a8653fe8e80d3d138c442979da0f48e58c6",
        "duckdb": "8d585aa1f5033d1435efd7433be034a7589d67063ac8d6a4b6a02fd8f9e94755",
    }
    INSTANCE_SQL, PIN_SQL = 12, 31
    INSTANCES, NETS, REFS, IO, VIAS = 899404, 895253, 3954278, 3221, 12
    ROUTES = (895075, 30315719, 12617530, 0, 43966661)
    ROW_COUNT, CELLS, NULLS, STRING_BYTES = 93571096, 748963075, 138557632, 1168853065
    DIGEST = 6390469076413214917
else:
    NATIVE = INPUTS["native.def"]
    QUERY_HASH = {
        "sqlite": "150db7af7fa0d3b3d56ade0ed071ee05317611fd22c0452457eecc5399d774d1",
        "duckdb": "9abf4c4c0d1de4d7bcce851b31adacb5285de7ba19c6ad58f149f8bb9ab1c964",
    }
    INSTANCE_SQL, PIN_SQL = 13, 33
    INSTANCES, NETS, REFS, IO, VIAS = 1287037, 1293413, 4767082, 5908, 297
    ROUTES = (0,) * 5
    ROW_COUNT, CELLS, NULLS, STRING_BYTES = 7485660, 56551710, 10548966, 116418636
    DIGEST = 4619646822927761380

if (sum(ROWS), ROWS[INSTANCE_SQL - 1], ROWS[PIN_SQL - 1]) != (ROW_COUNT, INSTANCES, REFS):
    raise ValueError("unexpected SQL reference counts")
if TEST10 and tuple(ROWS[PIN_SQL:]) != ROUTES:
    raise ValueError("unexpected routed Net reference counts")
