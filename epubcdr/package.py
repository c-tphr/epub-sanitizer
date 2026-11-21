"""Generate every archive member from validated data, using canonical encodings."""
import hashlib
import io
import struct
import uuid
import zipfile
from xml.sax.saxutils import escape

from PIL import Image

from . import ir
from .errors import Reject

XHTML = "http://www.w3.org/1999/xhtml"
EPUB = "http://www.idpf.org/2007/ops"
MATH = "http://www.w3.org/1998/Math/MathML"
OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
NCX = "http://www.daisy.org/z3986/2005/ncx/"
XML = '<?xml version="1.0" encoding="UTF-8"?>\n'
BASE_CSS = ("img { max-width: 100%; height: auto; }\n"
            "table { border-collapse: collapse; }\npre { white-space: pre-wrap; }\n"
            "h1, h2, h3 { break-after: avoid; }\n")
CONTAINER = (XML + '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
             '<rootfiles><rootfile full-path="OEBPS/package.opf" media-type="application/oebps-package+xml"/>'
             '</rootfiles></container>').encode()
APPLE = (XML + '<display_options><platform name="*"><option name="specified-fonts">true</option>'
         '</platform></display_options>').encode()
MIME = b"application/epub+zip"


def attr(value):
    return escape(value, {'"': "&quot;", "\n": "&#10;", "\t": "&#9;"})


def attributes(items):
    return "".join(f' {k}="{attr(v)}"' for k,v in sorted(items.items()))


def markup(body, images=()):
    output = []
    stack = [(node,False) for node in reversed(body)]
    while stack:
        node, closing = stack.pop()
        if isinstance(node,str):
            output.append(escape(node))
            continue
        tag = node["tag"]
        if closing:
            output.append(f"</{tag}>")
            continue
        attrs = dict(node["attrs"])
        if tag == "math":
            attrs["xmlns"] = MATH
        if tag == "img":
            idx = int(attrs["src"].split("/")[-1][1:-4]) - 1
            attrs["src"] = "../" + images[idx]
        output.append("<" + tag + attributes(attrs) + ("/>" if tag in ir.VOID else ">"))
        if tag not in ir.VOID:
            stack.append((node,True))
            stack.extend((child,False) for child in reversed(node["children"]))
    return "".join(output)


def xhtml(language, title, content, style, viewport=None):
    extra = ""
    if viewport:
        extra = f'<meta name="viewport" content="width={viewport[0]}, height={viewport[1]}"/>'
    return (XML + '<!DOCTYPE html>\n' + f'<html xmlns="{XHTML}" xmlns:epub="{EPUB}" lang="{attr(language)}" xml:lang="{attr(language)}">'
            + '<head><meta charset="utf-8"/><title>' + escape(title) + '</title>'
            + f'<link href="{style}" rel="stylesheet" type="text/css"/>{extra}</head><body>'
            + content + '</body></html>').encode()


def _save(image, fmt, **options):
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **options)
    return buffer.getvalue()


KINDLE_CAP = 50_000_000

def jpeg_step(image,quality):
    data=_save(image,"JPEG",quality=quality,subsampling=0,optimize=False,progressive=False)
    with Image.open(io.BytesIO(data),formats=["JPEG"]) as check:
        return data,check.copy()

def kindle_representation(image):
    # Choose the same representation of an already stable pixel grid on both
    # passes, even when size pressure selected a lower quality on the first pass.
    pixels=image.tobytes()
    for quality in (85,80,75,70):
        data,decoded=jpeg_step(image,quality)
        if decoded.tobytes()==pixels: return data
    return None

def encode_image(image, fixed, options, quality=85):
    pixels = ir.pixel_bytes(image)
    if "dct" in image:
        if not options.get("jpeg_lossless") or options.get("requantize") or max(image["width"],image["height"])>(3200 if fixed else 2048):
            raise Reject("IR_INVALID","unexpected DCT payload")
        from .jpeg import encode
        canonical=encode(image,pixels)
        if quality==85: return "jpg",canonical
    im = Image.frombytes(image["mode"], (image["width"],image["height"]), pixels)
    max_side = 3200 if fixed else 2048
    if max(im.size) > max_side:
        im.thumbnail((max_side,max_side), Image.Resampling.LANCZOS)
    if im.mode == "RGBA" and im.getextrema()[3] == (255,255):
        im = im.convert("RGB")
    if options.get("requantize"):
        # Canonical quantisation: applying it again leaves the pixel grid unchanged.
        import numpy as np
        values=np.array(im)
        channels=values[:,:,:3] if im.mode=="RGBA" else values
        # The target bit depends on the coordinate and upper bits only. Each
        # channel changes by at most one and a second pass is a fixed point.
        for y,row in enumerate(channels):
            pos=np.arange(row.size,dtype=np.uint32).reshape(row.shape)
            noise=((pos*2654435761+(y*2246822519 & 0xffffffff)+(row>>1))>>13)&1
            row[:]=(row & 254)|noise.astype(np.uint8)
        im=Image.fromarray(values)
    if im.mode != "RGBA" and not options.get("requantize") and im.getcolors(256) is None:
        # Lossy encoding is generally not a fixed point. Verify convergence within a
        # small fixed budget. Preserve the original decoded pixels on non-convergence.
        cur=im
        if options["profile"]=="kindle" and quality==85:
            fixed_data=kindle_representation(cur)
            if fixed_data:
                if options.get("jpeg_lossless"):
                    from .jpeg import canonicalize_generated
                    fixed_data=canonicalize_generated(fixed_data)
                return "jpg",fixed_data
        for _ in range(4):
            encoded,decoded=jpeg_step(cur,quality)
            if decoded.tobytes()==cur.tobytes() and decoded.getcolors(256) is None:
                if options["profile"]=="kindle": encoded=kindle_representation(decoded)
                if options.get("jpeg_lossless"):
                    from .jpeg import canonicalize_generated
                    encoded=canonicalize_generated(encoded)
                return "jpg",encoded
            cur=decoded
    return "png", _save(im,"PNG",compress_level=6,optimize=False)


def navigation(entries, kind, start=0):
    """Build a nested list, flattening a missing intermediate input level."""
    if not entries:
        return ""
    top = []
    parents = []
    baseline = entries[0]["depth"]
    for e in entries:
        depth = min(max(e["depth"]-baseline,0), len(parents))
        parents = parents[:depth]
        item = (e,[])
        (parents[-1][1] if parents else top).append(item)
        parents.append(item)
    serial = start
    def group(items):
        nonlocal serial
        parts = []
        for e, children in items:
            serial += 1
            n = serial
            target = 't/' + attr(e["href"])
            label = escape(e["label"] or "Section")
            if kind == "ncx":
                parts.append(f'<navPoint id="p{n}"><navLabel><text>{label}</text></navLabel><content src="{target}"/>{group(children)}</navPoint>')
            else:
                semantics = f' epub:type="{attr(e["type"])}"' if "type" in e else ""
                nested = '<ol>'+group(children)+'</ol>' if children else ""
                parts.append(f'<li><a{semantics} href="{target}">{label}</a>{nested}</li>')
        return "".join(parts)
    return group(top)


def archive(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out,"w",allowZip64=False) as z:
        for name in ["mimetype",*sorted(files.keys()-{"mimetype"})]:
            info = zipfile.ZipInfo(name,(1980,1,1,0,0,0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info,files[name],compress_type=zipfile.ZIP_STORED if name=="mimetype" else zipfile.ZIP_DEFLATED,compresslevel=6)
    return out.getvalue()


def package(book, options):
    ir.validate(book,options)
    fixed=book["metadata"].get("rendition:layout")==["pre-paginated"]
    images=[encode_image(img,fixed,options) for img in book["images"]]
    result,provenance=_assemble(book,options,images)
    if options["profile"]!="kindle" or len(result)<=KINDLE_CAP: return result,provenance
    # Try the largest assets first. Keep a replacement only if it saves bytes.
    for quality in (80,75,70):
        for index in sorted(range(len(images)),key=lambda i:-len(images[i][1])):
            candidate=encode_image(book["images"][index],fixed,options,quality)
            if len(candidate[1])>=len(images[index][1]): continue
            images[index]=candidate
            result,provenance=_assemble(book,options,images)
            if len(result)<=KINDLE_CAP: return result,provenance
    raise Reject("OVERSIZE")

def _assemble(book,options,encoded_images):
    from .fonts import make_fonts
    files = {"mimetype":MIME, "META-INF/container.xml":CONTAINER}
    manifest = []
    def member(name, data, ident, media, properties=""):
        files["OEBPS/"+name] = data
        prop = f' properties="{properties}"' if properties else ""
        manifest.append(f'<item href="{name}" id="{ident}" media-type="{media}"{prop}/>')
    images = []
    for num,(ext,data) in enumerate(encoded_images,1):
        path = f"i/i{num:04}.{ext}"
        images.append(path)
        member(path,data,f"i{num}","image/png" if ext=="png" else "image/jpeg","cover-image" if num==book["cover"] else "")
    fonts, fontcss, provenance = make_fonts(book,options)
    for i, data in enumerate(fonts,1):
        member(f"f/f{i:02}.ttf",data,f"f{i}","font/ttf")
    if fonts:
        files["META-INF/com.apple.ibooks.display-options.xml"] = APPLE
    rules = []
    for name,rule in sorted(book["styles"].items()):
        groups = {}
        for key,value in sorted(rule.items()):
            pseudo,sep,prop = key.partition("/")
            selector = "."+name+("::"+pseudo if sep else "")
            if (prop if sep else key)=="font-family":
                matching=["F"+str(i) for i,f in enumerate(provenance,1) if value in f["families"]]
                if matching: value=", ".join([*matching,value])
            groups.setdefault(selector,[]).append((prop if sep else key)+": "+value+";")
        for selector,decls in sorted(groups.items()):
            rules.append(selector+" { "+" ".join(decls)+" }\n")
    style = fontcss + BASE_CSS + "".join(rules)
    member("s/style.css",style.encode(),"s","text/css")
    spine = []
    lang,title = book["language"],book["title"]
    for num,ch in enumerate(book["chapters"],1):
        body = markup(ch["body"],images)
        member(f"t/c{num:04}.xhtml",xhtml(lang,ch["title"],body,"../s/style.css",ch.get("viewport")),f"c{num}","application/xhtml+xml","mathml" if "<math " in body else "")
        linear = '' if ch["linear"] else ' linear="no"'
        spread = f' properties="{ch["spread"]}"' if ch.get("spread") else ""
        spine.append(f'<itemref idref="c{num}"{linear}{spread}/>')
    nav = book["nav"] or [{"label": ch["title"],"href":f"c{i:04}.xhtml","depth":1} for i,ch in enumerate(book["chapters"],1)]
    navparts = []
    for key,label,values in (("toc","Contents",nav),("landmarks","Landmarks",book["landmarks"]),("page-list","Pages",book["pages"])):
        if values:
            hidden = ' hidden="hidden"' if key != "toc" else ""
            navparts.append(f'<nav epub:type="{key}"{hidden}><h1>{label}</h1><ol>'+navigation(values,key)+'</ol></nav>')
    member("nav.xhtml",xhtml(lang,"Contents","".join(navparts),"s/style.css"),"nav","application/xhtml+xml","nav")
    credits=book.get("credits") or []
    primary_titles = [r for r in credits if r["kind"]=="title"]
    if not primary_titles: credits=[{"kind":"title","value":title,"refinements":[]},*credits]
    meta = []
    for i,row in enumerate(credits,1):
        kind=row["kind"]
        attrs={"xml:lang":row["language"]} if row.get("language") else {}
        if row["refinements"]: attrs["id"]=f"credit{i}"
        meta.append(f'<dc:{kind}'+attributes(attrs)+'>'+escape(row["value"])+f'</dc:{kind}>')
        for ref in row["refinements"]:
            attrs={"refines":f"#credit{i}","property":ref["property"]}
            if ref["property"]=="role": attrs["scheme"]="marc:relators"
            if ref.get("language"): attrs["xml:lang"]=ref["language"]
            meta.append('<meta'+attributes(attrs)+'>'+escape(ref["value"])+'</meta>')
    collections=book["metadata"].get("belongs-to-collection",[])
    for i,value in enumerate(collections):
        meta.append(f'<meta id="series{i+1}" property="belongs-to-collection">{escape(value)}</meta>')
        for prop in ("collection-type","group-position"):
            values=book["metadata"].get(prop,[])
            if i<len(values): meta.append(f'<meta property="{prop}" refines="#series{i+1}">{escape(values[i])}</meta>')
    for key, values in sorted(book["metadata"].items()):
        if key in ("belongs-to-collection","collection-type","group-position") or any(r["kind"]==key for r in credits):
            continue
        for value in values:
            if key in ir.DC:
                meta.append(f'<dc:{key}>{escape(value)}</dc:{key}>')
            else:
                meta.append(f'<meta property="{key}">{escape(value)}</meta>')
    if book["cover"] is not None:
        meta.append(f'<meta name="cover" content="i{book["cover"]}"/>')
    # Derive the identifier from framed canonical members, including metadata and NCX.
    # UUID slots are generated directly, never located by replacing a text sentinel.
    def ncx(uid):
        return (XML + f'<ncx xmlns="{NCX}" version="2005-1"><head><meta name="dtb:uid" content="{uid}"/></head>'
                + f'<docTitle><text>{escape(title)}</text></docTitle><navMap>'+navigation(nav,"ncx")+'</navMap></ncx>').encode()
    member("toc.ncx",ncx(""),"ncx","application/x-dtbncx+xml")
    def opf(uid):
        direction = f' page-progression-direction="{book["direction"]}"' if book["direction"] else ""
        return (XML + f'<package xmlns="{OPF}" version="3.0" unique-identifier="uid"><metadata xmlns:dc="{DC}">'
                + f'<dc:identifier id="uid">{uid}</dc:identifier><dc:language>{lang}</dc:language>'
                + '<meta property="dcterms:modified">2026-11-21T00:00:00Z</meta>'+''.join(meta)
                + '</metadata><manifest>'+''.join(manifest)+f'</manifest><spine toc="ncx"{direction}>'+''.join(spine)+'</spine></package>').encode()
    files["OEBPS/package.opf"] = opf("")
    digest = hashlib.sha256()
    for name, data in sorted(files.items()):
        digest.update(name.encode()+b"\0"+struct.pack(">Q",len(data))+data)
    uid = "urn:uuid:"+str(uuid.uuid5(uuid.NAMESPACE_URL,"epubcdr:"+digest.hexdigest()))
    files["OEBPS/package.opf"] = opf(uid)
    files["OEBPS/toc.ncx"] = ncx(uid)
    result = archive(files)
    return result,provenance
