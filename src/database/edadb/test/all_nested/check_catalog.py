"""Reopen published files READ_ONLY. Compare all 34 legacy relations with the 15 roots."""
import os

from core_nested.storage import Oracle, PAYLOAD, ident, scan
from pin_batch.check_product import require


def oracle(cli, **paths):
    return Oracle(cli, min(os.sched_getaffinity(0)), **paths)


def inventory(cli, db):
    query = oracle(cli, target=db)
    schema = query.schema("target")
    return dict(tables=sorted(schema), payloads={table: cols[PAYLOAD] for table, cols in schema.items() if PAYLOAD in cols})


def edges():
    children = {}

    def edge(parent, field, suffix, nested_field=None):
        name = parent+"_"+field+"_"+suffix
        children[name] = (parent, nested_field or field)
        return name

    edge("iDieSD", "points_sd", "iCoordSD")
    for root, field in (("iTrackGridSD", "_layer_name_vec_sd"), ("iGroupSD", "_instance_name_vec_sd"),
                        ("iSpecNetSD", "_io_pin_name_list_sd"), ("iSpecNetSD", "_pin_string_list_sd")):
        edge(root, field, "__edadb_primitive_vector")
    via = edge("iVia", "_master_instance_iViaMasterSD_fixed_layer_shape_list_sd", "iLayerShapeSD",
               "_master_instance.fixed_layer_shape_list_sd")
    port = edge("iPinSD", "_io_term_sd_iTermSD__port_list_sd", "iPortSD", "_io_term_sd._port_list_sd")
    shape = edge(port, "_layer_shape_list_sd", "iLayerShapeSD")
    for parent in (via, shape, "iSlotSD", "iFillSD", "iBlockageSD"):
        edge(parent, "_rect_list_sd", "IdbRectSD")
    edge("iRegion", "_boudary_list", "IdbRectSD")
    edge("iFillSD", "_coordinate_list_sd", "iCoordSD")
    wire = edge("iSpecNetSD", "_wire_list_sd", "iSpecWireSD")
    segment = edge(wire, "_segment_list_sd", "iSpecWireSegSD")
    edge(segment, "_point_list_sd", "iCoordSD")
    edge("iSpecNetSD", "_instance_pin_list_sd", "iSpecPinRef")
    return children


def expand(table, columns, reference, children):
    chain = []
    parent = table
    while parent in children:
        chain.append(parent)
        parent = children[parent][0]
    source = "candidate."+ident(parent)+" AS root"
    key = next(iter(reference[parent]))
    fields = {parent+"_"+key: "root."+ident(key)}
    item = "root."+ident(PAYLOAD)
    for depth, child in enumerate(reversed(chain)):
        alias = f"entry{depth}"
        source += " CROSS JOIN UNNEST("+item+"."+ident(children[child][1])+") WITH ORDINALITY AS "+alias+"(item,pos)"
        item = alias+".item"
        fields[child+"_primary_key"] = item+".primary_key"
    fields.update(__edadb_vec_idx=alias+".pos-1", value=item)

    def value(name):
        if name in fields:
            return fields[name]
        for inline in ("_coordinate_sd", "_delta_rect_sd"):
            if name.startswith(inline+"__"):
                return item+"."+ident(inline)+"."+ident(name[len(inline)+1:])
        return item+"."+ident(name)

    flat = "SELECT "+",".join(value(col)+" AS "+ident(col) for col in columns)+" FROM "+source
    order = None
    if "_vec_idx" in columns:
        order = "SELECT count(*) FROM "+source+f" WHERE {item}._vec_idx IS DISTINCT FROM {alias}.pos-1"
    return flat, order


def audit(cli, db, old, roots, collections, record):
    query = oracle(cli, candidate=db, legacy=old)
    reference, actual = query.schema("legacy"), query.schema("candidate")
    children = edges()
    require(set(reference) == set(roots) | set(children), "reference table inventory differs")
    require(set(actual) == set(roots), f"expected only root tables, got {sorted(actual)}")
    payloads = {table for table, columns in actual.items() if PAYLOAD in columns}
    require(payloads == set(collections), f"wrong nested roots: {sorted(payloads)}")
    required = query.query("SELECT table_name FROM duckdb_columns() WHERE database_name='candidate' "
                           f"AND column_name='{PAYLOAD}' AND NOT is_nullable AND data_type LIKE 'STRUCT(%' AND contains(data_type,'[]')")
    require(set(required) == payloads, "expected non-null STRUCT with LIST fields")
    compare = {}
    order_checks = []
    for table, columns in reference.items():
        left = scan("legacy", table, columns)
        if table in actual:
            visible = {key: dtype for key, dtype in actual[table].items() if key != PAYLOAD or key in columns}
            require(visible == columns, f"{table}: changed scalar or legacy Net payload type")
            right = scan("candidate", table, columns)
        else:
            right, ordered = expand(table, columns, reference, children)
            if ordered:
                order_checks.append(f"SELECT concat_ws(chr(9),'{table}',({ordered}))")
        compare[table] = (left, right)
    result = record["counts_and_except_all"] = query.differences(compare)
    require(result.keys() == compare.keys(), "incomplete logical comparison")
    bad = {key: values for key, values in result.items() if values[0] != values[1] or any(values[2:])}
    require(not bad, f"persisted logical rows differ: {bad}")
    invalid = record["ordinal_mismatches"] = {key:int(count) for line in query.query(" UNION ALL ".join(order_checks))
                                              for key, count in [line.split("\t")]}
    require(not any(invalid.values()), f"physical LIST positions differ from stored vector indices: {invalid}")
