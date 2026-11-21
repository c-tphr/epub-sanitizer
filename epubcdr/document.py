"""Build and normalize content trees. Input element identities never leave this worker."""
import html
import re
import base64
import unicodedata
from urllib.parse import urlsplit,urlunsplit
from . import css, ir, mathml
from .errors import Reject
from .unicode_policy import label,lang,record,text_nodes,symbol_tables
from .xmlsafe import XHTML,SVG,MATH,EPUB,XML,decode,local,plain

BLOCK=set("section article aside header footer nav main div p blockquote pre hr address figure figcaption h1 h2 h3 h4 h5 h6 ul ol li dl dt dd table".split())
HEAD=set("h1 h2 h3 h4 h5 h6".split())
DROP=set("script template iframe frame frameset embed applet map area trigger meta base dialog slot head style link source track".split())
CONTROL=set("input button select option textarea meter progress output".split())
NOTE={"footnote","endnote","rearnote"}
TABLE={"table":{"caption","colgroup","thead","tbody","tfoot"},"thead":{"tr"},"tbody":{"tr"},"tfoot":{"tr"},"tr":{"td","th"},"colgroup":{"col"}}


def node(tag,children=None,attrs=None):
    return {"tag":tag,"attrs":attrs if attrs is not None else {},"children":children or []}


def text_of(items):
    return "".join(n for n,_,_ in ir.nodes(items) if isinstance(n,str))


def etype(el):
    return (el.get("{"+EPUB+"}type") or el.get("epub:type") or "").split()


def external(url):
    if len(url)>2048 or re.search(r"[\x00-\x20\x7f-\x9f\\]",url):
        return None
    try:
        u=urlsplit(url)
        if u.scheme.lower() in ("mailto","tel"):
            return urlunsplit((u.scheme.lower(),"",u.path,u.query,u.fragment))
        if u.scheme.lower() not in ("http","https","ftp") or not u.hostname: return None
        host=u.hostname.encode("idna").decode("ascii").lower()
        if ":" in host: host="["+host+"]"
        if u.port: host+=":"+str(u.port)
        return urlunsplit((u.scheme.lower(),host,u.path,u.query,u.fragment))
    except (ValueError,UnicodeError): return None


def attrs_for(src,t,audit):
    a={}
    language=lang(src.get("{"+XML+"}lang") or src.get("lang",""))
    if language: a.update({"lang":language,"xml:lang":language})
    if src.get("dir") in ("auto","ltr","rtl"): a["dir"]=src.get("dir")
    for k in ("title","aria-label"):
        if src.get(k): a[k]=label(src.get(k),512,audit)
    if src.get("aria-hidden") in ("true","false"): a["aria-hidden"]=src.get("aria-hidden")
    if (sem:=[s for s in etype(src) if s in ir.SEMANTICS]): a["epub:type"]=" ".join(dict.fromkeys(sem))
    for role in src.get("role","").split():
        if role in ir.ROLES:
            a["role"]=role
            break
    allowed=ir.LOCAL.get(t,set())
    for k in allowed & {"width","height","colspan","rowspan","span"}:
        v=src.get(k,"")
        if re.fullmatch(r"[0-9]{1,5}",v) and 1<=int(v)<=(10000 if k in ("width","height") else 1000): a[k]=str(int(v))
    if t=="th" and src.get("scope") in ("row","col","rowgroup","colgroup"): a["scope"]=src.get("scope")
    if t=="ol":
        if re.fullmatch(r"-?[0-9]{1,9}",src.get("start","")): a["start"]=str(int(src.get("start")))
        if "reversed" in src.attrib: a["reversed"]="reversed"
        if src.get("type") in ("1","a","A","i","I"): a["type"]=src.get("type")
    if t=="time" and re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?(?:[T ][0-9:.+Z-]{1,32})?",src.get("datetime","")):
        a["datetime"]=src.get("datetime")
    return a


def table_fix(n):
    """Insert missing table containers and collect foster-parented content first."""
    out=[]
    for c in n["children"]:
        if isinstance(c,str):
            if c.strip(): out.append(c)
            continue
        t=c["tag"]
        if t in ("td","th"):
            c=node("tr",[c]); t="tr"
        if t in ("tr","col"):
            wrapper={"tr":"tbody","col":"colgroup"}[t]
            if out and isinstance(out[-1],dict) and out[-1]["tag"]==wrapper:
                out[-1]["children"].append(c)
            else: out.append(node(wrapper,[c]))
        else: out.append(c)
    foster=[]
    stack=[(n,out)]
    while stack:
        p,children=stack.pop()
        good=[]
        for c in children:
            if isinstance(c,str) and not c.strip(): continue
            if not isinstance(c,dict) or c["tag"] not in TABLE[p["tag"]]:
                foster.append(c)
                continue
            good.append(c)
            if c["tag"] in TABLE: stack.append((c,c["children"]))
        p["children"]=good
    return [node("div",foster),n] if foster else [n]


def normalize(items):
    # Postorder structural repair. Ancestor state handles HTML's implicit end tags.
    result=[]
    stack=[(n,result,frozenset(),False) for n in reversed(items)]
    while stack:
        n,dst,anc,exit=stack.pop()
        if isinstance(n,str):
            if n: dst.append(n)
            continue
        t=n["tag"]
        if exit:
            if t=="p" and any(isinstance(x,dict) and x["tag"] in BLOCK for x,_,_ in ir.nodes(n["children"])):
                n["tag"]="div"
            if t in ir.VOID:
                children=n["children"]; n["children"]=[]
                dst.extend([n,*children])
            elif t in ("ol","ul"):
                # XML permits publisher markup directly under a list. XHTML's
                # content model permits list items and whitespace at this level.
                items=[]
                loose=[]
                def flush():
                    if loose:
                        items.append(node("li",list(loose)))
                        loose.clear()
                for child in n["children"]:
                    if isinstance(child,dict) and child["tag"]=="li":
                        flush()
                        items.append(child)
                    elif isinstance(child,str) and not child.strip() and not loose:
                        items.append(child)
                    else:
                        loose.append(child)
                flush()
                n["children"]=items
                dst.append(n)
            elif t=="table": dst.extend(table_fix(n))
            elif t=="a" and "a" in anc:
                n["tag"]="span"
                n["attrs"].pop("href",None)
                dst.append(n)
            elif t=="li" and not anc & {"ol","ul"}: dst.append(node("ul",[n]))
            elif t in ("dt","dd") and "dl" not in anc: dst.append(node("dl",[n]))
            else: dst.append(n)
            continue
        if t=="math":
            dst.append(n)
            continue
        if t in HEAD and anc & HEAD or t in ("li","dt","dd","dfn") and t in anc:
            n["tag"]=t="span"
        if t=="ruby" and "ruby" in anc or t=="rt" and any(isinstance(c,dict) and c["tag"] in BLOCK for c,_,_ in ir.nodes(n["children"])):
            n["children"]=[text_of(n["children"])]
        if t=="pre" and n["children"] and isinstance(n["children"][0],str):
            n["children"][0]=n["children"][0].lstrip("\n")
        children=n["children"]; n["children"]=[]
        stack.append((n,dst,anc,True))
        child_anc=anc|{t}
        if t in ("ul","ol"): child_anc=child_anc-{"li"}
        if t=="dl": child_anc=child_anc-{"dt","dd"}
        for c in reversed(children):
            stack.append((c,n["children"],child_anc,False))
    return result


def source_text(ctx,text,family,faces):
    table=symbol_tables().get(family)
    if not table and not any(unicodedata.category(c)=="Co" for c in text): return text_nodes(text,ctx.audit)
    output=[]; visible=[]; missing=[]
    def flush_visible():
        output.extend(text_nodes("".join(visible),ctx.audit))
        visible.clear()
    def flush_missing():
        if not missing: return
        source=faces.get(family)
        for i in range(0,len(missing),40):
            run="".join(missing[i:i+40]); idx=None
            if source:
                key=(source,run)
                if key not in ctx.symbol_images:
                    payload={"font":base64.b64encode(ctx.entries[source]).decode(),"text":run}
                    ctx.symbol_images[key]=ctx.add_image(ctx.asset("symbol",payload))
                idx=ctx.symbol_images[key]
                ctx.used.add(source)
            if idx:
                output.append(node("img",attrs={"src":f"../i/i{idx:04}.png","alt":"[symbol]"}))
            else:
                output.append("\ufffd"*len(run)); record(ctx.audit,"SYMBOL_UNMAPPED",len(run))
        missing.clear()
    for c in text:
        cp=ord(c)
        if table and not c.isspace():
            mapped=table.get(str(cp-0xf000 if 0xf000<=cp<=0xf0ff else cp))
            if mapped is not None and unicodedata.category(chr(mapped))!="Co":
                flush_missing(); visible.append(chr(mapped)); record(ctx.audit,"SYMBOL_MAPPED")
            else:
                flush_visible(); missing.append(c)
        elif unicodedata.category(c)=="Co":
            flush_visible(); missing.append(c)
        else:
            flush_missing(); visible.append(c)
    flush_missing(); flush_visible()
    return output


def build(ctx,path,root,viewport=None):
    audit=ctx.audit
    sheets=[]; faces={}
    for e in root.iter():
        if local(e)=="style":
            sheets.append(plain(e)); faces.update(css.font_faces(sheets[-1],path,ctx))
        if local(e)=="link" and "stylesheet" in e.get("rel","").lower().split():
            ref=ctx.resolve(path,e.get("href",""))
            if ref and ref[0] in ctx.entries:
                ctx.used.add(ref[0])
                sheets.append(decode(ctx.entries[ref[0]])); faces.update(css.font_faces(sheets[-1],ref[0],ctx))
    styles=css.computed(root,sheets,audit,viewport)
    body=next((e for e in root.iter() if local(e)=="body"),None)
    if body is None: raise Reject("PACKAGE_INVALID")
    dest=[]
    if styles.get(body,({},False))[0] or body.get("dir") or body.get("id") or body.get("lang") or body.get("style"):
        body_tag="div"
    else: body_tag=None
    protected=set()
    parents={c:p for p in root.iter() for c in p}
    for e in root.iter():
        roles=set(etype(e))
        if "pagebreak" in roles or e.get("role")=="doc-pagebreak" or ((roles&NOTE or e.get("role") in ("doc-footnote","doc-endnote")) and (path,e.get("id")) in ctx.note_targets):
            current=e
            while current is not None and current not in protected:
                protected.add(current); current=parents.get(current)
    stack=[(body,dest,False)]
    while stack:
        el,dst,in_note=stack.pop()
        if isinstance(el,tuple):
            dst.extend(source_text(ctx,el[0],el[1],faces))
            continue
        if isinstance(el,str):
            dst.extend(text_nodes(el,audit))
            continue
        tag=local(el)
        if not tag: continue
        source_tag=tag
        sem=etype(el)
        note=((set(sem)&NOTE or el.get("role") in ("doc-footnote","doc-endnote")) and (path,el.get("id")) in ctx.note_targets)
        page="pagebreak" in sem or el.get("role")=="doc-pagebreak"
        safe,hidden,symbol=styles.get(el,({},False,""))
        if hidden and el not in protected and not in_note and not note:
            record(audit,"HIDDEN_TEXT_REMOVED")
            ctx.hidden(plain(el))
            continue
        if hidden and (in_note or note or el in protected): safe={}
        if el is body: tag=body_tag
        elif el.tag.startswith("{"+SVG+"}") and tag=="svg" or tag=="svg" and not el.tag.startswith("{"):
            n=ctx.svg_node(path,el)
            dst.extend(n)
            continue
        elif tag=="math" and (el.tag.startswith("{"+MATH+"}") or not el.tag.startswith("{")):
            dst.append(ctx.math_node(el)); continue
        elif el.tag.startswith("{") and not el.tag.startswith("{"+XHTML+"}") and not el.tag.startswith("{"+EPUB+"}"):
            tag=None
        if tag in DROP:
            ctx.dropped("element",source_tag)
            record(audit,"ELEMENT_SUBTREE_DROPPED")
            if tag in ("script","iframe","applet","trigger"): record(audit,"INTERACTIVE_LOST")
            if el.get("id"):
                anchor=node("span"); dst.append(anchor); ctx.bind(path,el,anchor)
            continue
        if tag in ("audio","video"):
            caption=label(plain(el) or el.get("title",""),512,audit)
            dst.append(node("p",["["+tag.title()+" removed"+(": "+caption if caption else "")+"]"]))
            record(audit,"MEDIA_REMOVED"); continue
        if tag=="switch":
            default=next((c for c in el if local(c)=="default"),None)
            if default is None: dst.append(node("p",["[Interactive content removed]"])); record(audit,"INTERACTIVE_LOST")
            else: stack.append((default,dst,in_note))
            continue
        if tag in CONTROL:
            value=plain(el) or el.get("aria-label","") or el.get("value","")
            if tag=="input" and el.get("type","").lower() in ("password","hidden"): value=""
            dst.extend(text_nodes(value,audit)); record(audit,"INTERACTIVE_LOST"); continue
        if page: tag="span"
        if tag in ("details","summary"): tag={"details":"div","summary":"p"}[tag]
        if tag not in ir.HTML: tag=None
        if tag is None and (el.get("id") or safe): tag="span" if el is not body else "div"
        dest_children=dst
        if tag:
            attrs=attrs_for(el,tag,audit)
            unknown=set(el.attrib)-{"id","name","class","style","lang","{"+XML+"}lang","{"+EPUB+"}type","epub:type"}-set(attrs)-ir.LOCAL.get(tag,set())-{"aria-labelledby","aria-describedby"}
            for k in unknown: ctx.dropped("attribute",k)
            n=node(tag,attrs=attrs)
            ctx.bind(path,el,n)
            if safe: ctx.style(n,safe)
            if tag=="img":
                alt=label(el.get("alt",""),1000,audit)
                idx=ctx.image(path,el.get("src",""))
                if idx is None:
                    dst.append("["+alt+"]" if alt else "[Image unavailable]")
                    continue
                attrs.update({"src":f"../i/i{idx:04}.png","alt":alt})
            if tag=="a" and (href:=el.get("href","")):
                key=ctx.resolve(path,href)
                if key:
                    ctx.links.append((n,key))
                else:
                    url=external(href)
                    mode=ctx.options.get("links","text")
                    live=url and url.startswith("https://") and mode=="live-https"
                    if live: attrs["href"]=url
                    else: n["tag"]="span"
                    if url and mode!="drop":
                        s=label(plain(el),65536)
                        if s!=url and not s.endswith(" ("+url+")"):
                            stack.append((" ("+url+")" if s else url,n["children"],in_note))
                        record(audit,"EXTERNAL_LINK_TEXTIFIED")
            if page:
                attrs["aria-label"]=label(attrs.get("aria-label",el.get("title","") or plain(el)),512,audit) or "Page"
                ctx.page_nodes.append((path,n,attrs["aria-label"]))
            for k in ("headers","aria-labelledby","aria-describedby"):
                if el.get(k) and (k!="headers" or tag in ("th","td")):
                    ctx.idrefs.append((n,k,[(path,i) for i in el.get(k).split()[:128]]))
            dst.append(n)
            dest_children=n["children"]
        elif el is not body: ctx.dropped("element",source_tag)
        if page: continue
        for c in reversed(list(el)):
            if c.tail and not (hidden and el in protected and not in_note and not note): stack.append(((c.tail,symbol),dest_children,in_note or note))
            stack.append((c,dest_children,in_note or note))
        if el.text and not (hidden and el in protected and not in_note and not note): stack.append(((el.text,symbol),dest_children,in_note or note))
    return normalize(dest)
