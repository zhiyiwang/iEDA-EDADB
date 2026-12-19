"""Check native output, graph backlink oracle, and physical query executions per path."""
from collections import Counter
from pathlib import Path
import csv
import hashlib
import re
import sqlite3
import sys

work = Path(sys.argv[1])
paths = list(csv.reader((work / "paths.tsv").open(), delimiter="\t"))
database = sqlite3.connect((work / "sqlite/design.db").resolve().as_uri() + "?mode=ro", uri=True)
observed = {}
scan_order = {}
parent_only = {
    "iNetSD__instance_pin_list_sd_iNetPinRef",
    "iNetSD__wire_list_sd_iRegWireSD__segment_list_sd_iRegWireSegSD__point_list_sd_iCoordSD",
    "iNetSD__wire_list_sd_iRegWireSD__segment_list_sd_iRegWireSegSD__via_ref_list_sd_iRegViaRef",
}
assert parent_only <= {table for table, _, _ in paths}
native = (work / "sqlite/native.def").read_bytes()
for backend in ("sqlite", "duckdb"):
    folder = work / backend
    assert (folder / "native.def").read_bytes() == native
    for mode in ("native", "ordered", "lookup"):
        log = (folder / (mode + "-graph.log")).read_text().splitlines()
        assert "GRAPH PASS" in log and (folder / (mode + "-graph.def")).read_bytes() == native
        links = [line for line in log if line.startswith(("BACKLINK\t", "VIRTUAL\t"))]
        assert any(line.startswith("BACKLINK\t") for line in links)
        assert any(line.startswith("VIRTUAL\t") for line in links)
        if mode == "native":
            reference = links
            continue
        assert links == reference, (backend, mode, "pin back-references")
        statements = Counter(line.split("\t", 1)[1] for line in log if line.startswith("PATH_SQL\t"))
        counts = Counter()
        for sql, count in statements.items():
            table = re.search(r' FROM "([^"]+)"', sql)
            if table:
                counts[table[1]] += count
        for table, rows, keys in paths:
            assert counts[table] > 0, (mode, table)
            if mode == "ordered":
                assert counts[table] == 1, (backend, table, counts[table])
                statement, = [sql for sql in statements if f' FROM "{table}"' in sql]
                sort = statement.split(" ORDER BY ")[1].split(", ")
                order = [part.split('"')[1] for part in sort]
                if table in parent_only:
                    assert order == keys.split(","), (backend, table, order)
                    scan_order[table] = "none"
                else:
                    assert order[:-1] == keys.split(",")
                    assert scan_order.setdefault(table, order[-1]) == order[-1], (backend, table)
            else:
                assert all(" WHERE " in sql for sql in statements if f' FROM "{table}"' in sql)
        observed[backend, mode] = counts
        print(backend, mode, "child runs", sum(counts[t] for t, _, _ in paths), "all selects",
              sum(statements.values()), "extra root rowid reads", sum(n for sql,n in statements.items()
              if "order by rowid" in sql.lower()), "backlinks/virtual points", len(links))

def semantics(table):
    if "___edadb_primitive_vector" in table:
        role = ("existing IO pin" if "io_pin" in table else "existing instance" if "instance_name" in table
                else "position in owned point vector" if "virtual_point" in table
                else "existing layout layer" if "layer_name" in table else "pin-name pattern, resolves existing pins")
        return "__edadb_vec_idx", role
    if table.endswith("PinRef"):
        return "_order_sd", "existing instance pin"
    if table.endswith("ViaRef"):
        return "_order_sd", "via definition lookup, owned placed copy + point index"
    return "_vec_idx", "owned child geometry/object"

with (work / "coverage.tsv").open("w") as stream:
    writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
    writer.writerow(("physical_path", "rows", "max_siblings", "full_parent_fk", "sql_order_after_fk", "member_order", "meaning",
                     "sqlite_lookup", "sqlite_ordered", "duckdb_lookup", "duckdb_ordered"))
    for table, rows, keys in paths:
        siblings, = database.execute(f'SELECT max(n) FROM (SELECT count(*) n FROM "{table}" GROUP BY {keys})').fetchone()
        position, meaning = semantics(table)
        assert position in [col[1] for col in database.execute(f'PRAGMA table_info("{table}")')], table
        if (work / "sqlite/seed.log").exists():
            assert siblings >= 2, table
        writer.writerow((table, rows, siblings, keys, scan_order[table], position, meaning,
                         *(observed[backend, mode][table] for backend in ("sqlite", "duckdb")
                           for mode in ("lookup", "ordered"))))
print("native DEF sha256", hashlib.sha256(native).hexdigest())
