"""Relink only a test writer: give the second Net a null input once."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

from build import ROOT, fresh, sha

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("build", type=Path)
parser.add_argument("out", type=Path)
args = parser.parse_args()
build = json.loads(args.build.read_text())
out = fresh(args.out)
if build["engine"] != "sqlite" or sha(args.build.parent / "iEDA") != build["binary_sha256"]:
    raise ValueError("Expected the accepted production SQLite build")
directory, command = build["commands"]["def_write_edadb.cpp"]
input_pos, output_pos = command.index("-c") + 1, command.index("-o") + 1
source = Path(command[input_pos])
text = source.read_text()
call = "net_sd.toShadow(net_vec[index], &net_idx)"
if sha(source) != build["writer_sha256"] or text.count(call) != 1:
    raise ValueError("Unexpected Net writer")
source_path = out / source.name
source_path.write_text(text.replace(call, "net_sd.toShadow(("
    "[&]() { static bool fired = false; if (index == 1 && !fired) { fired = true; "
    'std::fprintf(stderr, "FAULT conversion null Net at index=1\\n"); return true; } return false; }()'
    ") ? nullptr : net_vec[index], &net_idx)"))
obj = out / (source.name + ".o")
command[input_pos], command[output_pos] = str(source_path), str(obj)
subprocess.run(command, cwd=directory, check=True)
link = build["link_command"]
original, = [Path(item) for item in link if item.endswith("/libdef_builder.a")]
if sha(original) != build["private_archives"][original.name]:
    raise ValueError("Unexpected production archive")
archive = out / original.name
shutil.copyfile(original, archive)
subprocess.run(["gcc-ar-10", "rs", archive, obj], check=True)
link[link.index(str(original))] = str(archive)
link[link.index("-o") + 1] = str(out / "iEDA")
subprocess.run(link, cwd=ROOT / "build-release/src/apps", check=True)
