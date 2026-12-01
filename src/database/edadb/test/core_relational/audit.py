"""Independent read-only DuckDB oracle. Keep each direction and each table visible."""
import subprocess

CLI = "/tmp/net-identity.WmD1Nx/duck-sql"
CATALOGS = {
    "duckdb_columns()": "schema_name,table_name,column_index,column_name,data_type,is_nullable,column_default",
    "duckdb_constraints()": "schema_name,table_name,constraint_type,constraint_text",
    "duckdb_indexes()": "schema_name,table_name,index_name,is_unique,expressions",
}


def query(databases, sql):
    setup = "SET threads=1; "
    for alias, path in databases.items():
        if not path.is_file():
            raise FileNotFoundError(path)
        quoted = str(path.resolve()).replace("'", "''")
        setup += f"ATTACH '{quoted}' AS {alias} (READ_ONLY); "
    return subprocess.check_output(["taskset", "-c", "2", CLI, ":memory:", setup + sql],
                                   text=True, timeout=180).splitlines()


def names(database):
    return query({"db":database}, "SELECT table_name FROM duckdb_tables() WHERE database_name='db' ORDER BY 1")


def compare(before, after, empty=False):
    tables = names(before)
    if len(tables) != 41 or "iNetSD" not in tables or "Net" in tables or tables != names(after):
        raise ValueError("Expected matching full relational schemas (41 tables, no nested Net)")
    dbs = {"old":before, "newdb":after}
    for catalog, fields in CATALOGS.items():
        projections = [f"SELECT {fields} FROM {catalog} WHERE database_name='{alias}'" for alias in dbs]
        if any(query(dbs, left+" EXCEPT ALL "+right) for left,right in (projections,projections[::-1])):
            raise ValueError(f"Catalog differs: {catalog}")
    statements = []
    for table in tables:
        identifier = '"'+table.replace('"','""')+'"'
        old, new = [f"SELECT * FROM {alias}.main.{identifier}" for alias in dbs]
        counts = [f"(SELECT count(*) FROM ({stmt}))" for stmt in
                  ([old,new] if empty else [old,new,old+" EXCEPT ALL "+new,new+" EXCEPT ALL "+old])]
        statements.append("SELECT concat_ws(chr(9),'"+table+"',"+",".join(counts)+")")
    rows = {row[0]:list(map(int,row[1:])) for line in query(dbs," UNION ALL ".join(statements))
            for row in [line.split("\t")]}
    if set(rows) != set(tables):
        raise ValueError("Incomplete table audit")
    return rows


def validate(rows, empty=False):
    if empty:
        return all(after == 0 for _,after in rows.values())
    return rows["iNetSD"][:2] == [677,677] and rows["iInstSD"][:2] == [2604,2604] and all(
        old == new and removed == added == 0 for old,new,removed,added in rows.values())
