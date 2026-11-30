"""Link a test main against the same iEDA libraries as the selected Release build."""
import json
from pathlib import Path
import shlex
import subprocess
import sys

build, output = map(lambda value: Path(value).resolve(), sys.argv[1:3])
entry = next(entry for entry in json.loads((build / "compile_commands.json").read_text())
             if entry["file"].endswith("/builder.cpp") and "IdbBuilder.dir" in entry["command"])
command = shlex.split(entry["command"])
source = Path(sys.argv[3]).resolve() if len(sys.argv) == 4 else Path(__file__).resolve().with_name("graph.cpp")
obj = output.with_suffix(".o")
command[command.index("-o") + 1] = str(obj)
command[command.index("-c") + 1] = str(source)
command.insert(1, "-I" + str(Path(entry["file"]).parent))
subprocess.run(command, cwd=entry["directory"], check=True)
app = build / "src/apps"
link = shlex.split((app / "CMakeFiles/iEDA.dir/link.txt").read_text())
link[link.index("-o") - 1] = str(obj)
link[link.index("-o") + 1] = str(output)
subprocess.run(link, cwd=app, check=True)
