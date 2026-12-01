import argparse
import hashlib
from pathlib import Path
import sqlite3
import subprocess


def verify(route, path, duck_sql):
    if not path.is_file():
        raise ValueError(f"missing output: {path}")
    if route == "duckdb":
        sql = ("SELECT typeof(payload) || ':' || octet_length(payload)::VARCHAR || ':' || "
               "sha256(payload) FROM snapshot")
        rows = subprocess.check_output([duck_sql, path, sql], text=True).splitlines()
        if len(rows) != 1:
            raise ValueError(f"expected one BLOB, found {len(rows)} rows")
        kind, size, digest = rows[0].split(":")
        if kind != "BLOB":
            raise ValueError(f"bad SQL type: {kind}")
        return int(size), digest
    if route == "sqlite":
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            [(payload,)] = conn.execute("SELECT payload FROM snapshot")
        finally:
            conn.close()
        if not isinstance(payload, bytes):
            raise ValueError("expected BLOB")
    else:
        payload = path.read_bytes()
    return len(payload), hashlib.sha256(payload).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("route", choices=("close", "fsync", "sqlite", "duckdb"))
    parser.add_argument("path", type=Path)
    parser.add_argument("duck_sql", type=Path)
    args = parser.parse_args()
    print(*verify(args.route, args.path.resolve(), args.duck_sql), sep="\t")
