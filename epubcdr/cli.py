import argparse
import json
from pathlib import Path
import sys

from .batch import atomic,read_file,run_batch
from .errors import Reject
from .pipeline import Runtime,record,sha

def arguments(parser):
    parser.add_argument("--profile",choices=["device","web-strict","kindle"],default="device")
    parser.add_argument("--embed-fonts",choices=["needed","all","none"],default="needed")
    parser.add_argument("--links",choices=["text","live-https","drop"],default="text")
    parser.add_argument("--mathml",choices=["native","png"])
    parser.add_argument("--svg",choices=["raster"],default="raster")
    parser.add_argument("--on-recovery",choices=["accept","reject"],default="accept")
    parser.add_argument("--fxl-fallback",choices=["raster","reject"],default="raster")
    parser.add_argument("--keep-isbn",choices=["yes","no"],default="yes")
    parser.add_argument("--retention-pass",type=float,default=98)
    parser.add_argument("--retention-min",type=float,default=90)
    parser.add_argument("--requantize",action="store_true")
    parser.add_argument("--jpeg-lossless",action="store_true")

def options(args):
    o={k:v for k,v in vars(args).items() if k not in ("command","source","dest","phase")}
    if not 0<=o["retention_min"]<=o["retention_pass"]<=100: raise ValueError("invalid retention thresholds")
    o["mathml"]="png" if o["profile"]!="device" else o["mathml"] or "native"
    return o

def main():
    p=argparse.ArgumentParser(prog="epubcdr")
    sub=p.add_subparsers(dest="command",required=True)
    for cmd in ("sanitize","verify","batch"):
        s=sub.add_parser(cmd)
        if cmd=="batch": s.add_argument("phase",choices=["A","B"])
        s.add_argument("source",type=Path)
        if cmd!="verify": s.add_argument("dest",type=Path)
        arguments(s)
    args=p.parse_args()
    try:
        o=options(args)
        if args.command=="batch":
            sys.exit(0 if run_batch(args.phase,args.source,args.dest,o) else 1)
        runtime=Runtime()
        try:
            data=read_file(args.source)
            if args.command=="sanitize":
                if args.source.resolve()==args.dest.resolve(): raise ValueError("input and output paths must differ")
                result,audit=runtime.candidate(data,o)
                atomic(args.dest,result)
                audit.update(record(o),status="CANDIDATE")
                atomic(args.dest.with_suffix(".json"),json.dumps(audit,ensure_ascii=True).encode())
            else:
                _,gates=runtime.verify(data,o)
                print(json.dumps({"sha256":sha(data),"gates":gates}))
        finally: runtime.close()
    except Reject as e:
        print(json.dumps({"reason":e.code}),file=sys.stderr)
        sys.exit(1)
