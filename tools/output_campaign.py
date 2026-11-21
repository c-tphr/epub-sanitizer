"""Run deterministic generated-IR coverage with a persistent EPUBCheck process.

Each generated tree remains a distinct top-level section. Batching the trees in
chapters and publications amortizes JVM startup and container validation.
"""
import argparse
import json
import random
import time
from epubcdr.conformance import EpubCheck
from epubcdr.gates import inspect_candidate, attribute, parse
from epubcdr.package import package,XHTML,MATH
from epubcdr.zipgate import read_zip

def node(tag,*children):
    return {"tag":tag,"attrs":{},"children":list(children)}

def book(chapters):
    return {"title":"Generated corpus","language":"en","metadata":{},"chapters":chapters,
            "nav":[],"pages":[],"landmarks":[],"images":[],"cover":None,"direction":"","styles":{}}

def generated_tree(rng):
    """Choose a valid block production, then generate independent inline nesting."""
    special=rng.choice(["&","]]>",'x</p',"<"+"!--","\u2028","𐐀","é","ر","न","漢","🪶",'"'])
    leaf=special+str(rng.getrandbits(64))
    inline=leaf
    definition=False
    for _ in range(rng.randint(1,4)):
        tag=rng.choice(["abbr","b","bdi","cite","code","dfn","em","i","kbd","mark","q","s","samp","small","span","strong","sub","sup","u","var"])
        if tag=="dfn" and definition: tag="span"
        definition=definition or tag=="dfn"
        inline=node(tag,inline)
        if tag=="bdi": inline["attrs"]["dir"]="auto"
    choice=rng.randrange(9)
    if choice==0: body=node("blockquote",node("p",inline))
    elif choice==1: body=node("ul",node("li",inline),node("li","Next"))
    elif choice==2: body=node("table",node("tbody",node("tr",node("th","Header"),node("td",inline))))
    elif choice==3: body=node("dl",node("dt","Term"),node("dd",inline))
    elif choice==4: body=node("figure",node("p",inline),node("figcaption","Caption"))
    elif choice==5: body=node("p",node("ruby","漢",node("rt","かん")),inline)
    elif choice==6: body=node("aside",node("p",inline,node("br"),"Next"))
    elif choice==7:
        formula=node("math",node("mrow",node("mi","x"),node("mo","+"),node("mn","1")))
        formula["attrs"]={"alttext":"x plus one"}
        body=node("p",inline,formula)
    else: body=node("div",node("p",inline),node("hr"),node("p","Next"))
    return node("section",node(rng.choice(["h2","h3","h4"]),"Title"),body)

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
                    trees.append(generated_tree(rng))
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
                    from epubcdr.ir import MATH as MATH_TAGS
                    namespace=MATH if expected["tag"] in MATH_TAGS else XHTML
                    assert actual.tag=="{"+namespace+"}"+expected["tag"]
                    assert {attribute(k):v for k,v in actual.attrib.items()}==expected["attrs"]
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
