"""Decode before scanning. The only DTD the parser sees is generated here."""
import codecs
import html.entities
import re
from lxml import etree
from charset_normalizer import from_bytes
from .errors import Reject

XML = "http://www.w3.org/XML/1998/namespace"
XHTML = "http://www.w3.org/1999/xhtml"
SVG = "http://www.w3.org/2000/svg"
MATH = "http://www.w3.org/1998/Math/MathML"
EPUB = "http://www.idpf.org/2007/ops"
XI = "http://www.w3.org/2001/XInclude"
ENC = re.compile(r"""^\s*<\?xml\s+[^?]{0,500}?encoding\s*=\s*['"]([\w.-]+)['"]""", re.I)
DCL = re.compile(r"<\?xml\s+[^?<>]*\?>")
Q = r"""(?:"[^"<>\[\]]*"|'[^'<>\[\]]*')"""
DOCTYPE = re.compile(r"<!DOCTYPE\s+[A-Za-z_][\w.:-]*(?:\s+(?:PUBLIC\s+"+Q+r"\s+"+Q+r"|SYSTEM\s+"+Q+r"))?\s*>")
LEGACY = ["cp1252","shift_jis","euc_jp","gb18030","big5","euc_kr"] + [f"iso8859-{i}" for i in (*range(1,12),13,14,15,16)]
ALLOWED = {codecs.lookup(n).name for n in LEGACY + ["utf-8","utf-16","utf-16le","utf-16be"]}
ENTITIES = {k[:-1]:ord(v) for k,v in html.entities.html5.items() if k.endswith(";") and len(v)==1 and k[:-1] not in ("amp","quot","lt","gt","apos")}


def decode(data):
    if len(data) > 10 * 1024**2:
        raise Reject("LIMIT_EXCEEDED")
    codec = None
    for bom, enc in [(codecs.BOM_UTF32_BE, "reject"), (codecs.BOM_UTF32_LE, "reject"), (codecs.BOM_UTF16_BE, "utf-16-be"), (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF8,"utf-8")]:
        if data.startswith(bom):
            if enc == "reject":
                raise Reject("XML_ENCODING")
            codec, data = enc, data[len(bom):]
            break
    try:
        probe = data[:1024].decode(codec or "ascii", errors="ignore")
        match = ENC.search(probe)
        declared = codecs.lookup(match[1]).name if match else None
        if declared and declared not in ALLOWED or codec and declared and not (declared == codec or declared == "utf-16" and codec.startswith("utf-16")):
            raise Reject("XML_ENCODING")
        if not codec and (b"\x00" in data or declared and declared.startswith("utf-16")):
            raise Reject("XML_ENCODING")
        try:
            return data.decode(codec or declared or "utf-8")
        except UnicodeDecodeError:
            if codec:
                raise
            guess = from_bytes(data, cp_isolation=LEGACY).best()
            if guess is None:
                raise
            return data.decode(guess.encoding)
    except (UnicodeError, LookupError, ValueError):
        raise Reject("XML_ENCODING") from None


def checked_tree(root):
    count = text_count = 0
    stack = [(root, 1)]
    while stack:
        el, depth = stack.pop()
        if not isinstance(el.tag, str):
            continue
        count += 1
        text_count += bool(el.text) + bool(el.tail)
        if depth > 256 or count > 200000 or text_count > 200000 or len(el.attrib) > 64 or any(len(v) > 65536 for v in el.attrib.values()):
            raise Reject("LIMIT_EXCEEDED")
        if el.tag in ("{"+XI+"}include", "xi:include", "xi:include".upper()):
            raise Reject("XML_XINCLUDE")
        stack.extend((c, depth + 1) for c in el)
    return root


def scan(text):
    # Conservative preflight applies even when content later enters HTML recovery.
    if re.search(r"<!ENTITY\b", text, re.I):
        raise Reject("XML_ENTITY_DECL")
    if re.search(r"<\s*xi:include\b", text, re.I):
        raise Reject("XML_XINCLUDE")
    i = 0
    dtd = False
    while True:
        m = re.match(r"\s*", text[i:i+65536])
        if m.end():
            i += m.end()
            continue
        if text.startswith("<!--", i):
            j = text.find("-->", i + 4)
            if j < 0:
                break
            i = j + 3
        elif text.startswith("<?", i):
            j = text.find("?>", i + 2)
            if j < 0:
                raise Reject("PACKAGE_INVALID")
            i = j + 2
        elif text.startswith("<!DOCTYPE", i):
            if "[" in text[i:text.find(">", i) + 1]:
                raise Reject("XML_INTERNAL_SUBSET")
            m = DOCTYPE.match(text, i)
            if dtd or not m:
                raise Reject("PACKAGE_INVALID")
            dtd = True
            i = m.end()
        else:
            break
    body = text[i:]
    if re.search(r"<!DOCTYPE\b", body, re.I):
        raise Reject("PACKAGE_INVALID")
    return body


def parse(data, *, recover=False):
    body = scan(decode(data))
    names = set(re.findall(r"&([A-Za-z][A-Za-z0-9]{0,35});",body)) & ENTITIES.keys()
    subset = "".join(f'<!ENTITY {name} "&#{ENTITIES[name]};">' for name in sorted(names))
    prefix = ("<!DOCTYPE root [" + subset + "]>") if names else ""
    parser = etree.XMLParser(resolve_entities=True, load_dtd=False, no_network=True, dtd_validation=False, huge_tree=False, remove_comments=True, remove_pis=True, recover=False)
    try:
        root = etree.fromstring((prefix + body).encode(), parser=parser)
    except etree.XMLSyntaxError as exc:
        if "excessive depth" in str(exc).lower() or "resource limit" in str(exc).lower():
            raise Reject("LIMIT_EXCEEDED") from None
        if not recover:
            raise Reject("PACKAGE_INVALID") from None
        import html5lib
        root = html5lib.parse(body, treebuilder="etree", namespaceHTMLElements=True)
        return checked_tree(root), True
    return checked_tree(root), False


def local(el):
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def plain(el):
    return "".join(el.itertext())
