"""Verification of canonical output. Browser and Java validators see rebuilt bytes."""
import hashlib
import io
import json
import posixpath
import re
from urllib.parse import urlsplit

import html5lib
from lxml import etree as ET
import nh3

from . import ir
from .errors import Reject
from .package import XHTML, MATH, EPUB, OPF, DC, NCX, MIME, XML, BASE_CSS, archive
from .zipgate import read_zip


def gate(ok, code, detail=""):
    if not ok:
        raise Reject("GATE_"+code,detail)


NS = {"http://www.w3.org/XML/1998/namespace":"xml",EPUB:"epub",
      "http://www.w3.org/2000/xmlns/":"xmlns"}


def attribute(name):
    if name.startswith("{"):
        uri,local = name[1:].split("}",1)
        if NS.get(uri)=="xmlns" and local=="xmlns": return "xmlns"
        return NS.get(uri,uri)+":"+local
    return name


def events(root, xml=False):
    """Prefix spelling is normalized where HTML exposes a QName as a literal name."""
    out = []
    stack = [(root,False,{})]
    while stack:
        node,end,parent_ns = stack.pop()
        if end:
            out.append(["/"])
            if node.tail:
                out.append(["t",node.tail])
            continue
        uri,name = node.tag[1:].split("}",1) if node.tag.startswith("{") else ("",node.tag)
        attrs = {attribute(k):v for k,v in node.attrib.items()}
        nsmap = node.nsmap if xml else {}
        for k,v in nsmap.items():
            if parent_ns.get(k)!=v:
                attrs["xmlns:"+k if k else "xmlns"] = v
        out.append([uri,name,sorted(attrs.items())])
        if node.text:
            out.append(["t",node.text])
        stack.append((node,True,nsmap))
        stack.extend((child,False,nsmap) for child in reversed(list(node)))
    return out


def digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def parse(data):
    if any(s in data for s in (b"<!ENTITY",b"<![CDATA[",b"<!--",b"<!ATTLIST",b"<!ELEMENT",b"<!NOTATION")) or b"<?" in data[len(XML):]:
        raise Reject("GATE_TRIPWIRE","unexpected markup")
    try:
        return ET.fromstring(data,ET.XMLParser(no_network=True,load_dtd=False,resolve_entities=False,huge_tree=False))
    except ET.XMLSyntaxError as e:
        raise Reject("GATE_TRIPWIRE","invalid XML") from e


def compare_parsers(data):
    root = parse(data)
    x = events(root,xml=True)
    h = events(html5lib.parse(data.decode("utf-8"),treebuilder="etree",namespaceHTMLElements=True))
    if x != h:
        raise Reject("GATE_PARSER_DIFF",next((str(i) for i,(a,b) in enumerate(zip(x,h)) if a!=b),"length"))
    return root,digest(x)


def second_opinion(root):
    body = root.find(f"{{{XHTML}}}body")
    attrs = {tag:set(ir.GLOBAL)|ir.LOCAL.get(tag,set()) for tag in ir.HTML}
    for tag in ir.MATH:
        attrs[tag] = set(ir.MATH_ATTRS)|{"xmlns"}
    attrs["nav"].add("hidden")
    original = (body.text or "")
    # Serialize text nodes too, so ampersands and angle brackets stay data.
    from xml.sax.saxutils import escape
    original = escape(original)+''.join(ET.tostring(c,encoding="unicode",method="xml") for c in body)
    # lxml includes inherited xmlns declarations at fragment roots.
    for ns in (f' xmlns="{XHTML}"',f' xmlns:epub="{EPUB}"'):
        original = original.replace(ns,"")
    clean = nh3.clean(original,tags=ir.HTML|ir.MATH,attributes=attrs,
                      url_schemes={"https"},link_rel=None,clean_content_tags=set())
    before = events(html5lib.parseFragment(original))
    after = events(html5lib.parseFragment(clean))
    gate(before==after,"SECOND_SANITISER")


def css_gate(data):
    from .css import valid_declaration
    sheet = data.decode("utf-8")
    prefix,split,rules = sheet.partition(BASE_CSS)
    gate(split and re.fullmatch(r"(?:@font-face \{ font-family: F\d+; src: url\(\.\./f/f\d+\.ttf\); \}\n)*(?:body \{ font-family: (?:F\d+, )+serif; \}\n)?",prefix) is not None,"TRIPWIRE","css prefix")
    import tinycss2
    for r in tinycss2.parse_stylesheet(rules,skip_whitespace=True,skip_comments=False):
        gate(r.type=="qualified-rule" and re.fullmatch(r"\.c[1-9][0-9]*(?:::(?:first-line|first-letter))?",tinycss2.serialize(r.prelude).strip()),"TRIPWIRE","css selector")
        for d in tinycss2.parse_declaration_list(r.content,skip_whitespace=True,skip_comments=False):
            gate(d.type=="declaration" and not d.important,"TRIPWIRE","declaration")
            v=tinycss2.serialize(d.value).strip()
            canonical=valid_declaration(d.name,v)
            generated_family=d.name=="font-family" and re.fullmatch(r"(?:F[1-9][0-9]*, )+(?:serif|sans-serif|monospace)",v)
            gate(canonical==v or generated_family,"TRIPWIRE","css value")


def inspect_candidate(data,options):
    entries,anomalies = read_zip(data)
    gate(not anomalies and entries.get("mimetype")==MIME and archive(entries)==data,"CONTAINER")
    css_gate(entries["OEBPS/s/style.css"])
    allowed_files = re.compile(r"(?:mimetype|META-INF/(?:container\.xml|com\.apple\.ibooks\.display-options\.xml)|OEBPS/(?:package\.opf|toc\.ncx|nav\.xhtml|s/style\.css|i/i[0-9]{4,}\.(?:png|jpg)|f/f[0-9]+\.ttf|t/c[0-9]{4,}\.xhtml))")
    gate(all(allowed_files.fullmatch(p) for p in entries),"TRIPWIRE","archive names")
    opf = parse(entries["OEBPS/package.opf"])
    manifest = {}
    for e in opf.findall(f"{{{OPF}}}manifest/{{{OPF}}}item"):
        path = "OEBPS/"+e.get("href","")
        gate(path in entries and path not in manifest and set(e.get("properties","").split()) <= {"cover-image","nav","mathml"},"TRIPWIRE","manifest")
        manifest[path] = e.get("id")
    gate(set(manifest)=={p for p in entries if p.startswith("OEBPS/") and not p.endswith(".opf")},"TRIPWIRE","manifest coverage")
    ids,targets,trees = {},[],{}
    texts = []
    for path,raw in entries.items():
        if not path.endswith(".xhtml"):
            continue
        root,trees[path] = compare_parsers(raw)
        if path.startswith("OEBPS/t/"):
            texts.append((int(path.rsplit("/c",1)[1].split(".")[0]),"".join(root.find(f"{{{XHTML}}}body").itertext())))
        ids[path] = set()
        for e in root.iter():
            tag=ET.QName(e).localname
            uri=ET.QName(e).namespace
            math=uri==MATH
            allowed = ir.MATH if math else ir.HTML|{"html","head","body","title","meta","link"}
            gate(uri in (XHTML,MATH) and tag in allowed,"TRIPWIRE","element")
            keys={attribute(k) for k in e.attrib}
            allowed_attrs = ir.MATH_ATTRS if math else ir.GLOBAL|ir.LOCAL.get(tag,set())
            extra = {"link":{"href","type","rel"},"meta":{"charset","name","content"}}.get(tag,set())
            if path=="OEBPS/nav.xhtml" and tag=="nav":
                extra=extra|{"hidden"}
            gate(keys<=allowed_attrs|extra,"TRIPWIRE","attribute")
            if "id" in e.attrib:
                value=e.get("id")
                gate(value not in ids[path] and re.fullmatch(ir.ID,value),"TRIPWIRE","id")
                ids[path].add(value)
            for name in ("href","src"):
                if name not in e.attrib:
                    continue
                v=e.get(name)
                u=urlsplit(v)
                if u.scheme or u.netloc:
                    gate(tag=="a" and options.get("links")=="live-https" and u.scheme=="https" and u.hostname and not u.username and not u.password,"TRIPWIRE","scheme")
                    continue
                dest=posixpath.normpath(posixpath.join(posixpath.dirname(path),u.path)) if u.path else path
                gate(dest in entries and not u.query,"TRIPWIRE","reference")
                if u.fragment:
                    targets.append((dest,u.fragment))
            for name in ("headers","aria-describedby","aria-labelledby"):
                targets.extend((path,v) for v in e.get(name,"").split())
        second_opinion(root)
    gate(all(frag in ids.get(path,set()) for path,frag in targets),"TRIPWIRE","missing ID")
    normalized=" ".join(" ".join(t for _,t in sorted(texts)).split())
    return {"trees":trees,"count":len(entries),"text_sha256":hashlib.sha256(normalized.encode()).hexdigest(),
            "characters":len(normalized)}
