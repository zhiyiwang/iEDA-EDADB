"""Copy the eight SQLite Net tables for the names from sample_ordered_nets."""
from pathlib import Path
import sqlite3
import sys

source, names, output = map(Path, sys.argv[1:])
keys = names.read_text().splitlines()
if not keys or output.exists():
    raise ValueError("expected Net names and a new database path")
connection = sqlite3.connect(output, uri=True)
connection.execute("ATTACH ? AS original", (source.resolve(strict=True).as_uri() + "?mode=ro",))
connection.execute("CREATE TEMP TABLE selected(name TEXT PRIMARY KEY)")
connection.executemany("INSERT INTO selected VALUES (?)", [(name,) for name in keys])
schema = connection.execute("""
    SELECT type, name, sql FROM original.sqlite_master
    WHERE (tbl_name='iNetSD' OR tbl_name GLOB 'iNetSD__*') AND sql IS NOT NULL
    ORDER BY type DESC, rowid
""").fetchall()
if sum(kind == "table" for kind, _, _ in schema) != 8:
    raise ValueError("expected all eight Net tables")
for kind, name, ddl in schema:
    connection.execute(ddl)
    if kind == "table":
        column = "_net_name_sd" if name == "iNetSD" else "iNetSD__net_name_sd"
        table = '"' + name.replace('"', '""') + '"'
        count = connection.execute(f'INSERT INTO main.{table} SELECT * FROM original.{table} '
                                   f'WHERE "{column}" IN (SELECT name FROM selected) ORDER BY rowid').rowcount
        print(name, count, sep="\t", flush=True)
if connection.execute("SELECT count(*) FROM main.iNetSD").fetchone()[0] != len(keys):
    raise ValueError("missing Net in source")
if connection.execute("PRAGMA main.foreign_key_check").fetchone():
    raise ValueError("inconsistent sampled Net tables")
connection.commit()
connection.close()
