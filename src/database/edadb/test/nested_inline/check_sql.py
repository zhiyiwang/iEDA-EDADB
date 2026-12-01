"""Compare actual persisted rows, including ancestor keys and order inside all Pin lists."""
import json

from core_nested.storage import NET, PAYLOAD, Oracle, ident, scan
from pin_batch.check_product import PATHS, PORT, ROOT, SHAPE, require

CHILDREN = PATHS[1:]
PORT_LIST = "pin."+PAYLOAD+'."_io_term_sd._port_list_sd"'
LISTS = (PORT_LIST, "port.item._layer_shape_list_sd", "shape.item._rect_list_sd")
ALIASES = ("port","shape","rect")
RECT_TYPE = "STRUCT(_vec_idx UBIGINT,_lx_sd INTEGER,_ly_sd INTEGER,_hx_sd INTEGER,_hy_sd INTEGER)"
SHAPE_TYPE = f"STRUCT(primary_key UBIGINT,_vec_idx UINTEGER,_layer_name_sd VARCHAR,_type_sd INTEGER,_rect_list_sd {RECT_TYPE}[])"
COORD_TYPE = "STRUCT(_vec_idx UBIGINT,_x_sd INTEGER,_y_sd INTEGER)"
PORT_TYPE = ("STRUCT(primary_key UBIGINT,_vec_idx UINTEGER,_orient_sd UTINYINT,_placement_status_sd UTINYINT,"
             f"_coordinate_sd {COORD_TYPE},_layer_shape_list_sd {SHAPE_TYPE}[])")


def expanded(table, columns):
    depth = CHILDREN.index(table)+1
    source = "newdb.iPinSD pin"
    for path, alias in zip(LISTS[:depth], ALIASES):
        source += f" CROSS JOIN UNNEST({path}) WITH ORDINALITY AS {alias}(item,pos)"
    item = ALIASES[depth-1]+".item"
    parents = {"iPinSD__pin_name_sd":"pin._pin_name_sd", PORT+"_primary_key":"port.item.primary_key",
               SHAPE+"_primary_key":"shape.item.primary_key"}
    def expr(name):
        if name in parents:
            return parents[name]
        if name.startswith("_coordinate_sd__"):
            return item+"._coordinate_sd."+ident(name.removeprefix("_coordinate_sd_"))
        return item+"."+ident(name)
    select = "SELECT "+",".join(expr(name)+" AS "+ident(name) for name in columns)+" FROM "+source
    invalid = "SELECT count(*) FROM "+source+f" WHERE {item}._vec_idx IS DISTINCT FROM {ALIASES[depth-1]}.pos-1"
    return select, invalid


def equal(oracle, projections, result, key):
    diff = result[key] = oracle.differences(projections)
    require(diff.keys() == projections.keys() and all(left == right and lost == added == 0
            for left,right,lost,added in diff.values()), f"{key}: "+str({k:v for k,v in diff.items() if v[0]!=v[1] or any(v[2:])}))


def layout(oracle):
    old, new = oracle.schema("olddb"), oracle.schema("newdb")
    require(len(old) == 34 and all(table in old for table in PATHS) and PAYLOAD not in old[ROOT]
            and old[NET][PAYLOAD].startswith("STRUCT("), "Not the accepted Net-only physical schema")
    require(set(new) == set(old)-set(CHILDREN) and new[ROOT].get(PAYLOAD,"").startswith("STRUCT("),
            f"Expected Net+Pin and exactly 31 physical tables, got {sorted(new)}")
    expected_type, = oracle.query(f"""SELECT typeof(NULL::STRUCT("_io_term_sd._port_list_sd" {PORT_TYPE}[]))""")
    require(new[ROOT][PAYLOAD] == expected_type, f"Pin payload type: {new[ROOT][PAYLOAD]} != {expected_type}")
    for name, columns in new.items():
        expected = {key:value for key,value in columns.items() if (name,key) != (ROOT,PAYLOAD)}
        require(expected == old[name], f"Changed scalar columns/types: {name}")
    return old, new


def audit(cli, cpu, control, candidate, result, *, empty=False):
    oracle = Oracle(cli,cpu,olddb=control,newdb=candidate)
    old, new = layout(oracle)
    result.update(physical_table_counts=[len(old),len(new)],pin_payload_type=new[ROOT][PAYLOAD])
    excluded = ",".join("'"+name+"'" for name in CHILDREN)
    catalogs = {}
    for catalog, fields in (("duckdb_columns()","table_name,column_index,column_name,data_type,is_nullable,column_default"),
                            ("duckdb_constraints()","table_name,constraint_type,constraint_text"),
                            ("duckdb_indexes()","table_name,index_name,is_unique,expressions")):
        where = f" AND table_name NOT IN ({excluded})"
        if catalog == "duckdb_columns()":
            where += f" AND NOT (table_name='{ROOT}' AND column_name='{PAYLOAD}')"
        if catalog == "duckdb_constraints()":
            where += f" AND NOT (table_name='{ROOT}' AND constraint_column_names=['{PAYLOAD}'] AND constraint_type='NOT NULL')"
        catalogs[catalog] = [f"SELECT {fields} FROM {catalog} WHERE database_name='{alias}'"+where for alias in ("olddb","newdb")]
    equal(oracle,catalogs,result,"common_catalogs")
    nullability, = oracle.query(f"SELECT is_nullable FROM duckdb_columns() WHERE database_name='newdb' "
                                f"AND table_name='{ROOT}' AND column_name='{PAYLOAD}'")
    require(nullability.lower() == "false","Nullable Pin payload")
    if empty:
        counts = result["reopened_rows"] = {table:int(count) for table,count in oracle.counts("newdb",new).items()}
        require(counts.keys() == new.keys() and not any(counts.values()), f"Rolled-back data visible: {counts}")
        return
    projections = {table:[scan(alias,table,old[table]) for alias in ("olddb","newdb")] for table in new}
    equal(oracle,projections,result,"physical")
    logical = {}
    for table in CHILDREN:
        flat, invalid = expanded(table, old[table])
        logical[table] = [scan("olddb",table,old[table]),flat]
        bad, = oracle.query(invalid)
        require(bad == "0", f"Null or reordered list element: {table}")
    equal(oracle,logical,result,"unnested")
    source = " FROM newdb.iPinSD pin"
    for depth, path in enumerate(LISTS):
        metrics, = oracle.query(f"SELECT to_json([count(*),count({path}),coalesce(sum(len({path})),0),"
                                f"coalesce(max(len({path})),0),count(*) FILTER (WHERE len({path})=0)])"+source)
        parents, nonnull, rows, largest, empty_lists = json.loads(metrics)
        table = CHILDREN[depth]
        result.setdefault("list_stats", {})[table] = dict(parents=parents,nonnull=nonnull,elements=rows,
                                                         max_per_parent=largest,empty_lists=empty_lists)
        require(parents == nonnull and rows == result["unnested"][table][0], f"NULL list or missing entries: {table}")
        source += f" CROSS JOIN UNNEST({path}) AS {ALIASES[depth]}(item)"
