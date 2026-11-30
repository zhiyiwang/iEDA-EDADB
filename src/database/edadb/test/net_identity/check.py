"""Ordinary Net identity and delivery order on a disposable Sky130 database."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess


def require(condition, message):
    if not condition:
        raise ValueError(message)


def integer_key_control(sql, duck):
    if duck:
        sql("CREATE SEQUENCE net_seq")
    key = "BIGINT PRIMARY KEY DEFAULT nextval('net_seq')" if duck else "INTEGER PRIMARY KEY"
    sql(f"CREATE TABLE net(id {key}, name TEXT NOT NULL UNIQUE, pos INTEGER NOT NULL)")
    sql("CREATE TABLE wire(parent BIGINT NOT NULL REFERENCES net(id))")
    sql("INSERT INTO net(name,pos) VALUES ('Z',0),('A',1)")
    original = sql("SELECT id FROM net WHERE name='Z'")
    sql("INSERT INTO wire SELECT id FROM net WHERE name='Z'")
    sql("UPDATE net SET pos=1-pos")
    try:
        sql("UPDATE net SET name='renamed' WHERE name='Z'")
        surviving_name = "renamed"
    except subprocess.CalledProcessError as error:
        if not duck or "foreign key constraint" not in error.stderr.lower():
            raise
        surviving_name = "Z"
    sql("UPDATE net SET name='free_net' WHERE name='A'")
    sql("INSERT INTO net(name,pos) VALUES ('new',2)")
    require(sql(f"SELECT id FROM net WHERE name='{surviving_name}'") == original, "old identity changed")
    require(sql("SELECT name FROM wire JOIN net ON parent=id") == [surviving_name], "orphan or wrong parent")
    require(sql("SELECT name FROM net ORDER BY pos") == ["free_net", surviving_name, "new"], "wrong delivery order")
    require(sql("SELECT name FROM net ORDER BY id") == [surviving_name, "free_net", "new"], "unexpected ID order")
    print("Integer-key SQL control: referenced rename " +
          ("succeeded" if surviving_name == "renamed" else "rejected by FK; old ID and name retained"), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=("sqlite", "duckdb"))
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--duck-sql", type=Path)
    args = parser.parse_args()
    duck = args.backend == "duckdb"
    if duck and not args.duck_sql:
        parser.error("DuckDB requires --duck-sql (build duck_sql.cpp)")
    root = Path(__file__).resolve().parents[5]
    workspace = root / "scripts/design/sky130_gcd"
    source = workspace / "result/iPL_filler_result.def"
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    database = output / "design.db"
    env = dict(os.environ, WORKSPACE=str(workspace), DESIGN_TOP="gcd",
               FOUNDRY_DIR=str(root / "scripts/foundry/sky130"), CONFIG_DIR=str(workspace / "iEDA_config"),
               TCL_SCRIPT_DIR=str(workspace / "script"), DESIGN_TCL_SCRIPT_DIR=str(workspace / "script"),
               NETLIST_FILE="/dev/null", SDC_FILE="/dev/null", SPEF_FILE="/dev/null",
               EDADB_DB_PATH=str(database), EDADB_STAGE_TIMING="0", EDADB_BENCH_DUCKDB_THREADS="1")

    def run(phase, label, input_def, mode="lookup"):
        settings = dict(env, PERF_MODE=phase, INPUT_DEF=str(input_def), OUTPUT_DEF=str(output / (label + ".def")),
                        IEDA_EDADB_READ_MODE=mode)
        with (output / (label + ".log")).open("w") as log:
            subprocess.run([args.binary.resolve(), "-script", root / "scripts/edadb/performance/benchmark.tcl"],
                           cwd=output, env=settings, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)

    def sql(statement, path=database):
        command = ([args.duck_sql.resolve(), path, statement] if duck else
                   ["sqlite3", "-batch", "-bail", "-cmd", "PRAGMA foreign_keys=ON", path, statement])
        return subprocess.check_output(command, text=True, stderr=subprocess.PIPE).splitlines()

    integer_key_control(lambda query: sql(query, output / "control.db"), duck)
    run("write", "write", source)
    first, second = "ctrl$a_mux_sel[0]", "ctrl$a_mux_sel[1]"
    wire = "iNetSD__wire_list_sd_iRegWireSD"
    parent = "iNetSD__net_name_sd"
    if duck:
        pk = sql("SELECT constraint_column_names[1] FROM duckdb_constraints() "
                 "WHERE table_name='iNetSD' AND constraint_type='PRIMARY KEY' AND len(constraint_column_names)=1")
        fk = sql(f"SELECT constraint_column_names[1] || ':' || referenced_table || ':' || referenced_column_names[1] "
                 f"FROM duckdb_constraints() WHERE table_name='{wire}' AND constraint_type='FOREIGN KEY'")
    else:
        pk = sql("SELECT name FROM pragma_table_info('iNetSD') WHERE pk>0 ORDER BY pk")
        fk = sql(f"""SELECT "from" || ':' || "table" || ':' || "to" FROM pragma_foreign_key_list('{wire}')""")
    require(pk == ["_net_name_sd"] and fk == [parent + ":iNetSD:_net_name_sd"], (pk, fk))
    names = "SELECT _net_name_sd FROM iNetSD ORDER BY _order_sd"
    old = sql(names)
    require(len(old) == 677 and old[:2] == [first, second], "unexpected fixture")
    children = f"SELECT {parent} || ':' || primary_key FROM {wire} ORDER BY {parent}, primary_key"
    before = sql(children)
    require(all(any(row.startswith(name + ":") for row in before) for name in old[:2]), "missing routed Net")
    added = "NET_IDENTITY_NEW"
    sql(f"""BEGIN; UPDATE iNetSD SET _order_sd=1-_order_sd WHERE _order_sd IN (0,1);
        UPDATE iNetSD SET _weight_sd=17 WHERE _net_name_sd='{first}';
        INSERT INTO iNetSD (_net_name_sd,_order_sd,_original_net_name_sd,_connect_type_sd,_source_type_sd,
            _weight_sd,_xtalk_sd,_fix_bump_sd,_frequency_sd)
        SELECT '{added}',677,_original_net_name_sd,_connect_type_sd,_source_type_sd,
            0,_xtalk_sd,_fix_bump_sd,_frequency_sd FROM iNetSD WHERE _net_name_sd='{first}'; COMMIT;""")
    require(sql(names) == [second, first, *old[2:], added] and sql(children) == before, "changed identity or FK")

    original = source.read_text()
    prefix, section = original.split("NETS 677 ;\n")
    body, suffix = section.split("END NETS\n")
    records = re.findall(r"^- .*?(?=^- |\Z)", body, re.M | re.S)
    require(len(records) == 677 and "".join(records) == body, "unexpected DEF NETS layout")
    require(records[0].count("  + USE SIGNAL") == 1, "unexpected Net properties")
    records[0] = records[0].replace("  + USE SIGNAL", "  + WEIGHT 17\n  + USE SIGNAL")
    records[0], records[1] = records[1], records[0]
    expected_input = output / "changed-input.def"
    expected_input.write_text(prefix + "NETS 678 ;\n" + "".join(records) + f"- {added}\n  + USE SIGNAL\n ;\nEND NETS\n" + suffix)
    run("native", "native", expected_input)
    expected = (output / "native.def").read_bytes()
    require(b"  + WEIGHT 17" in expected and added.encode() in expected, "native oracle omitted mutation")
    for mode in ("lookup", "ordered"):
        run("read", mode, source, mode)
        require((output / (mode + ".def")).read_bytes() == expected, mode + " differs from native")
    print(f"{args.backend}: 677 -> 678 Nets; {len(before)} Wire keys unchanged; native=lookup=ordered "
          f"sha256={hashlib.sha256(expected).hexdigest()}", flush=True)


if __name__ == "__main__":
    main()
