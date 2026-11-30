"""Build two disposable DB copies: reverse every FK table but not the root row order."""
from pathlib import Path
import sqlite3
import subprocess
import sys

work, duck_sql = [Path(arg).resolve() for arg in sys.argv[1:]]
source = sqlite3.connect((work / "sqlite/design.db").as_uri() + "?mode=ro", uri=True)
tables = source.execute("SELECT name,sql FROM sqlite_schema WHERE type='table' ORDER BY length(name)").fetchall()
paths = {}
for name, ddl in tables:
    keys = source.execute('SELECT "from" FROM pragma_foreign_key_list(?) ORDER BY seq', (name,)).fetchall()
    if keys:
        count = source.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
        assert count > 0, name
        paths[name] = (count, ",".join(key for key, in keys))
assert len(tables) == 41 and len(paths) == 26

def copy_sql(name):
    order = "DESC" if name in paths else "ASC"
    return f'INSERT INTO "{name}" SELECT * FROM src."{name}" ORDER BY rowid {order};'

def mismatch_sql(name):
    order = "DESC" if name in paths else "ASC"
    return f'''SELECT count(*) FROM (
        SELECT row_number() OVER (ORDER BY rowid {order}), * FROM src."{name}"
        EXCEPT SELECT row_number() OVER (ORDER BY rowid), * FROM "{name}")'''

for backend in ("sqlite", "duckdb"):
    folder = work / backend
    target = folder / "reverse.db"
    if target.exists():
        raise FileExistsError(target)
    attach = "ATTACH '" + str(folder / "design.db").replace("'", "''") + "' AS src"
    if backend == "sqlite":
        with sqlite3.connect(target) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(attach)
            for name, ddl in tables:
                db.execute(ddl)
                db.execute(copy_sql(name))
                assert db.execute(mismatch_sql(name)).fetchone() == (0,), name
            for ddl, in source.execute("SELECT sql FROM sqlite_schema WHERE type='index' AND sql IS NOT NULL"):
                db.execute(ddl)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
    else:
        sql = attach + " (READ_ONLY); COPY FROM DATABASE src TO reverse (SCHEMA);"
        sql += "".join(copy_sql(name) for name, ddl in tables)
        subprocess.run([duck_sql, target, sql], check=True)
        differences = subprocess.check_output([duck_sql, target, attach + " (READ_ONLY);" +
            " UNION ALL ".join(mismatch_sql(name) for name, ddl in tables)], text=True).splitlines()
        assert differences == ["0"] * len(tables), differences
        for name, (count, keys) in paths.items():
            query = f"""SELECT count(*) || ':' || (SELECT array_to_string(constraint_column_names, ',')
                FROM duckdb_constraints() WHERE table_name='{name}' AND constraint_type='FOREIGN KEY') FROM "{name}" """
            actual = subprocess.check_output([duck_sql, target, query], text=True).strip()
            assert actual == f"{count}:{keys}", (name, actual)
with (work / "paths.tsv").open("w") as out:
    for name, (count, keys) in sorted(paths.items()):
        print(name, count, keys, sep="\t", file=out)
