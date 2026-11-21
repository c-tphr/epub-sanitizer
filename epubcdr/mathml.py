"""Translate MathML into a finite presentation vocabulary."""
import re
from html import escape
from .css import valid_declaration
from .unicode_policy import filter_text,label,record
from .xmlsafe import local,plain,MATH

TAGS=set("math mrow mi mn mo mtext ms mspace mfrac msqrt mroot msub msup msubsup munder mover munderover mmultiscripts mprescripts none mtable mtr mtd mstyle mpadded mphantom menclose merror".split())
TOKEN=set("mi mn mo mtext ms".split())
ENUM={
"display":"block inline","dir":"ltr rtl","mathvariant":"normal bold italic bold-italic double-struck bold-fraktur script bold-script fraktur sans-serif bold-sans-serif sans-serif-italic sans-serif-bold-italic monospace initial tailed looped stretched",
"columnalign":"left center right","rowalign":"top bottom center baseline axis","notation":"longdiv actuarial radical box roundedbox circle left right top bottom updiagonalstrike downdiagonalstrike verticalstrike horizontalstrike madruwb"}
for prop in ("displaystyle","stretchy","fence","separator","accent","accentunder"):
    ENUM[prop]="true false"


def attribute(name,v):
    if name in ENUM:
        bits=v.split()
        if bits and len(bits)<=12 and all(b in ENUM[name].split() for b in bits) and (len(bits)==1 or name in ("notation","rowalign","columnalign")): return " ".join(bits)
    if name in ("columnspan","rowspan","scriptlevel") and re.fullmatch(r"[0-9]{1,3}",v) and (int(v)>0 or name=="scriptlevel"): return str(int(v))
    if name in ("mathsize","linethickness","lspace","rspace") and re.fullmatch(r"(?:0|[0-9]{1,2}(?:\.[0-9]{1,3})?(?:em|ex|px|pt|%))",v): return v
    if name in ("mathcolor","mathbackground"): return valid_declaration("color",v)
    if name=="alttext": return label(v,1000)
    return None


def node(tag,children=None,attrs=None):
    return {"tag":tag,"attrs":attrs or {},"children":children or []}


def clean_math(root,audit):
    converted={}
    alt=label(root.get("alttext",""),1000,audit)
    for el in reversed(list(root.iter())):
        t=local(el)
        if not isinstance(el.tag,str) or el.tag.startswith("{") and not el.tag.startswith("{"+MATH+"}"):
            converted[el]=[]
            continue
        kids=[n for c in el for n in converted.get(c,[])]
        if t=="semantics":
            if not alt:
                alt=next((label(plain(c),1000,audit) for c in el if local(c)=="annotation" and "tex" in c.get("encoding","").lower()),"")
            result=converted.get(el[0],[]) if len(el) else []
        elif t=="maction":
            sel=el.get("selection","1")
            i=int(sel)-1 if sel.isascii() and sel.isdigit() and len(sel)<6 else 0
            result=converted.get(el[i],[]) if 0<=i<len(el) else []
        elif t=="mglyph": result=[node("mi",[label(el.get("alt",""),512,audit)])]
        elif t=="mfenced":
            children=[node("mo",[label(el.get("open","("),8,audit)])]
            separators=label(el.get("separators",","),32,audit).replace(" ","")
            for i,k in enumerate(kids):
                if i and separators: children.append(node("mo",[separators[min(i-1,len(separators)-1)]]))
                children.append(k)
            children.append(node("mo",[label(el.get("close",")"),8,audit)]))
            result=[node("mrow",children)]
        elif t in TAGS:
            attrs={k:a for k,v in el.attrib.items() if (a:=attribute(k,v)) is not None}
            if t in TOKEN: kids=[filter_text(plain(el),audit)] if plain(el) else []
            if t=="menclose":
                if attrs.get("notation")=="radical": t="msqrt"; attrs.pop("notation")
                else: record(audit,"MENCLOSE_LOSSY")
            result=[node(t,kids,attrs)]
        else: result=[]
        converted[el]=result
    math=converted[root][0]
    if not alt:
        todo=[math]
        parts=[]
        while todo:
            n=todo.pop()
            if isinstance(n,str): parts.append(n)
            else: todo.extend(reversed(n["children"]))
        alt=label(" ".join(parts),1000,audit) or "Mathematical expression"
    math["attrs"]["alttext"]=alt
    return math


def generated_markup(root):
    out=[]
    todo=[root]
    while todo:
        n=todo.pop()
        if isinstance(n,tuple):
            out.append("</"+n[0]+">")
        elif isinstance(n,str):
            out.append(escape(n,quote=False))
        else:
            t=n["tag"]
            attrs=dict(n["attrs"])
            if t=="math": attrs["xmlns"]=MATH
            out.append("<"+t+"".join(' '+k+'="'+escape(v,quote=True)+'"' for k,v in sorted(attrs.items()))+">")
            todo.append((t,))
            todo.extend(reversed(n["children"]))
    return "".join(out)
