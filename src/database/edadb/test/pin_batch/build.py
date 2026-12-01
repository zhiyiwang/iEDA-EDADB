"""Rebuild the four core-dependent Release units against the accepted Net-window binary."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from net_window import build as base

PRIOR = HERE.parent / "net_window/results"


def control(engine):
    path = base.product_dir(engine)
    metadata = base.load(PRIOR / f"build-{engine}.json")
    if base.load(path / "build.json") != metadata or base.sha(path / "iEDA") != metadata["binary_sha256"]:
        raise ValueError(f"Net-window control changed: {path}")
    return path, metadata


def build(engine, source, hashes):
    previous, metadata = control(engine)
    output = base.fresh(Path(f"/tmp/pin-batch-{base.ENGINES[engine]}-v1"))
    recipes = metadata["commands"]
    app = (base.BUILD if engine == "duckdb" else base.ROOT / "build-release") / "src/apps"
    archives = set(base.ARCHIVES.values())
    link = list(metadata["link_command"])
    unchanged_inputs = [str(previous / name) for name in archives]
    if not all(base.sha(Path(path)) == metadata["private_archives"][Path(path).name] for path in unchanged_inputs):
        raise ValueError("Control archive changed")
    originals = base.accepted(engine)["link_command"]
    if base.link_inputs(originals, app) != metadata["frozen_link_inputs_sha256"]:
        raise ValueError("Unchanged link inputs differ from the frozen build")
    def compile_unit(name):
        cwd, recipe = recipes[name]
        command = [arg.replace(metadata["core_path"], str(source)) for arg in recipe]
        command[command.index("-o")+1] = str(output / (name+".o"))
        subprocess.run(command, cwd=cwd, check=True)
    with ThreadPoolExecutor(4) as workers:
        list(workers.map(compile_unit, recipes))
    for name in archives:
        archive = output / name
        shutil.copyfile(previous / name, archive)
        objects = [output/(unit+".o") for unit in recipes if base.ARCHIVES[unit] == name]
        subprocess.run(["gcc-ar-10","rs",archive,*objects], check=True)
        link[link.index(str(previous/name))] = str(archive)
    binary = output / "iEDA"
    link[link.index("-o")+1] = str(binary)
    subprocess.run(link, cwd=app, check=True)
    result = dict(engine=engine, reference_sha256=metadata["binary_sha256"], binary_sha256=base.sha(binary),
                  parent=metadata["parent"], core=metadata["core"], snapshot=hashes, writer_sha256=base.sha(source/base.WRITER.name),
                  schema_sha256=base.sha(base.SCHEMA), input_build_sha256=base.sha(previous/"build.json"))
    (output/"pending.json").write_text(json.dumps(result, indent=2)+"\n")
    (output/"pending.json").rename(output/"build.json")
    print(engine, result["binary_sha256"], flush=True)


if __name__ == "__main__":
    _, old = control("duckdb")
    hashes = base.core_hashes(base.CORE)
    changed = {name for name in hashes.keys() | old["snapshot"].keys() if hashes.get(name) != old["snapshot"].get(name)}
    assert changed == {"include/edadb.h", "include/edadb/backend/duckdb/DbTableOpInsert4Duckdb.h"}
    assert base.sha(base.SCHEMA) == old["schema_sha256"]
    prior_writer = Path(old["core_path"]) / base.WRITER.name
    assert base.sha(prior_writer) == old["writer_sha256"]
    pattern = rb"^int32_t DefWriteEdadb::writeIdbPin\(void\) \{.*?^\}"
    before, after = prior_writer.read_bytes(), base.WRITER.read_bytes()
    assert re.subn(pattern, b"PIN", before, flags=re.M|re.S) == re.subn(pattern, b"PIN", after, flags=re.M|re.S)
    source = Path(tempfile.mkdtemp(prefix="pin-batch-src-", dir="/tmp"))
    for tree in ("include","src"):
        shutil.copytree(base.CORE/tree, source/tree)
    (source/base.WRITER.name).write_bytes(after)
    assert base.core_hashes(source) == hashes
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda engine: build(engine, source, hashes), base.ENGINES))
