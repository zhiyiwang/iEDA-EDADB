"""Publish compact evidence to a new directory. Never copy DBs or overwrite old samples."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil

from audit import CATALOGS, query
from build import HERE, ROOT, sha


def tsv(path, columns, rows):
    with path.open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    dest = args.destination
    if (source/"build.json").exists():
        manifest = json.loads((source/"build.json").read_text())
        if sha(source/"iEDA") != manifest["binary_sha256"]:
            raise ValueError("Build binary mismatch")
        dest.mkdir(parents=True)
        shutil.copyfile(source/"build.json",dest/"build.json")
        timer = source.parent/(source.name+"-relink.time") if manifest["resumed_link"] else source.with_suffix(".time")
        shutil.copyfile(timer,dest/("relink.time" if manifest["resumed_link"] else "build.time"))
        shutil.copyfile(source.parent/"fixtures.sha256",dest/"fixtures.sha256")
        paths = [path for path in HERE.iterdir() if path.is_file()]
        paths += [ROOT/"scripts/edadb/performance/benchmark.tcl",HERE.parent/"run_idb_roundtrip_regression.sh",
                  HERE.parent/"normalize_def_for_diff.py",HERE.parent/"acceptance/regression.json"]
        paths += list((ROOT/"src/database/manager/builder/def_builder").glob("def_*_edadb.cpp"))
        tsv(dest/"source.tsv",["path","sha256"],[(path.relative_to(ROOT),sha(path)) for path in sorted(paths)])
        return
    manifest = json.loads((source/"manifest.json").read_text())
    dest.mkdir(parents=True)
    result = manifest.pop("result")
    phase = manifest["phase"]
    if phase=="check":
        schemas = []
        for catalog, fields in CATALOGS.items():
            sql = f"SELECT to_json(record) FROM (SELECT {fields} FROM {catalog} WHERE database_name='db' ORDER BY ALL) record"
            for label,path in [("historical",Path(result["historical"]["path"])),("duckdb",source/"0-duckdb.db"),
                               ("candidate",source/"0-candidate.db"),("failed_candidate",source/"duplicate-candidate.db"),
                               ("failed_duckdb",source/"duplicate-duckdb.db")]:
                records = query({"db":path},sql)
                schemas.append((catalog,label,len(records),hashlib.sha256("\n".join(records).encode()).hexdigest()))
        tsv(dest/"schema.tsv",["catalog","database","records","ordered_records_sha256"],schemas)
        rows = [(key,table,*values) for key,data in [("same_batch",result["tables"]),
                ("historical",result["historical"]["tables"])] for table,values in sorted(data.items())]
        tsv(dest/"tables.tsv",["comparison","table","old_rows","new_rows","old_minus_new","new_minus_old"],rows)
        rows = [(key,result[key]["exit"],table,*values) for key in ("duplicate-duckdb","duplicate-candidate")
                for table,values in sorted(result[key]["rows"].items())]
        tsv(dest/"rollback.tsv",["route","exit","table","successful_db_rows","failed_db_rows"],rows)
        manifest.update(exports=result["exports"],duplicate_sha256=result["duplicate_sha256"],
                        historical_db={key:value for key,value in result["historical"].items() if key!="tables"},
                        catalog="matching tables, column order/types/defaults/nullability, constraints, indexes")
    elif phase=="fixtures":
        fields = ("pass_def","strict","input","direct","restored")
        tsv(dest/"cases.tsv",["case",*fields],[(case,*(row[key] for key in fields)) for case,row in result.items()])
    elif phase=="timing":
        shutil.copyfile(source/"samples.tsv",dest/"samples.tsv")
        manifest["result"] = result
    else:
        raise ValueError(phase)
    manifest["raw_directory"] = str(source)
    manifest["files_sha256"] = {path.name:sha(path) for path in dest.iterdir()}
    (dest/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")


if __name__ == "__main__":
    main()
