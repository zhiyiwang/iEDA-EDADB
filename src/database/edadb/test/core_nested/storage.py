"""Read-only SQL checks on product files; never sample these processes for RSS/time."""
import json
import subprocess


NET = "iNetSD"
PAYLOAD = "__edadb_children_v1"
WIRE = NET + "__wire_list_sd_iRegWireSD"
SEG = WIRE + "__segment_list_sd_iRegWireSegSD"
NET_CHILDREN = {
    NET + "__io_pin_name_list_sd___edadb_primitive_vector",
    NET + "__instance_pin_list_sd_iNetPinRef", WIRE, SEG,
    SEG + "__via_ref_list_sd_iRegViaRef", SEG + "__point_list_sd_iCoordSD",
    SEG + "__virtual_point_index_list_sd___edadb_primitive_vector",
}


def ident(name):
    return '"' + name.replace('"', '""') + '"'


class Oracle:
    def __init__(self, cli, cpu, **databases):
        self.command = ["taskset", "-c", str(cpu), cli, ":memory:"]
        self.setup = "SET threads=1; "
        for alias, path in databases.items():
            if not path.is_file():
                raise FileNotFoundError(path)
            literal = str(path.resolve()).replace("'", "''")
            self.setup += f"ATTACH '{literal}' AS {ident(alias)} (READ_ONLY); "

    def query(self, sql):
        return subprocess.check_output([*self.command, self.setup + sql], text=True,
                                       timeout=180).splitlines()

    def schema(self, alias):
        schema = {}
        for line in self.query("SELECT to_json([table_name,column_name,data_type]) "
                               f"FROM duckdb_columns() WHERE database_name='{alias}' "
                               "AND schema_name='main' ORDER BY table_name,column_index"):
            table, column, dtype = json.loads(line)
            schema.setdefault(table, {})[column] = dtype
        return schema

    def counts(self, alias, tables):
        statements = [f"SELECT count(*) AS n, '{table}' AS name FROM {alias}.{ident(table)}"
                      for table in sorted(tables)]
        return dict(json.loads(line) for line in self.query(
            "SELECT to_json(list_value(name,n::VARCHAR)) FROM (" + " UNION ALL ".join(statements) + ")"))

    def differences(self, projections):
        statements = []
        for table, (left, right) in projections.items():
            counts = [f"(SELECT count(*) FROM ({query}))" for query in
                      (left, right, left+" EXCEPT ALL "+right, right+" EXCEPT ALL "+left)]
            statements.append(f"SELECT concat_ws(chr(9),'{table}',{','.join(counts)})")
        return {table: list(map(int, values)) for line in self.query(" UNION ALL ".join(statements))
                for table, *values in [line.split("\t")]}


def scan(alias, table, columns):
    return f"SELECT {','.join(map(ident, columns))} FROM {alias}.{ident(table)}"


def unpack(table, columns):
    paths = {WIRE: ["_wire_list_sd"], SEG: ["_wire_list_sd","_segment_list_sd"]}
    for field, suffix in (("_point_list_sd","iCoordSD"),("_via_ref_list_sd","iRegViaRef"),
                          ("_virtual_point_index_list_sd","__edadb_primitive_vector")):
        paths[SEG+"_"+field+"_"+suffix] = [*paths[SEG],field]
    for field, suffix in (("_io_pin_name_list_sd","__edadb_primitive_vector"),("_instance_pin_list_sd","iNetPinRef")):
        paths[NET+"_"+field+"_"+suffix] = [field]
    source = "nest.iNetSD net"
    child = "net."+PAYLOAD
    special = {"iNetSD__net_name_sd":"net._net_name_sd", WIRE+"_primary_key":"depth1.item.primary_key",
               SEG+"_primary_key":"depth2.item.primary_key"}
    for level, field in enumerate(paths[table],1):
        scope = f"depth{level}"
        source += f" CROSS JOIN UNNEST({child}.{ident(field)}) WITH ORDINALITY AS {scope}(item,pos)"
        child = scope+".item"
    special.update({"__edadb_vec_idx":scope+".pos-1","value":child})
    def expr(column):
        if column in special:
            return special[column]
        if column.startswith("_delta_rect_sd_"):
            return child+"._delta_rect_sd."+ident(column.removeprefix("_delta_rect_sd_"))
        return child+"."+ident(column)
    return "SELECT "+",".join(expr(column) for column in columns)+" FROM "+source


def check(cli, cpu, directory):
    oracle = Oracle(cli, cpu, rel=directory/"rel.db", nest=directory/"nested.db")
    rel, nest = [oracle.schema(alias) for alias in ("rel", "nest")]
    if (len(rel) != 41 or {name for name in rel if name.startswith(NET+"__")} != NET_CHILDREN
            or PAYLOAD in rel[NET]):
        raise ValueError("Expected complete all-relational Appender control")
    dtype = nest.get(NET, {}).get(PAYLOAD, "")
    if not dtype.startswith("STRUCT(") or "[]" not in dtype:
        raise ValueError(f"Missing per-Net nested STRUCT containing LISTs: {dtype}")
    common = set(rel) - NET_CHILDREN
    if common != set(nest):
        raise ValueError("Unexpected nested table inventory")
    for table in nest:
        if {key: value for key, value in nest[table].items() if (table,key) != (NET,PAYLOAD)} != rel[table]:
            raise ValueError(f"Unexpected physical columns: {table}")
    remaining = set(nest) & NET_CHILDREN
    if remaining and any(int(count) for count in oracle.counts("nest", remaining).values()):
        raise ValueError("Nested DB also persisted relational Net children")
    payload = oracle.query(f"SELECT concat_ws(chr(9),count(*),count({PAYLOAD}),"
                           "count(DISTINCT _net_name_sd)) FROM nest.iNetSD")
    counts = list(map(int, payload[0].split("\t")))
    if not counts[0] or len(set(counts)) != 1:
        raise ValueError(f"Expected exactly one non-NULL payload per Net: {counts}")
    physical = oracle.differences({table: [scan(alias, table, rel[table]) for alias in ("rel", "nest")]
                                   for table in sorted(common)})
    logical = oracle.differences({table: [scan("rel",table,rel[table]),unpack(table,rel[table])]
                                  for table in sorted(NET_CHILDREN)})
    evidence = dict(payload_type=dtype, nets_nonnull_unique=counts, unused_child_tables=sorted(remaining),
                    physical=physical, unnested_children=logical)
    (directory/"storage.json").write_text(json.dumps(evidence, indent=2)+"\n")
    for table, row in [*physical.items(), *logical.items()]:
        if row[0] != row[1] or row[2:] != [0, 0]:
            raise ValueError(f"Storage mismatch: {table} {row} (see {directory}/storage.json)")
    return counts[0]
