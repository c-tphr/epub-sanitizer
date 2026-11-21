"""Regenerate a bounded static SVG before giving any bytes to the renderer."""
import base64
import math
import re
import struct
import zlib
from xml.etree import ElementTree as ET
from .css import valid_declaration
from .errors import Reject
from .unicode_policy import filter_text,label,record
from .xmlsafe import SVG,local,plain

XLINK="{http://www.w3.org/1999/xlink}href"
TAGS=set("svg g defs path rect circle ellipse line polyline polygon text tspan title desc linearGradient radialGradient stop clipPath image use".split())
GEOMETRY=set("x y x1 x2 y1 y2 cx cy r rx ry fx fy width height stroke-width font-size stroke-miterlimit offset".split())
NUMBER=r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]{1,3})?"
NUM=re.compile(NUMBER)
ENUM={"stroke-linecap":"butt round square","stroke-linejoin":"miter round bevel","fill-rule":"nonzero evenodd","clip-rule":"nonzero evenodd",
      "text-anchor":"start middle end","font-weight":"normal bold 400 700","font-style":"normal italic","gradientUnits":"userSpaceOnUse objectBoundingBox",
      "spreadMethod":"pad reflect repeat","preserveAspectRatio":"none xMidYMid","font-family":"serif sans-serif monospace"}


def valnum(s):
    if len(s)>32 or not NUM.fullmatch(s): return None
    v=float(s)
    if not math.isfinite(v) or abs(v)>100000: return None
    return format(v,".8g") if v else "0"


def seq(value,commands=False):
    if len(value)>2_000_000: return None
    matches=re.finditer(NUMBER+r"|[MmLlHhVvCcSsQqTtAaZz]|[\s,]+|.",value)
    out=[]
    for m in matches:
        v=m[0]
        if v.isspace() or set(v)<=set(" \r\t\n,"): continue
        if commands and len(v)==1 and v in "MmLlHhVvCcSsQqTtAaZz": out.append(v)
        elif (n:=valnum(v)) is not None: out.append(n)
        else: return None
    return " ".join(out)


def attr(k,v,ids):
    if k in GEOMETRY:
        m=re.fullmatch("("+NUMBER+r")(%|px|pt|em|ex)?",v)
        if m and (n:=valnum(m[1])) is not None: return n+(m[2] or "")
    if k in ("opacity","fill-opacity","stroke-opacity","stop-opacity") and (n:=valnum(v)) is not None and 0<=float(n)<=1: return n
    if k in ENUM and v in ENUM[k].split(): return v
    if k in ("fill","stroke","color","stop-color","clip-path"):
        m=re.fullmatch(r"url\(#([^\s()]{1,128})\)",v)
        if m and m[1] in ids: return "url(#"+ids[m[1]]+")"
        if k!="clip-path":
            return "none" if v=="none" else valid_declaration("color",v)
    if k in ("viewBox","points","stroke-dasharray","d"):
        value=seq(v,k=="d")
        if value and (k!="viewBox" or len(value.split())==4): return value
    if k=="transform" or k=="gradientTransform":
        pos=0
        out=[]
        for m in re.finditer(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^()]{1,200})\)",v):
            if v[pos:m.start()].strip(" ,\n\r\t"): return None
            args=seq(m[2])
            if not args or len(args.split()) not in {"matrix":(6,),"translate":(1,2),"scale":(1,2),"rotate":(1,3),"skewX":(1,),"skewY":(1,)}[m[1]]: return None
            out.append(m[1]+"("+args+")")
            pos=m.end()
        if not v[pos:].strip() and out: return " ".join(out)
    return None


def png_pixels(im):
    w,h,mode=im["width"],im["height"],im["mode"]
    raw=base64.b64decode(im["pixels"],validate=True)
    stride=w*{"RGB":3,"RGBA":4,"L":1}[mode]
    if h*stride!=len(raw): raise Reject("ASSET_INVALID")
    def chunk(tag,data):
        return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data))
    rows=b"".join(b"\0"+raw[p:p+stride] for p in range(0,len(raw),stride))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,{"L":0,"RGB":2,"RGBA":6}[mode],0,0,0))
            +chunk(b"IDAT",zlib.compress(rows))+chunk(b"IEND",b""))


def render(root,get_image,asset,audit):
    title=""
    for kind in ("title","desc","text"):
        title=label(" ".join(plain(e) for e in root.iter() if local(e)==kind),1000,audit)
        if title: break
    visible=[e for e in root.iter() if local(e) not in ("svg","g","desc","title","metadata","defs")]
    if len(visible)==1 and local(visible[0])=="image":
        item=visible[0]
        return get_image(item.get("href") or item.get(XLINK,"")),title
    ids={}
    src_ids={}
    for elem in root.iter():
        if ident:=elem.get("id"):
            if ident in ids: raise Reject("SVG_ID_AMBIGUOUS")
            ids[ident]="s"+str(len(ids)+1)
            src_ids[ident]=elem
    # Traverse instantiated use subtrees; reject cycles and exponential expansions.
    stack=[(root,0,frozenset())]
    count=0
    while stack:
        e,depth,anc=stack.pop()
        if depth>64 or count>=50000: raise Reject("LIMIT_EXCEEDED")
        count+=1
        if local(e)=="use":
            ref=(e.get("href") or e.get(XLINK,"")).removeprefix("#")
            if ref in anc: raise Reject("SVG_REFERENCE_CYCLE")
            if ref in src_ids:
                if count>10000: raise Reject("LIMIT_EXCEEDED")
                stack.append((src_ids[ref],depth+1,anc|{ref}))
        else: stack.extend((child,depth+1,anc) for child in e)
    dest=ET.Element("svg",{"xmlns":SVG,"xmlns:xlink":"http://www.w3.org/1999/xlink"})
    todo=[(root,dest)]
    budget=0
    while todo:
        src,target=todo.pop()
        for k,v in src.attrib.items():
            if k=="id" and v in ids: target.set("id",ids[v])
            elif (canon:=attr(k,v,ids)) is not None: target.set(k,canon)
        t=local(src)
        if t in ("title","desc","text","tspan"): target.text=filter_text(src.text or "",audit)
        if t in ("use","image"):
            ref=src.get("href") or src.get(XLINK,"")
            if t=="use" and ref.startswith("#") and ref[1:] in ids:
                target.set("xlink:href","#"+ids[ref[1:]])
            elif t=="image" and (pixels:=get_image(ref)):
                png=png_pixels(pixels); budget+=len(png)
                if budget>16*1024**2: raise Reject("LIMIT_EXCEEDED")
                target.set("xlink:href","data:image/png;base64,"+base64.b64encode(png).decode())
        for child in src:
            kind=local(child)
            if kind=="a": record(audit,"SVG_LINKS_LOST")
            if kind not in TAGS or child.tag.startswith("{") and not child.tag.startswith("{"+SVG+"}"): continue
            new=ET.SubElement(target,kind)
            if t in ("text","tspan"): new.tail=filter_text(child.tail or "",audit)
            todo.append((child,new))
    box=dest.get("viewBox","").split()
    def dim(name,fallback):
        s=dest.get(name,"").removesuffix("px")
        return float(s) if valnum(s) and float(s)>0 else fallback
    w=dim("width",float(box[2]) if len(box)==4 else 300)
    h=dim("height",float(box[3]) if len(box)==4 else 150)
    if min(w,h)<=0: return None,title
    k=min(2,2048/max(w,h))
    payload={"markup":ET.tostring(dest,encoding="unicode"),"width":max(1,round(w*k)),"height":max(1,round(h*k))}
    image=asset("svg",payload)
    record(audit,"SVG_RASTERISED")
    return image,title
