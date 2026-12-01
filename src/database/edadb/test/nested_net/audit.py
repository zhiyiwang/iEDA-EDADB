"""Compare physical records independently of the C++ Shadow codec and DEF output."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess

parser=argparse.ArgumentParser()
parser.add_argument("folder",type=Path)
parser.add_argument("duck_sql",type=Path)
parser.add_argument("--round",type=int,default=6)
parser.add_argument("--production-sqlite",type=Path)
parser.add_argument("--nested-route",choices=("nested","nested-single"),default="nested")
args=parser.parse_args()
database=lambda route: args.folder/f"{args.round}-{route}.db"
def duck_rows(route,sql):
    raw=subprocess.check_output([args.duck_sql,database(route),sql],text=True)
    return [json.loads(line) for line in raw.splitlines()]

root="iNetSD"
wire=root+"__wire_list_sd_iRegWireSD"
segment=wire+"__segment_list_sd_iRegWireSegSD"
io=root+"__io_pin_name_list_sd___edadb_primitive_vector"
pin=root+"__instance_pin_list_sd_iNetPinRef"
point=segment+"__point_list_sd_iCoordSD"
via=segment+"__via_ref_list_sd_iRegViaRef"
virtual=segment+"__virtual_point_index_list_sd___edadb_primitive_vector"
rows={key:[] for key in [root,io,pin,wire,segment,via,point,virtual]}
def values(obj,names):
    return tuple(obj[name] for name in names.split())

for obj in duck_rows(args.nested_route,"SELECT to_json(t) FROM Net t ORDER BY ord"):
    name=obj["name"]
    rows[root].append(values(obj,"name ord original_name connect_type source_type weight xtalk fix_bump frequency"))
    rows[io].extend((order,pin_name,name) for order,pin_name in enumerate(obj["io_pin_names"]))
    rows[pin].extend(values(ref,"ord instance_name pin_name")+(name,) for ref in obj["instance_pin_refs"])
    for wpos,child in enumerate(obj["wires"]):
        if child["vec_idx"]!=wpos: raise ValueError("wire order")
        wid=child["id"]
        rows[wire].append(values(child,"id vec_idx wire_state shield_name")+(name,))
        for spos,seg in enumerate(child["segments"]):
            if seg["vec_idx"]!=spos: raise ValueError("segment order")
            keys=(name,wid,seg["id"])
            rect=seg["delta_rect"]
            rows[segment].append(values(seg,"id vec_idx layer_name is_via is_rect")+
                                 (values(rect,"vec_idx xl yl xh yh") if rect else (None,)*5)+keys[:2])
            for ordinal,coord in enumerate(seg["points"]):
                if coord["vec_idx"]!=ordinal: raise ValueError("point order")
                rows[point].append(values(coord,"vec_idx x y")+keys)
            rows[via].extend(values(ref,"ord via_name point_index")+keys for ref in seg["via_refs"])
            rows[virtual].extend((order,ref)+keys for order,ref in enumerate(seg["virtual_point_indices"]))

def open_sqlite(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
sqlite=open_sqlite(database("sqlite"))
if list(sqlite.execute("PRAGMA foreign_key_check")): raise ValueError("SQLite FK violation")
prod=open_sqlite(args.production_sqlite) if args.production_sqlite else None
for table,expected in rows.items():
    columns=[col[1] for col in sqlite.execute(f'PRAGMA table_info("{table}")')]
    sqlite_rows=list(sqlite.execute(f'SELECT * FROM "{table}"'))
    duck=duck_rows("duckdb",f'SELECT to_json(t) FROM "{table}" t')
    if not Counter(sqlite_rows)==Counter(expected)==Counter(tuple(row[name] for name in columns) for row in duck):
        raise ValueError(f"physical record difference in {table}")
    if prod and Counter(prod.execute(f'SELECT * FROM "{table}"'))!=Counter(expected):
        raise ValueError(f"difference from original product write in {table}")
print(json.dumps({"fixture":args.folder.name,"round":args.round,"counts":{tab:len(data) for tab,data in rows.items()},
                  "total":sum(map(len,rows.values())),"all_fields_and_multiplicities":"PASS",
                  "original_product_checked":bool(prod),"original_product_sha256":
                  hashlib.sha256(args.production_sqlite.read_bytes()).hexdigest() if prod else None},indent=2))
