"""Product-only rollback tests. Both injections run after the real engine flush returns."""
from pathlib import Path

from check_product import (CANDIDATE, CONTROL, INSTANCE, OUT, PATHS, audit_pair, command, def_count,
                           events, fingerprint, require, stress_source)


def rollback(args, name, cached, cpu, entry):
    folder = OUT/name
    folder.mkdir()
    stress = name == "fault-second-batch"
    source = Path(cached["source"]["path"])
    native = Path(cached["native"]["path"])
    control = Path(cached["control_db"]["path"])
    if stress:
        source = folder/"stress.def"
        stress_source(native, source)
        command(CONTROL, "native", folder, "native", source, folder/"unused", cpu)
        native = folder/"native.def"
        require(def_count(native, "PINS") == 1025, "Native iDB lost stress pins")
        control = folder/"control.db"
        command(CONTROL, "write", folder, "control", source, control, cpu)
    entry.update(source=fingerprint(source), native=fingerprint(native), control_database=fingerprint(control))
    failed = folder/"failed.db"
    batch_count = 2 if stress else 1
    entry["exit_code"] = command(CANDIDATE, "write", folder, "fault", source, failed, cpu, fail=batch_count)
    trace = events(folder/"fault.log", "PB_FLUSH")
    first_pin = next(index for index, row in enumerate(trace) if row[0] == PATHS[0])
    full, tail = divmod(def_count(native, "COMPONENTS"), 128)
    previous = [count for table, count in trace[:first_pin] if table == INSTANCE]
    require(previous and previous == [128]*full+([tail] if tail else []), "Incomplete preceding Instance flushes")
    sizes = [512]*4 if stress else [56,58,59,59]
    batch = list(zip(PATHS, sizes))
    require(trace[first_pin:] == batch*batch_count, f"Wrong successful flush prefix at injection: {folder}")
    entry.update(instance_sizes_before_pin=previous, completed_pin_batches=[dict(batch)]*batch_count,
                 physical_pin_rows_before_throw=sum(sizes)*batch_count, fault_log=fingerprint(folder/"fault.log"))
    audit_pair(args, cpu, control, failed, entry, empty=True)
    entry["failed_database"] = fingerprint(failed)
    retry = folder/"retry.db"
    command(CANDIDATE, "write", folder, "retry-write", source, retry, cpu, probe=True)
    command(CANDIDATE, "read", folder, "retry-read", source, retry, cpu)
    recovered = entry["fresh_path_retry"] = dict(ordered_def=fingerprint(folder/"retry-read.def", entry["native"]["sha256"]),
                                                 database=fingerprint(retry))
    audit_pair(args, cpu, control, retry, recovered)
    normal = [row for row in events(folder/"retry-write.log", "PB_FLUSH") if row[0] in PATHS]
    expected = batch*2 + list(zip(PATHS, [1]*4)) if stress else batch
    require(normal == expected and all(recovered["tables"][table][1] == sum(count for rel, count in normal if rel == table)
            for table in PATHS), "Wrong completed Pin batches in retry")
    recovered["pin_flush_sequence"] = normal
