"""Run deterministic generated-IR coverage with a persistent EPUBCheck process.

Each generated tree remains a distinct top-level section. Batching the trees in
chapters and publications amortizes JVM startup and container validation.
"""
import argparse
import json
import random
import time
from epubcdr.conformance import EpubCheck
from epubcdr.gates import inspect_candidate, events, parse
from epubcdr.package import package,XHTML
from epubcdr.zipgate import read_zip

def node(tag,*children):
    return {"tag":tag,"attrs":{},"children":list(children)}

def book(chapters):
    return {"title":"Generated corpus","language":"en","metadata":{},"chapters":chapters,
            "nav":[],"pages":[],"landmarks":[],"images":[],"cover":None,"direction":"","styles":{}}

def run(total,seed):
    rng=random.Random(seed)
    java=EpubCheck()
    done=0
    start=time.monotonic()
    opts={"profile":"device","embed_fonts":"none"}
    try:
        while done<total:
            chapters=[]
            for n in range(10):
                trees=[]
                for i in range(min(100,total-done)):
                    value=rng.choice(["&","]]>",'x</p',"<"+"!--","\u2028","𐐀","é","ر","न","漢","🪶",'"'])+str(rng.getrandbits(64))
                    child=node(rng.choice(["b","i","em","span","strong","q","code"]),value)
                    tree=node("section",node("h2","Title"),node("p",child," End"))
                    trees.append(tree)
                    done+=1
                if trees: chapters.append({"title":f"Chapter {n+1}","linear":True,"body":trees})
            data,_=package(book(chapters),opts)
            inspect_candidate(data,opts)
            entries,_=read_zip(data)
            for i,ch in enumerate(chapters,1):
                body=parse(entries[f"OEBPS/t/c{i:04}.xhtml"]).find(f"{{{XHTML}}}body")
                stack=list(zip(ch["body"],body,strict=True))
                while stack:
                    expected,actual=stack.pop()
                    assert actual.tag=="{"+XHTML+"}"+expected["tag"] and not actual.attrib
                    text=actual.text or ""
                    elements=iter(actual)
                    for child in expected["children"]:
                        if isinstance(child,str):
                            assert text.startswith(child)
                            text=text[len(child):]
                        else:
                            assert not text
                            element=next(elements)
                            stack.append((child,element))
                            text=element.tail or ""
                    assert not text and next(elements,None) is None
            java.check(data)
            if done%10000==0: print(json.dumps({"trees":done,"seconds":round(time.monotonic()-start,1)}),flush=True)
    finally: java.close()
    return {"trees":done,"seed":seed,"G1":True,"G3":True,"G4":True,"G8":True,"IR_round_trip":True}
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--trees",type=int,default=100000)
    p.add_argument("--seed",type=int,default=7003)
    args=p.parse_args()
    print(json.dumps(run(args.trees,args.seed)),flush=True)
