"""Deterministically tile the pinned Sky130 routed GCD for storage benchmarks."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

SEED = "f9eb71174bcb296eec2d83b1152c5bb975816432ddf828b1f9a16cfb87085143"
STRIDE = 161280
PAIR = re.compile(r"\( (-?\d+|\*) (-?\d+|\*)( -?\d+)? \)")


def shift(text, offset):
    def point(match):
        xpos, ypos, extension = match.groups()
        return f"( {int(xpos)+offset if xpos!='*' else '*'} {ypos}{extension or ''} )"
    return PAIR.sub(point, text)


def generate(seed, count, out):
    data = seed.read_bytes()
    assert hashlib.sha256(data).hexdigest() == SEED and 1 <= count <= 256
    text = data.decode()
    sections = {}
    for name in ("COMPONENTS","PINS","SPECIALNETS","NETS"):
        part = re.search(rf"^{name} (\d+) ;\n(.*?)^END {name}$",text,re.M|re.S)
        entries = [entry.strip() for entry in part[2].split(";") if entry.strip()]
        assert len(entries)==int(part[1]) and all(entry.startswith("- ") for entry in entries)
        sections[name] = entries
    names = {name:{entry.split()[1] for entry in entries} for name,entries in sections.items()}
    assert all(len(names[name])==len(entries) for name,entries in sections.items())
    supply = names["SPECIALNETS"]
    net_names = {key.replace("\\[","[").replace("\\]","]") for key in names["NETS"]}
    assert supply=={"VDD","VSS"}
    counts = Counter()
    prefix = text[:text.index("COMPONENTS 1460 ;")].replace("DESIGN gcd ;",f"DESIGN gcd_x{count} ;")
    prefix = prefix.replace("( 149960 150128 )", f"( {149960+(count-1)*STRIDE} 150128 )")
    def rows(match):
        name, xpos, tail = match.groups()
        return "\n".join(f"ROW t{tile:03}_{name} unit {int(xpos)+tile*STRIDE} {tail}" for tile in range(count))
    prefix = re.sub(r"^ROW (\S+) unit (\d+) (.+)$",rows,prefix,flags=re.M)
    prefix = prefix.replace("TRACKS X 480 DO 311 STEP 480",f"TRACKS X 480 DO {311+(count-1)*STRIDE//480} STEP 480")
    prefix = re.sub(r"(?m)(?:^GCELLGRID X [^\n]+\n)+",lambda group:"".join(
        re.sub(r"GCELLGRID X (\d+)",lambda match:f"GCELLGRID X {int(match[1])+tile*STRIDE}",group[0])
        for tile in range(count)),prefix)
    chunks = [prefix]
    for name,entries in sections.items():
        output = []
        for tile in range(count):
            tag = f"t{tile:03}/"
            offset = tile*STRIDE
            for entry in entries:
                key = entry.split()[1]
                if name=="SPECIALNETS":
                    if tile:
                        continue
                    head,wire = entry.split("+ ROUTED",1)
                    output.append(head+"+ ROUTED"+wire+"".join("\n     NEW"+shift(wire,index*STRIDE) for index in range(1,count)))
                    continue
                if name=="PINS" and key in supply and tile:
                    continue
                value = entry.replace("- "+key+" ","- "+("" if name=="PINS" and key in supply else tag)+key+" ",1)
                if name in ("PINS","COMPONENTS"):
                    value = re.sub(r"(\+ (?:PLACED|FIXED) )(\( [^()]+ \))",lambda m:m[1]+shift(m[2],offset),value)
                    if name=="PINS":
                        def pin_net(match):
                            target = match[1]
                            assert target in supply or target in net_names
                            return "+ NET "+("" if target in supply else tag)+target
                        value = re.sub(r"\+ NET (\S+)",pin_net,value)
                else:
                    header, sep, routing = value.partition("+")
                    def endpoint(match):
                        owner,term = match.groups()
                        if owner=="PIN":
                            assert term in names["PINS"] and term not in supply
                            return f"( PIN {tag}{term} )"
                        assert owner in names["COMPONENTS"]
                        return f"( {tag}{owner} {term} )"
                    value = re.sub(r"\( (\S+) (\S+) \)",endpoint,header)+sep+shift(routing,offset)
                output.append(value)
        counts[name] = len(output)
        chunks.append(f"{name} {len(output)} ;\n"+" ;\n".join(output)+f" ;\nEND {name}\n\n")
    assert list(counts.values())==[1460*count,54*count+2,2,677*count]
    with out.open("xb") as sink:
        sink.write(("".join(chunks)+"END DESIGN\n").encode())
    print(json.dumps(dict(seed_sha256=SEED,tiles=count,stride_dbu=STRIDE,counts=counts,
        input_sha256=hashlib.sha256(out.read_bytes()).hexdigest(),bytes=out.stat().st_size),indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed",type=Path)
    parser.add_argument("tiles",type=int)
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    generate(args.seed,args.tiles,args.out)
