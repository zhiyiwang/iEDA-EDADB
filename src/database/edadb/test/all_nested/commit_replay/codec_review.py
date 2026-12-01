"""Recompute paired codec comparisons and disjoint column CPU categories."""
import csv
from itertools import product
from pathlib import Path
from statistics import median
import sys


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def report(folder):
    cases = ("filler", "routed_irt")
    samples = rows(folder/"codec-samples.tsv")
    choices = {row["mode"] for row in samples} - {"auto"}
    candidate, = choices
    assert candidate in ("uncompressed","no_fsst")
    modes = ("auto", candidate)
    tables = rows(folder/"table-cpu.tsv")
    fields = rows(folder/"fields.tsv")
    ix = {(int(row["block"]),row["case"],row["mode"]):row for row in samples}
    assert len(samples)==len(ix)==40 and set(ix)==set(product(range(10),cases,modes))
    for (block,_,_), row in ix.items():
        assert row["phase"]==("warmup" if block==0 else "formal" if block<7 else "probe")
        assert float(row["sync_ms"])<float(row["commit_ms"])<float(row["save_ms"])
    for case in cases:
        for key in ("save_ms","commit_ms","table_ex_io_ms","sync_ms","pwrite_ms","read_ms","bytes"):
            before, after = [[float(ix[block,case,mode][key]) for block in range(1,7)] for mode in modes]
            ratios = [new/old for new,old in zip(after,before)]
            print(case,key,*(f"{value:.3f}" for value in (median(before),median(after),median(ratios))),
                  "lower",sum(ratio<1 for ratio in ratios),"/6")
        for mode in modes:
            blocks = []
            for block in range(7,10):
                match = lambda row: (int(row["block"]),row["case"],row["mode"])==(block,case,mode)
                group = [row for row in tables if match(row)]
                assert len(group)==len({row["table"] for row in group})==15
                total = lambda name: sum(int(row[name]) for row in group)/1e6
                write, analyze, encode, other = (total(key) for key in ("write_ns","analyze_ns","compress_ns","other_ns"))
                assert other==0 and total("table_ns")>=write>=analyze+encode
                net, = [row for row in group if row["table"]=="iNetSD"]
                nested = [int(row["cpu_ns"]) for row in fields if match(row) and row["table"]=="iNetSD" and row["field"]=="__edadb_children_v1"]
                assert nested and 0<sum(nested)<=int(net["table_ns"])
                calls = sum(int(row["write_calls"]) for row in group)
                blocks.append((total("table_ns"),int(net["table_ns"])/1e6,sum(nested)/1e6,calls,
                               analyze,encode,write-analyze-encode,total("table_ns")-write))
            print(case,mode,"all/net/children CPU ms, column calls, analysis scan, encode scan, WriteToDisk rest, outside",
                  *(f"{median(col):.3f}" for col in zip(*blocks)))


def report_fsst(folder):
    fields = rows(folder/"fields.tsv")
    for case in ("filler","routed_irt"):
        totals, calls = [], []
        for block in range(7,10):
            for mode in ("auto","no_fsst"):
                group = [row for row in fields if (int(row["block"]),row["case"],row["mode"])==(block,case,mode)]
                assert group and all(0<=int(row["fsst_ns"])<=int(row["cpu_ns"]) for row in group)
                duration = sum(int(row["fsst_ns"]) for row in group)
                count = sum(int(row["fsst_calls"]) for row in group)
                if mode=="auto":
                    assert duration>0 and count>0
                    totals.append(duration/1e6)
                    calls.append(count)
                else:
                    assert count==duration==0
        print(case,"FSST final scoring calls and thread CPU ms",median(calls),round(median(totals),3))


if __name__=="__main__":
    report(Path(sys.argv[1]))
    if len(sys.argv)>2:
        report_fsst(Path(sys.argv[2]))
