"""Verify the actual per-Instance flush counts of the pre-window product."""
import argparse
from collections import Counter
import json
from pathlib import Path

from check import FILLER, FIXTURES, INSTANCE, NET, flushes, fresh, product, require, save, sha

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("check_dir", type=Path)
parser.add_argument("out", type=Path)
args = parser.parse_args()
check = json.loads((args.check_dir/"manifest.json").read_text())
require(check["status"]=="PASS", "candidate check must pass first")
out = fresh(args.out)
identity = check["identity"]
control = Path(identity["control"]["path"])
probe = Path(identity["probe"]["path"])
require(sha(control)==identity["control"]["sha256"] and sha(probe)==identity["probe"]["sha256"], "artifact mismatch")
counts = {}
for name,source in (("filler",FILLER),("routed_irt",FIXTURES/"routed_irt.def")):
    product(control,"write",out,name,source,out/(name+".db"),duck=True,nested_root=NET,count_probe=probe)
    sizes = flushes(out/(name+".log"))[INSTANCE]
    candidate = check["cases"][name]["instance_flush"]
    require(len(sizes)==candidate["sql_rows"] and set(sizes)=={1}, "control did not flush one root at a time")
    counts[name] = dict(control_size_counts=Counter(sizes), candidate_size_counts=Counter(candidate["sizes"]))
save(out/"flushes.json", dict(control=identity["control"],probe=identity["probe"],counts=counts))
