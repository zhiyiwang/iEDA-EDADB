"""Compare glibc and tcmalloc on test10 in the same iEDA executable."""
import argparse
import csv
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile

from run_relational_p0 import INPUTS, NATIVE_HASH, check_def, digest, measure, require


def check_binding(binary, library):
    env = dict(os.environ, LD_DEBUG="bindings", LD_BIND_NOW="1")
    if library:
        env["LD_PRELOAD"] = str(library)
    result = subprocess.run([binary, "-v", "-script", os.devnull], env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30, check=True)
    expected = library.name if library else "libc.so.6"
    for symbol in ("malloc", "free"):
        binding = f"binding file {binary} [0] to "
        require(any(binding in line and f"/{expected} [0]" in line and f"`{symbol}'" in line
                    for line in result.stderr.decode(errors="replace").splitlines()),
                f"{symbol} not bound to {expected}")
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "database", "binary", "tcmalloc", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    require(args.rounds > 0, "need a positive number of rounds")
    source, database, binary, library = (path.resolve(strict=True) for path in
                                        (args.source, args.database, args.binary, args.tcmalloc))
    args.out.mkdir()
    out = args.out.resolve()
    for key in list(os.environ):
        if key.startswith(("EDADB_", "IEDA_", "NET_WRITE_", "TCMALLOC_", "MALLOC_", "LD_DEBUG")) or key == "LD_PRELOAD":
            del os.environ[key]
    os.environ.update(SOURCE=str(source), LC_ALL="C", EDADB_BENCH_COMBINED_LEF="1",
                      EDADB_BENCH_DUCKDB_THREADS="1", EDADB_STAGE_TIMING="1",
                      IEDA_EDADB_READ_MODE="ordered", IEDA_EDADB_NET_INSERTION_SCAN="1")
    os.sched_setaffinity(0, {2})
    os.chdir(out)
    reference = source / "native.def"
    previous = Path(__file__).resolve().parent / "results/relational-read/p21-p22/checks.json"
    expected = json.loads(previous.read_text())["full"]
    require(all(digest(source / name) == value for name, value in INPUTS.items()), "wrong test10 source")
    require(digest(reference) == NATIVE_HASH, "wrong native reference")
    files = {"database": database, "binary": binary, "tcmalloc": library}
    hashes = {key: digest(path) for key, path in files.items()}
    require(hashes["database"] == expected["database"], "wrong test10 database")
    allocators = {"glibc": None, "tcmalloc": library}
    bindings = {name: check_binding(binary, path) for name, path in allocators.items()}
    with (out / "samples.tsv").open("x", buffering=1) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow("round engine allocator total_ns Net_ns rss_KiB digest".split())
        for number in range(1, args.rounds + 1):
            engines = ["duckdb", "native"]
            if number % 4 in (2, 3):
                engines.reverse()
            for engine in engines:
                for name in (allocators if number % 2 else reversed(allocators)):
                    folder = out / f"{number}-{engine}-{name}"
                    folder.mkdir()
                    with tempfile.TemporaryDirectory(dir=folder) as scratch:
                        output = Path(scratch) / "roundtrip.def"
                        if allocators[name]:
                            os.environ["LD_PRELOAD"] = str(allocators[name])
                        try:
                            mode = "read" if engine == "duckdb" else "native"
                            result = measure(folder, engine, binary, mode, source / "15.t10.def", output, database)
                        finally:
                            os.environ.pop("LD_PRELOAD", None)
                        timing, rss = result if mode == "read" else result[0]
                        check_def(output, reference)
                        writer.writerow([number, engine, name, timing["total"], timing.get("Net", ""), rss, NATIVE_HASH])
                        print(folder.name, timing["total"] / 1e9, rss, flush=True)
    require(all(digest(path) == hashes[key] for key, path in files.items()), "database or executable changed")
    require(digest(reference) == NATIVE_HASH, "native reference changed")
    receipt = dict(host=platform.node(), cpu=2, duckdb_threads=1, rounds=args.rounds, hashes=hashes,
                   bindings=bindings, libc=platform.libc_ver(), inputs=INPUTS, reference=NATIVE_HASH,
                   p22_binary=hashes["binary"] == expected["binaries"]["both"])
    (out / "verified.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
