"""Generate a single, byte-sized, two-dimensional tiled DEF from the pinned routed GCD."""
import argparse
from collections import Counter
import hashlib
import json
import math
import multiprocessing
import os
from pathlib import Path
import re

from scale_routed import PAIR, SEED, STRIDE

Y_STEP = 159840
MARK = re.compile(rb"@(t|[xy]-?\d+)@")


def coords(match):
    xpos, ypos, extra = match.groups()
    return "( "+(f"@x{xpos}@" if xpos!="*" else "*")+" "+(f"@y{ypos}@" if ypos!="*" else "*")+(extra or "")+" )"


class Template:
    def __init__(self,text):
        raw=text.encode()
        self.counts=Counter(MARK.findall(raw))
        self.fixed=len(MARK.sub(b"",raw))
        self.form=MARK.sub(lambda m:b"%("+m[1]+b")s",raw.replace(b"%",b"%%"))
        self.cache={}

    def axis(self,axis,index):
        if (axis,index) not in self.cache:
            offset=index*(STRIDE if axis==b"x" else Y_STEP)
            values={key:str(int(key[1:])+offset).encode() for key in self.counts if key.startswith(axis)}
            self.cache[axis,index]=values,sum(len(value)*self.counts[key] for key,value in values.items())
        return self.cache[axis,index]

    def size(self,tile,width):
        tag_bytes=max(5,len(str(tile)))+1
        return self.fixed+tag_bytes*self.counts[b"t"]+self.axis(b"x",tile%width)[1]+self.axis(b"y",tile//width)[1]

    def render(self,tile,width):
        values={**self.axis(b"x",tile%width)[0],**self.axis(b"y",tile//width)[0],b"t":f"t{tile:05}".encode()}
        return self.form % values


def templates(seed):
    raw=seed.read_bytes()
    assert hashlib.sha256(raw).hexdigest()==SEED
    text=raw.decode()
    sections={}
    for name in ("COMPONENTS","PINS","SPECIALNETS","NETS"):
        part=re.search(rf"^{name} (\d+) ;\n(.+?)^END {name}$",text,re.M|re.S)
        sections[name]=[entry.strip() for entry in part[2].split(";") if entry.strip()]
        assert len(sections[name])==int(part[1])
    supply={"VDD","VSS"}
    instances={entry.split()[1] for entry in sections["COMPONENTS"]}
    pins={entry.split()[1] for entry in sections["PINS"]}
    defs={}
    for name in ("COMPONENTS","PINS","NETS"):
        parts=[]
        for entry in sections[name]:
            key=entry.split()[1]
            if name=="PINS" and key in supply:
                continue
            entry=entry.replace("- "+key+" ","- @t@/"+key+" ",1)
            if name!="NETS":
                entry=re.sub(r"(\+ (?:PLACED|FIXED) )(\( [^()]+ \))",lambda m:m[1]+PAIR.sub(coords,m[2]),entry)
                if name=="PINS":
                    entry=re.sub(r"\+ NET (\S+)",lambda m:"+ NET @t@/"+m[1],entry)
            else:
                head,sep,route=entry.partition("+")
                def ref(match):
                    owner,term=match.groups()
                    if owner=="PIN":
                        assert term in pins-supply
                        return f"( PIN @t@/{term} )"
                    assert owner in instances
                    return f"( @t@/{owner} {term} )"
                entry=re.sub(r"\( (\S+) (\S+) \)",ref,head)+sep+PAIR.sub(coords,route)
            parts.append(entry+" ;\n")
        defs[name]=Template("".join(parts))
    defs["rows"]=Template("".join(f"ROW @t@_{name} unit @x{xpos}@ @y{ypos}@ {end}\n" for name,xpos,ypos,end in
        re.findall(r"^ROW (\S+) unit (\d+) (\d+) (.+)$",text,re.M)))
    special={}
    for entry in sections["SPECIALNETS"]:
        key=entry.split()[1]
        head,wire=entry.split("+ ROUTED",1)
        special[key]=head+"+ ROUTED"+wire+"\n"
        defs[key]=Template(" NEW"+PAIR.sub(coords,wire)+"\n")
    return text,defs,special,"".join(entry+" ;\n" for entry in sections["PINS"] if entry.split()[1] in supply)


def layout(source,tiles,width):
    text,defs,special,power_pins=source
    nx=min(width,tiles)
    ny=math.ceil(tiles/width)
    assert 0<tiles*1460<2**31 and 149960+STRIDE*(nx-1)<2**31 and 150128+Y_STEP*(ny-1)<2**31
    prefix=text[:text.index("ROW ROW_0")].replace("DESIGN gcd ;",f"DESIGN gcd_x{tiles} ;").replace(
        "( 149960 150128 )",f"( {149960+STRIDE*(nx-1)} {150128+Y_STEP*(ny-1)} )")
    tracks=text[text.index("TRACKS Y"):text.index("COMPONENTS 1460 ;")]
    for axis,count,step in (("X",nx,STRIDE),("Y",ny,Y_STEP)):
        tracks=tracks.replace(f"TRACKS {axis} 480 DO 311",f"TRACKS {axis} 480 DO {311+(count-1)*step//480}")
        tracks=re.sub(rf"(?m)(?:^GCELLGRID {axis} [^\n]+\n)+",lambda group:"".join(
            re.sub(rf"GCELLGRID {axis} (\d+)",lambda m:f"GCELLGRID {axis} {int(m[1])+index*step}",group[0])
            for index in range(count)),tracks)
    yield prefix
    yield "rows",0,tiles
    yield tracks+f"COMPONENTS {1460*tiles} ;\n"
    yield "COMPONENTS",0,tiles
    yield f"END COMPONENTS\nPINS {54*tiles+2} ;\n"
    yield "PINS",0,tiles
    yield power_pins+"END PINS\nSPECIALNETS 2 ;\n"
    for key in ("VDD","VSS"):
        yield special[key]
        yield key,1,tiles
        yield " ;\n"
    yield f"END SPECIALNETS\nNETS {677*tiles} ;\n"
    yield "NETS",0,tiles
    yield "END NETS\nEND DESIGN\n"


def offsets(source,tiles,width):
    pos=0
    jobs=[]
    for item in layout(source,tiles,width):
        if isinstance(item,str):
            raw=item.encode()
            jobs.append((pos,len(raw),raw,0,0))
            pos+=len(raw)
        else:
            key,start,end=item
            for lower in range(start,end,16):
                upper=min(lower+16,end)
                size=sum(source[1][key].size(tile,width) for tile in range(lower,upper))
                jobs.append((pos,size,key,lower,upper))
                pos+=size
    return pos,jobs


def emit(job):
    pos,size,key,start,end=job
    raw=key if isinstance(key,bytes) else b"".join(TABLES[key].render(tile,WIDTH) for tile in range(start,end))
    assert len(raw)==size
    view=memoryview(raw)
    while view:
        written=os.pwrite(FD,view,pos)
        if not written:
            raise OSError("short write")
        view=view[written:]
        pos+=written
    return size


def digest(path):
    result=hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda:stream.read(4<<20),b""):
            result.update(chunk)
    return result.hexdigest()


def generate(seed,out,target,workers,plan_only=False):
    global FD,TABLES,WIDTH
    source=templates(seed)
    TABLES=source[1]
    WIDTH=max(1,math.isqrt(max(1,target//640000)))
    lower,upper=0,max(2,target//550000+1)
    assert offsets(source,upper,WIDTH)[0]>=target
    while upper-lower>1:
        mid=(lower+upper)//2
        if offsets(source,mid,WIDTH)[0]>=target:
            upper=mid
        else:
            lower=mid
    size,jobs=offsets(source,upper,WIDTH)
    manifest=dict(target_bytes=target,bytes=size,seed=SEED,tiles=upper,width=WIDTH,
        instances=1460*upper,pins=54*upper+2,nets=677*upper,segments=8997*upper,points=14256*upper)
    if plan_only:
        return manifest
    tmp=out.with_suffix(".partial")
    assert not out.exists()
    with tmp.open("xb") as file:
        FD=file.fileno()
        os.posix_fallocate(FD,0,size)
        with multiprocessing.get_context("fork").Pool(workers) as pool:
            assert sum(pool.imap_unordered(emit,jobs,chunksize=8))==size
        os.fsync(FD)
    tmp.rename(out)
    return dict(manifest,sha256=digest(out))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("target_bytes",type=int)
    parser.add_argument("--workers",type=int,default=12)
    parser.add_argument("--plan-only",action="store_true",help="Print exact layout without creating the DEF or its manifest")
    args=parser.parse_args()
    manifest=generate(args.seed,args.out,args.target_bytes,args.workers,args.plan_only)
    if not args.plan_only:
        args.out.with_suffix(".json").write_text(json.dumps(manifest,indent=2)+"\n")
    print(json.dumps(manifest),flush=True)
