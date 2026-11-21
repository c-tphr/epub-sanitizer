"""Stages 1–6. The book worker returns only canonical content and bounded audit data."""
import base64
import bisect
import difflib
import hashlib
import posixpath
import re
import unicodedata
from collections import Counter
from urllib.parse import unquote,urlsplit
import html5lib
from . import document, images, ir, mathml, svg
from .errors import Reject
from .unicode_policy import label,lang,record,report_strings
from .xmlsafe import EPUB,XHTML,SVG,checked_tree,decode,local,parse,plain
from .zipgate import read_zip

OPF="http://www.idpf.org/2007/opf"
DC="http://purl.org/dc/elements/1.1/"
CONTAINER="urn:oasis:names:tc:opendocument:xmlns:container"
ENC="http://www.w3.org/2001/04/xmlenc#"
NCX="http://www.daisy.org/z3986/2005/ncx/"
A11Y={
    "schema:accessMode":set("textual visual tactile".split()),
    "schema:accessModeSufficient":set("textual visual tactile".split()),
    "schema:accessibilityFeature":set("alternativeText annotations bookmarks captions ChemML displayTransformability highContrastAudio highContrastDisplay index largePrint latex longDescription MathML none pageBreakMarkers pageNavigation readingOrder rubyAnnotations structuralNavigation tableOfContents taggedPDF tactileGraphic tactileObject transcript ttsMarkup unlocked verticalWriting".split()),
    "schema:accessibilityHazard":set("flashing noFlashing motionSimulation noMotionSimulation sound noSound unknown none".split())}
ENUM={"rendition:layout":{"reflowable","pre-paginated"},"rendition:spread":{"none","landscape","auto","both"},"rendition:orientation":{"auto","landscape","portrait"},"collection-type":{"series","set"}}


def resolve(base,ref):
    if not isinstance(ref,str) or len(ref)>65536 or not ref or ref!=ref.strip() or re.search(r"[\x00-\x1f\x7f-\x9f\\]",ref): return None
    try:
        url=urlsplit(ref)
        if url.scheme or url.netloc or url.query or ref.startswith("//"): return None
        path=unquote(url.path,errors="strict")
        frag=unquote(url.fragment,errors="strict")
    except (ValueError,UnicodeError): return None
    if path.startswith(("/","\\")) or "\\" in path or re.search(r"[\x00-\x1f\x7f-\x9f]",path+frag) or re.match(r"^[a-zA-Z][\w+.-]*:",path): return None
    absolute=posixpath.normpath(posixpath.join(posixpath.dirname(base),path)) if path else base
    if absolute in (".","..") or absolute.startswith("../"): return None
    return absolute,frag


def audit_string(s):
    return "".join(c if unicodedata.category(c) not in ("Cc","Cf","Cs") else (f"\\u{ord(c):04x}" if ord(c)<=65535 else f"\\U{ord(c):08x}") for c in s[:256])[:256]


def isbn(s):
    v=re.sub(r"[-\s]","",re.sub(r"^(?:urn:isbn:|isbn(?:-1[03])?\s*:?)","",s,flags=re.I)).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]",v) and sum((10-i)*(10 if c=="X" else int(c)) for i,c in enumerate(v))%11==0: return "urn:isbn:"+v
    if re.fullmatch(r"97[89][0-9]{10}",v) and sum(int(c)*(1 if i%2==0 else 3) for i,c in enumerate(v))%10==0: return "urn:isbn:"+v
    return None


def rootfile(entries,audit):
    key="META-INF/container.xml"
    if key in entries:
        try: root,_=parse(entries[key])
        except Reject as e:
            if e.code!="PACKAGE_INVALID": raise
        else:
            candidates=[]
            if root.tag=="{"+CONTAINER+"}container":
                for e in root.findall("{"+CONTAINER+"}rootfiles/{"+CONTAINER+"}rootfile"):
                    ref=resolve("",e.get("full-path",""))
                    if e.get("media-type")=="application/oebps-package+xml" and ref and not ref[1] and ref[0] in entries:
                        candidates.append(ref[0])
            if candidates:
                if len(candidates)>1: record(audit,"RENDITIONS_DROPPED")
                return candidates[0]
    candidates=[k for k in entries if k.lower().endswith(".opf")]
    if len(candidates)!=1: raise Reject("PACKAGE_NOT_FOUND")
    record(audit,"CONTAINER_FALLBACK")
    return candidates[0]


def drm(entries,declared):
    if any(p in entries for p in ("META-INF/rights.xml","META-INF/license.lcpl","META-INF/sinf.xml")): raise Reject("DRM")
    path="META-INF/encryption.xml"
    if path not in entries: return
    root,_=parse(entries[path])
    nodes=[e for e in root.iter() if local(e)=="EncryptedData"]
    if not nodes or any(local(e)=="EncryptedKey" for e in root.iter()): raise Reject("DRM")
    for e in nodes:
        methods=[m.get("Algorithm","") for m in e.iter() if m.tag=="{"+ENC+"}EncryptionMethod"]
        refs=[r.get("URI","") for r in e.iter() if r.tag=="{"+ENC+"}CipherReference"]
        if len(methods)!=1 or methods[0] not in ("http://www.idpf.org/2008/embedding","http://ns.adobe.com/pdf/enc#RC") or len(refs)!=1: raise Reject("DRM")
        target=resolve("",refs[0])
        if not target or target[1] or target[0] not in entries: raise Reject("DRM")
        typ=declared.get(target[0],"")
        if not (typ in ("application/vnd.ms-opentype","application/font-sfnt","application/font-woff","application/x-font-ttf","application/x-font-opentype") or typ.startswith("font/")): raise Reject("DRM")
        if not target[0].lower().endswith((".otf",".ttf",".woff",".woff2",".ttc")): raise Reject("DRM")


def metadata(el,options,audit):
    title=""; language=""; meta={}
    ids={e.get("id"):e for e in el if e.get("id")}
    for e in el:
        current=e; seen=set()
        while ref:=current.get("refines"):
            if ref in seen or len(seen)>=4: raise Reject("PACKAGE_INVALID")
            seen.add(ref)
            current=ids.get(ref.removeprefix("#"))
            if current is None: break
        k=local(e); value=label(plain(e),8192 if k=="description" else 512,audit,metadata=True)
        if e.tag.startswith("{"+DC+"}"):
            if k=="title" and not title: title=value
            if k=="language" and not language: language=lang(value)
            if k not in ir.DC: continue
            if k=="identifier":
                if options.get("keep_isbn","yes") in ("no",False): continue
                value=isbn(value)
            elif k=="date" and not re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?(?:T[0-9:.+Z-]{1,32})?",value): continue
            elif k=="description" and "<" in plain(e):
                frag=html5lib.parseFragment(plain(e),treebuilder="etree"); checked_tree(frag)
                value=label(visible_text(frag),8192,audit,metadata=True)
        elif k=="meta":
            k=e.get("property","")
            if not k:
                k={"calibre:series":"belongs-to-collection","calibre:series_index":"group-position"}.get(e.get("name"),"")
                value=label(e.get("content",""),512,audit,metadata=True)
            if k not in ir.META: continue
            if k in ENUM and value not in ENUM[k]: continue
            if k in A11Y and not (set(value.split(","))<=A11Y[k] if k.endswith("Sufficient") else value in A11Y[k]): continue
            if k=="group-position" and not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6})?",value): continue
            if k=="schema:accessibilityFeature" and value=="MathML" and (options.get("profile") in ("web-strict","kindle") or options.get("mathml")=="png"): continue
        else: continue
        if value and value not in meta.setdefault(k,[]): meta[k].append(value)
    return title or "Untitled",language or "und",meta


def visible_text(root):
    out=[]; stack=[root]
    while stack:
        el=stack.pop()
        if isinstance(el,str): out.append(el); continue
        if local(el) in ("script","style","head","template"): continue
        for child in reversed(list(el)):
            if child.tail: stack.append(child.tail)
            stack.append(child)
        if el.text: stack.append(el.text)
    return "".join(out)


def content_type(data,path,declared=""):
    if images.sniff(data): return "raster"
    if data[:4] in (b"wOF2",b"wOFF",b"OTTO",b"PK\x03\x04",b"\0\1\0\0"): return ""
    if not data: return ""
    if data[:512].lstrip().startswith(b"<") or data.startswith((b"\xef\xbb\xbf",b"\xff\xfe",b"\xfe\xff")) or (declared in ("application/xhtml+xml","image/svg+xml","text/html") and not b"\0" in data[:512]):
        return "markup"
    return ""


class Context:
    def __init__(self,entries,items,options,audit):
        self.entries=entries; self.items=items; self.options=options; self.audit=audit
        self.used=set(); self.roots={}; self.types={}; self.order=[]; self.linear={}; self.spread={}
        self.images=[]; self.pixels={}; self.raw_cache={}; self.image_by_path={}; self.style_map={}
        self.anchors={}; self.idrefs=[]; self.links=[]; self.page_nodes=[]; self.note_targets=set()
        self.symbol_images={}; self.node_styles={}; self.fixed=False; self.recovered=set()
        self.resolve=resolve

    def hidden(self,value):
        bucket=self.audit.setdefault("untrusted_hidden_text",[])
        if value and len(bucket)<64: bucket.append(audit_string(value))

    def dropped(self,kind,name):
        # Source-controlled names are values in explicitly untrusted fields.
        bucket=self.audit.setdefault("dropped_"+kind+"s",{})
        key=audit_string(name)
        if len(bucket)<256 or key in bucket: bucket[key]=bucket.get(key,0)+1

    def bind(self,path,src,n):
        for k in (src.get("id"),src.get("{http://www.w3.org/XML/1998/namespace}id"),src.get("name") if local(src)=="a" else None):
            if k:
                key=(path,k)
                if key in self.anchors and self.anchors[key] is not n: raise Reject("DOCUMENT_DUPLICATE_ID")
                self.anchors[key]=n

    def style(self,n,safe): self.node_styles[id(n)]=safe

    def classify(self,path,*,spine=False):
        if path not in self.types and path in self.entries:
            data=self.entries[path]; hint=self.items.get(path,"")
            kind=content_type(data,path,hint)
            if kind=="markup":
                recover=hint in ("application/xhtml+xml","text/html") or path.lower().endswith((".xhtml",".html",".htm"))
                try: root,was_recovered=parse(data,recover=recover)
                except Reject as e:
                    if spine or e.code not in ("PACKAGE_INVALID","LIMIT_EXCEEDED"): raise
                    # Degrade an optional resource at its own parsing boundary.
                    # The XML document is never admitted past the failed limit.
                    if e.code=="LIMIT_EXCEEDED": record(self.audit,"RESOURCE_LIMIT_DROPPED")
                    root=None
                kind=""
                if root is not None:
                    if root.tag in ("html","{"+XHTML+"}html") or was_recovered: kind="html"
                    elif root.tag in ("svg","{"+SVG+"}svg"): kind="svg"
                if kind:
                    self.roots[path]=root
                    if was_recovered:
                        if self.options.get("on_recovery")=="reject": raise Reject("RECOVERY_REJECTED")
                        self.recovered.add(path); record(self.audit,"HTML_RECOVERED")
            self.types[path]=kind
        return self.types.get(path,"")

    def reach(self,path,linear=False,spine=False):
        if path in self.linear: return True
        if self.classify(path,spine=spine) not in ("raster","html","svg"): return False
        if len(self.order)>=5000: raise Reject("LIMIT_EXCEEDED")
        self.order.append(path); self.linear[path]=linear; self.used.add(path)
        if path not in self.items: record(self.audit,"UNMANIFESTED_RESCUED")
        return True

    def asset(self,kind,payload):
        from .isolation import asset
        response=asset(kind,payload)
        for code in response["reason_codes"]: record(self.audit,code)
        image=response["image"]
        if image is not None: ir.pixel_bytes(image)
        return image

    def raw_image(self,data):
        key=hashlib.sha256(data).digest()
        if key not in self.raw_cache:
            self.raw_cache[key]=self.asset("raster",{"data":base64.b64encode(data).decode(),"fixed":self.fixed,
                "jpeg_lossless":bool(self.options.get("jpeg_lossless")) and not self.options.get("requantize")})
        return self.raw_cache[key]

    def pixel_ref(self,path,ref):
        if ref[:5].lower()=="data:":
            data=images.data_image(ref)
            return self.raw_image(data) if data else None
        key=resolve(path,ref)
        if not key:
            record(self.audit,"REMOTE_RESOURCE_DROPPED")
            return None
        k=key[0]
        if k in self.entries and images.sniff(self.entries[k]):
            if k not in self.used and k not in self.items: record(self.audit,"UNMANIFESTED_RESCUED")
            self.used.add(k)
            return self.raw_image(self.entries[k])
        return None

    def add_image(self,pixels):
        if not pixels: return None
        key=(pixels["mode"],pixels["width"],pixels["height"],hashlib.sha256(pixels["pixels"].encode("ascii")).digest())
        if key not in self.pixels:
            self.images.append(pixels); self.pixels[key]=len(self.images)
        return self.pixels[key]

    def image(self,path,ref):
        key=resolve(path,ref)
        if key and key[0] in self.image_by_path: return self.image_by_path[key[0]]
        pixels=self.pixel_ref(path,ref)
        if pixels is None and key and self.classify(key[0])=="svg":
            k=key[0]; self.used.add(k)
            pixels,_=svg.render(self.roots[k],lambda r:self.pixel_ref(k,r),self.asset,self.audit)
        idx=self.add_image(pixels)
        if key: self.image_by_path[key[0]]=idx
        return idx

    def svg_node(self,path,elem):
        pixels,alt=svg.render(elem,lambda r:self.pixel_ref(path,r),self.asset,self.audit)
        idx=self.add_image(pixels)
        return [document.node("img",attrs={"src":f"../i/i{idx:04}.png","alt":alt})] if idx else ["["+ (alt or "Image unavailable")+"]"]

    def math_node(self,elem):
        n=mathml.clean_math(elem,self.audit)
        if self.options.get("mathml","native")=="native" and self.options.get("profile","device")=="device": return n
        p=self.asset("math",{"markup":mathml.generated_markup(n),"width":1600,"height":800})
        idx=self.add_image(p)
        record(self.audit,"MATHML_RASTERISED")
        return document.node("img",attrs={"src":f"../i/i{idx:04}.png","alt":n["attrs"]["alttext"]}) if idx else document.node("span",[n["attrs"]["alttext"]])


def package_sections(root):
    if root.tag != "{"+OPF+"}package": raise Reject("PACKAGE_INVALID")
    sections=[]
    for tag in ("metadata","manifest","spine"):
        rows=root.findall("{"+OPF+"}"+tag)
        if len(rows)!=1: raise Reject("PACKAGE_INVALID")
        sections.append(rows[0])
    return sections


def nav_rows(root,path):
    groups={"nav":[],"pages":[],"landmarks":[]}
    if root is None: return groups
    for n in root.iter():
        if local(n)!="nav": continue
        typ=next((k for k in document.etype(n) if k in ("toc","page-list","landmarks")),None)
        if not typ: continue
        group=groups[{"toc":"nav","page-list":"pages","landmarks":"landmarks"}[typ]]
        if group: continue
        todo=[(n,0)]
        while todo:
            e,depth=todo.pop()
            t=local(e)
            if t=="ol": depth+=1
            if t=="a" and e.get("href"):
                key=resolve(path,e.get("href"))
                name=label(plain(e),512)
                if key and name:
                    row={"key":key,"label":name,"depth":max(1,min(6,depth))}
                    if typ=="landmarks": row["type"]=next((s for s in document.etype(e) if s in ir.SEMANTICS),"bodymatter")
                    group.append(row)
                    if len(group)>5000: raise Reject("LIMIT_EXCEEDED")
            else: todo.extend((c,depth) for c in reversed(list(e)))
    return groups


def ncx_rows(root,path):
    groups={"nav":[],"pages":[]}
    for t,item,group in (("navMap","navPoint","nav"),("pageList","pageTarget","pages")):
        main=next((x for x in root if local(x)==t),None)
        if main is None: continue
        todo=[(x,1) for x in reversed(list(main)) if local(x)==item]
        while todo:
            child,d=todo.pop()
            l=next((e for e in child if local(e)=="navLabel"),None)
            c=next((e for e in child if local(e)=="content"),None)
            if c is not None and l is not None and (key:=resolve(path,c.get("src",""))):
                groups[group].append({"key":key,"label":label(plain(l)) or "Section","depth":min(d,6)})
                if len(groups[group])>5000: raise Reject("LIMIT_EXCEEDED")
            todo.extend((x,d+1) for x in reversed(list(child)) if local(x)==item)
    return groups


def viewport(root):
    for e in root.iter():
        if local(e)=="meta" and e.get("name","").lower()=="viewport":
            dims=dict(re.findall(r"(width|height)\s*=\s*([0-9]{1,5})(?=$|\s|,|;)",e.get("content","").lower()))
            if set(dims)=={"width","height"}:
                w,h=int(dims["width"]),int(dims["height"])
                if 1<=w<=10000 and 1<=h<=10000: return [w,h]
    return None


def independent(root,data,stats,all_text):
    # Independent HTML5 parse of the original body. No IR or computed style is consulted.
    src=html5lib.parse(decode(data),treebuilder="etree",namespaceHTMLElements=True)
    checked_tree(src)
    body=next((x for x in src.iter() if local(x)=="body"),src)
    all_text.append(visible_text(body))
    for e in body.iter():
        t=local(e)
        if t in document.HEAD: stats["headings"]+=1
        if t in ("img","svg"): stats["images"]+=1
        if t=="table": stats["tables"]+=1
        if t=="a" and e.get("href") and resolve("doc.xhtml",e.get("href")): stats["internal_links"]+=1
        if set(document.etype(e))&document.NOTE or e.get("role") in ("doc-footnote","doc-endnote"): stats["footnotes"]+=1
        if "noteref" in document.etype(e) or e.get("role")=="doc-noteref": stats["note_references"]+=1


def ordered_match_count(a,b):
    """Lower bound on retained characters using nonoverlapping, ordered matches.

    Exact prefix/suffix anchors handle the common unchanged chapters. A patience
    diff on unique 24-character shingles aligns larger interior edits without
    a quadratic book-sized table. Ambiguous long regions receive no credit.
    """
    stack=[(0,len(a),0,len(b))]
    matched=0
    while stack:
        a0,a1,b0,b1=stack.pop()
        while a0<a1 and b0<b1 and a[a0]==b[b0]:
            a0+=1; b0+=1; matched+=1
        while a0<a1 and b0<b1 and a[a1-1]==b[b1-1]:
            a1-=1; b1-=1; matched+=1
        if a0>=a1 or b0>=b1: continue
        if (a1-a0)*(b1-b0)<=500000:
            diff=difflib.SequenceMatcher(None,a[a0:a1],b[b0:b1],autojunk=False)
            matched+=sum(block.size for block in diff.get_matching_blocks())
            continue
        width=24
        source={}
        for i in range(a0,a1-width+1,width):
            key=a[i:i+width]
            source[key]=-1 if key in source else i
        target={}
        for j in range(b0,b1-width+1):
            key=b[j:j+width]
            if source.get(key,-1)>=0: target[key]=-1 if key in target else j
        pairs=[(i,target[k]) for k,i in source.items() if i>=0 and target.get(k,-1)>=0]
        ends=[]; indices=[]; previous=[]
        for i,(_,j) in enumerate(pairs):
            rank=bisect.bisect_left(ends,j)
            previous.append(indices[rank-1] if rank else -1)
            if rank==len(ends): ends.append(j); indices.append(i)
            else: ends[rank]=j; indices[rank]=i
        if not indices: continue
        chain=[]; i=indices[-1]
        while i>=0:
            chain.append(pairs[i]); i=previous[i]
        for ia,ib in reversed(chain):
            if ia<a0 or ib<b0: continue
            stack.append((a0,ia,b0,ib))
            a0=ia+width; b0=ib+width; matched+=width
        stack.append((a0,a1,b0,b1))
    return matched


def retention(source,target):
    a=" ".join(" ".join(source).split()); b=" ".join(" ".join(target).split())
    ordered=len(a) if a==b else ordered_match_count(a,b)
    bag=sum((Counter(a)&Counter(b)).values())
    return (round(100*ordered/len(a),4) if a else 100.0,len(a),len(b),
            hashlib.sha256(a.encode()).hexdigest(),hashlib.sha256(b.encode()).hexdigest(),
            round(100*bag/len(a),4) if a else 100.0)


def raster_page(ctx,ch,view):
    from html import escape
    if ctx.options.get("fxl_fallback","raster")=="reject": raise Reject("FXL_UNSUPPORTED")
    w,h=view
    scale=min(1,3200/max(w,h))
    # Only pipeline tags, checked declarations, decoded pixels and escaped text
    # are consumed by Chromium. Preserve the viewport when the raster is scaled.
    output=[f'<div style="width:{w}px;height:{h}px;position:relative">']
    stack=list(reversed(ch["body"]))
    while stack:
        n=stack.pop()
        if isinstance(n,tuple): output.append("</"+n[0]+">"); continue
        if isinstance(n,str): output.append(escape(n,quote=False)); continue
        t=n["tag"]; a=n["attrs"]
        if t=="math": output.append(mathml.generated_markup(n)); continue
        safe=ctx.node_styles.get(id(n),{})
        attrs={k:v for k,v in a.items() if k in ("dir","title","lang","alt","width","height","rowspan","colspan")}
        if t=="img":
            i=int(a["src"].split("/")[-1][1:-4])-1
            attrs["src"]="data:image/png;base64,"+base64.b64encode(svg.png_pixels(ctx.images[i])).decode()
        if safe: attrs["style"]=";".join(k+":"+v for k,v in sorted(safe.items()))
        output.append("<"+t+"".join(' '+k+'="'+escape(v,quote=True)+'"' for k,v in sorted(attrs.items()))+">")
        if t not in ir.VOID:
            stack.append((t,)); stack.extend(reversed(n["children"]))
    output.append("</div>")
    markup="".join(output)
    if scale<1:
        markup=f'<div style="transform-origin:0 0;transform:scale({scale:.6f})">{markup}</div>'
    pixels=ctx.asset("page",{"markup":markup,"width":max(1,round(w*scale)),"height":max(1,round(h*scale)),"fixed":True})
    if not pixels: raise Reject("FXL_RENDER_FAILED")
    idx=ctx.add_image(pixels)
    alt=label(document.text_of(ch["body"]),8192,ctx.audit)
    if len(alt)>1000: record(ctx.audit,"FXL_ALT_TRUNCATED"); alt=alt[:1000]
    record(ctx.audit,"FXL_PAGE_RASTERISED")
    return [document.node("img",attrs={"src":f"../i/i{idx:04}.png","alt":alt})]


def split_chapter(ch,audit):
    if "viewport" in ch: return [ch]
    pieces=[]; buf=[]; total=0
    # Do not split a chapter containing note pairs.
    if any(isinstance(n,dict) and (set(n["attrs"].get("epub:type","").split()) & (document.NOTE|{"noteref"}) or n["attrs"].get("role") in ("doc-noteref","doc-footnote","doc-endnote")) for n,_,_ in ir.nodes(ch["body"])): return [ch]
    for n in ch["body"]:
        if buf and total>=300000 and isinstance(n,dict) and n["tag"] in ("section","h1","h2"):
            pieces.append(dict(ch,body=buf)); buf=[]; total=0
        total+=sum(len(v.encode()) if isinstance(v,str) else len(v["tag"])*2+5+sum(len(k)+len(x)+4 for k,x in v["attrs"].items()) for v,_,_ in ir.nodes([n]))
        buf.append(n)
    pieces.append(dict(ch,body=buf))
    if len(pieces)>1: record(audit,"CHAPTER_SPLIT",len(pieces)-1)
    return pieces


def ingest(data,options):
    entries,anomalies=read_zip(data)
    audit={"container_anomalies":anomalies,"counts":{},"css_media_profile":"screen 600x800 color"}
    for code in anomalies: record(audit,code)
    if any(p in entries for p in ("META-INF/rights.xml","META-INF/license.lcpl","META-INF/sinf.xml")): raise Reject("DRM")
    opf=rootfile(entries,audit); root,_=parse(entries[opf]); meta,manifest,spine=package_sections(root)
    title,language,metadata_ir=metadata(meta,options,audit)
    from .credits import read as read_credits
    credits=read_credits(meta,audit)
    ids={}; types={}; hints={}; nav_path=None; ncx_path=None; cover_path=None; paths={}
    for item in manifest:
        if item.tag!="{"+OPF+"}item": continue
        ident=item.get("id"); ref=resolve(opf,item.get("href",""))
        if not ident or ident in ids: raise Reject("PACKAGE_INVALID")
        path=ref[0] if ref and not ref[1] else None
        ids[ident]=item; paths[ident]=path
        if not path: continue
        if path in types: raise Reject("PACKAGE_INVALID")
        types[path]=item.get("media-type","")
        props=item.get("properties","").split()
        if "nav" in props and not nav_path: nav_path=path
        if "cover-image" in props and not cover_path: cover_path=path
        if types[path]=="application/x-dtbncx+xml" and not ncx_path: ncx_path=path
    if len(ids)>10000: raise Reject("LIMIT_EXCEEDED")
    drm(entries,types)
    ctx=Context(entries,types,options,audit)
    ctx.fixed=metadata_ir.get("rendition:layout")==["pre-paginated"]
    ctx.used.update([opf,"META-INF/container.xml","mimetype"])
    if not cover_path:
        for el in meta:
            if local(el)=="meta" and el.get("name")=="cover":
                cover_path=paths.get(el.get("content")); break
    if spine.get("toc") in ids: ncx_path=paths[spine.get("toc")]
    # Fallback cycles are package ambiguity even when unreachable.
    checked=set()
    for id_ in ids:
        seen=set()
        while id_ in ids and id_ not in checked:
            if id_ in seen: raise Reject("PACKAGE_INVALID")
            seen.add(id_)
            id_=ids[id_].get("fallback")
        checked.update(seen)
    if len(spine)>5000: raise Reject("LIMIT_EXCEEDED")
    for itemref in spine:
        if local(itemref)!="itemref": continue
        id_=itemref.get("idref")
        while id_ in ids:
            p=paths[id_]
            if p and ctx.reach(p,itemref.get("linear","yes")!="no",spine=True):
                spread=next((s for s in itemref.get("properties","").split() if s in ("page-spread-left","page-spread-right","rendition:page-spread-center")),None)
                if spread: ctx.spread[p]=spread
                break
            id_=ids[id_].get("fallback")
        else: record(audit,"SPINE_ITEM_DROPPED")
    if not ctx.order: raise Reject("NO_SPINE_CONTENT")
    nav_root=None
    if nav_path in entries and ctx.classify(nav_path)=="html":
        nav_root=ctx.roots[nav_path]; ctx.used.add(nav_path)
    groups=nav_rows(nav_root,nav_path)
    if ncx_path in entries:
        ncx,_=parse(entries[ncx_path])
        if ncx.tag!="{"+NCX+"}ncx": raise Reject("PACKAGE_INVALID")
        ctx.used.add(ncx_path)
        ncx_groups=ncx_rows(ncx,ncx_path)
        for g,rows in ncx_groups.items():
            if not groups[g]: groups[g]=rows
    if not groups["landmarks"]:
        guide=root.find("{"+OPF+"}guide")
        if guide is not None:
            for r in guide:
                t=r.get("type","").lower()
                key=resolve(opf,r.get("href",""))
                if key and t in ir.SEMANTICS|{"text"}:
                    groups["landmarks"].append({"key":key,"label":label(r.get("title","")) or t.title(),"depth":1,"type":"bodymatter" if t=="text" else t})
    for rows in groups.values():
        for row in rows: ctx.reach(row["key"][0])
    for path in ctx.order:
        if ctx.types[path]!="html": continue
        for el in ctx.roots[path].iter():
            if local(el)!="a" or not (ref:=resolve(path,el.get("href",""))): continue
            if "noteref" in document.etype(el) or el.get("role")=="doc-noteref": ctx.note_targets.add(ref)
            if ref[0] not in ctx.linear: ctx.reach(ref[0])
    stats=Counter({k:0 for k in ("headings","images","tables","internal_links","note_references","footnotes")})
    stats["navigation_entries"]=len(groups["nav"])
    source_text=[]; chapters=[]; starts={}; positions={}; headings=[]; first_image=None
    for path in ctx.order:
        kind=ctx.types[path]; doc=ctx.roots.get(path)
        ch={"linear":ctx.linear[path],"title":"","body":[]}
        if kind=="html":
            independent(doc,entries[path],stats,source_text)
            view=viewport(doc) if ctx.fixed else None
            before=audit["counts"].get("FXL_COMPLEX_LAYOUT",0)
            ch["body"]=document.build(ctx,path,doc,view)
            if view and audit["counts"].get("FXL_COMPLEX_LAYOUT",0)>before:
                ch["body"]=raster_page(ctx,ch,view)
            ch["title"]=next((label(plain(e),512,audit) for e in doc.iter() if local(e)=="title" and plain(e).strip()),"")
            view=viewport(doc)
            if view and ctx.fixed: ch["viewport"]=view
        elif kind=="svg":
            ch["body"]=ctx.svg_node(path,doc); stats["images"]+=1
        else:
            idx=ctx.add_image(ctx.raw_image(entries[path])); ctx.image_by_path[path]=idx
            if idx:
                ch["body"]=[document.node("img",attrs={"src":f"../i/i{idx:04}.png","alt":""})]
                if ctx.fixed: ch["viewport"]=[ctx.images[idx-1]["width"],ctx.images[idx-1]["height"]]
            else: ch["body"]=["[Image unavailable]"]
            stats["images"]+=1
        if path in ctx.spread: ch["spread"]=ctx.spread[path]
        starts[path]=len(chapters)+1
        for piece in split_chapter(ch,audit):
            idx=len(chapters)+1; chapters.append(piece)
            for n,_,_ in ir.nodes(piece["body"]):
                if not isinstance(n,dict): continue
                positions[id(n)]=idx
                if n["tag"]=="img" and idx==1 and not first_image:
                    first_image=int(n["attrs"]["src"].split("/")[-1][1:-4])
                if n["tag"] in ("h1","h2","h3") and (heading:=label(document.text_of(n["children"]),512,audit)):
                    headings.append((n,heading,int(n["tag"][1])))
                    if not piece["title"]: piece["title"]=heading
            if not piece["title"]: piece["title"]=f"Chapter {idx}"
    if len(chapters)>5000: raise Reject("LIMIT_EXCEEDED")
    targets=set()
    for n,key in ctx.links:
        if (el:=ctx.anchors.get(key)) is not None: targets.add(id(el))
    for n,k,refs in ctx.idrefs:
        for key in refs:
            if (el:=ctx.anchors.get(key)) is not None: targets.add(id(el))
    for rows in groups.values():
        for row in rows:
            if (el:=ctx.anchors.get(row["key"])) is not None: targets.add(id(el))
    if not groups["nav"]: targets.update(id(n) for n,_,_ in headings)
    if not groups["pages"]: targets.update(id(n) for _,n,_ in ctx.page_nodes)
    style_ids={}; styles={}
    for ch in chapters:
        serial=0
        for n,_,_ in ir.nodes(ch["body"]):
            if not isinstance(n,dict): continue
            if id(n) in targets:
                serial+=1; n["attrs"]["id"]=f"a{serial:04}"
            if safe:=ctx.node_styles.get(id(n)):
                key=tuple(sorted(safe.items()))
                if key not in style_ids:
                    name="c"+str(len(styles)+1); styles[name]=dict(key); style_ids[key]=name
                n["attrs"]["class"]=style_ids[key]
    def href(key):
        path,frag=key
        if path not in starts: return ""
        n=ctx.anchors.get(key) if frag else None
        if n is not None and "id" in n["attrs"] and id(n) in positions:
            return f'c{positions[id(n)]:04}.xhtml#'+n["attrs"]["id"]
        if frag: record(audit,"LINK_FRAGMENT_LOST")
        return f"c{starts[path]:04}.xhtml"
    for n,key in ctx.links:
        if n["tag"]!="a": continue
        if url:=href(key): n["attrs"]["href"]=url
        else: n["tag"]="span"; record(audit,"LINK_TARGET_MISSING")
    for n,k,refs in ctx.idrefs:
        remapped=[]
        for key in refs:
            a=ctx.anchors.get(key)
            if a and id(a) in positions and positions[id(a)]==positions.get(id(n)) and a["attrs"].get("id"): remapped.append(a["attrs"]["id"])
        if remapped: n["attrs"][k]=" ".join(remapped)
    def target(n):
        return f'c{positions[id(n)]:04}.xhtml#'+n["attrs"]["id"]
    nav={}
    for g,rows in groups.items():
        nav[g]=[]
        parents={}
        for row in rows:
            d=row["depth"]; url=href(row["key"]) or parents.get(d-1)
            if url:
                out={k:v for k,v in row.items() if k!="key"}; out["href"]=url; nav[g].append(out)
                parents[d]=url
    if not nav["nav"]:
        nav["nav"]=[{"label":s,"href":target(n),"depth":d} for n,s,d in headings] or [
            {"label":ch["title"],"href":f"c{i:04}.xhtml","depth":1} for i,ch in enumerate(chapters,1)]
    if not nav["pages"]:
        nav["pages"]=[{"label":s,"href":target(n),"depth":1} for _,n,s in ctx.page_nodes if id(n) in positions]
    if not nav["landmarks"]:
        nav["landmarks"]=[{"label":"Start","href":"c0001.xhtml","depth":1,"type":"bodymatter"}]
    cover=None
    if cover_path and cover_path in entries: cover=ctx.image("",cover_path)
    if not cover: cover=first_image
    # Prune assets replaced by fixed-page rendering and renumber in the order
    # a fresh pass will encounter them. An unreferenced explicit cover goes last.
    image_order={}
    for ch in chapters:
        for n,_,_ in ir.nodes(ch["body"]):
            if isinstance(n,dict) and n["tag"]=="img":
                old=int(n["attrs"]["src"].split("/")[-1][1:-4])
                image_order.setdefault(old,len(image_order)+1)
                n["attrs"]["src"]=f"../i/i{image_order[old]:04}.png"
    if cover:
        image_order.setdefault(cover,len(image_order)+1)
        cover=image_order[cover]
    ctx.images=[ctx.images[i-1] for i in image_order]
    outstats=Counter({k:0 for k in stats})
    outstats["navigation_entries"]=len(nav["nav"])
    outtext=[]
    for ch in chapters:
        outtext.append(document.text_of(ch["body"]))
        for n,_,_ in ir.nodes(ch["body"]):
            if not isinstance(n,dict): continue
            t=n["tag"]; a=n["attrs"]; sem=set(a.get("epub:type","").split()); role=a.get("role")
            if t in document.HEAD: outstats["headings"]+=1
            if t=="img": outstats["images"]+=1
            if t=="table": outstats["tables"]+=1
            if t=="a" and a.get("href","").startswith("c"): outstats["internal_links"]+=1
            if sem&document.NOTE or role in ("doc-footnote","doc-endnote"): outstats["footnotes"]+=1
            if "noteref" in sem or role=="doc-noteref": outstats["note_references"]+=1
    samples={"confusable":[],"url":[],"invisible":[]}
    for text in source_text:
        for kind,value,skeleton in report_strings(text):
            if len(samples[kind])<64:
                row={"untrusted_text":audit_string(value)}
                if skeleton: row["untrusted_skeleton"]=audit_string(skeleton)
                if row not in samples[kind]: samples[kind].append(row)
    audit["text_review"]=samples
    pct,size1,size2,hash1,hash2,bag=retention(source_text,outtext)
    audit.update({"fidelity_source":dict(stats,characters=size1,normalized_sha256=hash1),
                  "fidelity_output":dict(outstats,characters=size2,normalized_sha256=hash2),
                  "fidelity":{"character_retention":pct,"character_multiset_retention":bag,"method":"ordered_nonoverlapping_character_matches"},"recovered":bool(ctx.recovered),
                  "resource_dispositions":[{"resource":i,"disposition":"regenerated" if k in ctx.used else "dropped",
                    "reason":"REACHABLE" if k in ctx.used else "UNREACHABLE_OR_UNSUPPORTED"} for i,k in enumerate(sorted(entries),1)]})
    for kind in ("attribute","element"):
        values=audit.pop("dropped_"+kind+"s",{})
        audit["dropped_"+kind+"s"]=[{"untrusted_name":k,"count":v} for k,v in sorted(values.items())]
    if pct<float(options.get("retention_pass",98)): record(audit,"LOW_RETENTION")
    audit["dropped_css"]=[{"untrusted_name":audit_string(k),"count":v}
                          for k,v in sorted(audit.pop("css_drop_counts",{}).items())]
    audit["reason_codes"]=sorted(audit["counts"])
    direction=spine.get("page-progression-direction","")
    return {"title":title,"language":language,"metadata":metadata_ir,"credits":credits,"chapters":chapters,"images":ctx.images,
            "cover":cover,"direction":direction if direction in ("rtl","ltr") else "","styles":styles,**nav},audit
