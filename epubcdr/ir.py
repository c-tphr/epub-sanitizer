"""The output writer's trust boundary. Accept data only in a closed vocabulary."""
from __future__ import annotations

import base64
import binascii
import re
from typing import TypedDict
from urllib.parse import urlsplit

from .errors import Reject


class Element(TypedDict):
    tag: str
    attrs: dict[str, str]
    children: list[str | Element]


class Chapter(TypedDict):
    title: str
    linear: bool
    body: list[str | Element]


HTML = set("""section article aside header footer nav main div p blockquote pre hr address figure
figcaption h1 h2 h3 h4 h5 h6 ul ol li dl dt dd table caption colgroup col thead tbody tfoot
tr th td a abbr b bdi bdo br cite code del dfn em i ins kbd mark q ruby rb rt rp s samp
small span strong sub sup time u var wbr img""".split())
MATH = set("""math mrow mi mn mo mtext ms mspace mfrac msqrt mroot msub msup msubsup munder
mover munderover mmultiscripts mprescripts none mtable mtr mtd mstyle mpadded mphantom
menclose merror""".split())
VOID = set("hr br img col wbr".split())
DC = set("creator contributor publisher date subject rights description identifier".split())
META = set("""belongs-to-collection group-position collection-type rendition:layout rendition:orientation
rendition:spread schema:accessMode schema:accessModeSufficient schema:accessibilityFeature
schema:accessibilityHazard""".split())
LANG = r"(?:[A-Za-z]{2,8}|[xX](?=-))(?:-[A-Za-z0-9]{1,8})*"
TARGET = r"c[0-9]{4,5}\.xhtml(?:#(?:a[0-9]{4,}|n[1-9][0-9]*))?"
ID = r"(?:a[0-9]{4,}|n[1-9][0-9]*)"
IMAGE = r"\.\./i/i([0-9]{4,})\.png"
SEMANTICS = set("""abstract acknowledgments afterword appendix assessment backmatter bibliography
biblioentry biblioref bodymatter bridgehead chapter colophon conclusion contributors copyright-page
cover dedication division endnote endnotes epigraph epilogue errata example figure footnote footnotes
foreword frontmatter fulltitle glossary glossdef glossref glossterm half-title half-title-page halftitlepage
help imprint index introduction keywords label landmark landmarks loi lot note noteref notice ordinal
page-list pagebreak part preamble preface prologue pullquote qna rearnote rearnotes revision-history
sidebar subtitle tip title titlepage toc volume credit credits learning-objective z3998:poem""".split())
ROLES = set("""article cell columnheader definition document figure group heading img list listitem
math note paragraph presentation region row rowgroup rowheader table term""".split()) | {
    "doc-" + s for s in """abstract acknowledgments afterword appendix backlink biblioentry bibliography
biblioref chapter colophon conclusion cover credit credits dedication endnote endnotes epigraph
epilogue errata example footnote foreword glossary glossref index introduction noteref notice
pagebreak pagefooter pageheader pagelist part preface prologue pullquote qna subtitle tip toc""".split()
}
MATH_ATTRS = set("""display displaystyle scriptlevel mathvariant mathsize mathcolor mathbackground dir
linethickness stretchy fence separator lspace rspace accent accentunder columnalign rowalign
columnspan rowspan notation alttext""".split())
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069\ufff9-\uffff]")
GLOBAL = set("id class lang xml:lang dir title epub:type role aria-label aria-labelledby aria-describedby aria-hidden".split())
LOCAL = {"a": {"href"}, "img": set("src alt width height".split()), "td": set("colspan rowspan headers".split()),
         "th": set("colspan rowspan headers scope".split()), "col": {"span"}, "colgroup": {"span"},
         "ol": {"start","reversed","type"}, "time": {"datetime"}}


def require(condition, detail):
    if not condition:
        raise Reject("IR_INVALID", detail)


SPECIAL_TEXT = re.compile(r"[\u00ad\u061c\u200b-\u200f\u2060\ue000-\uf8ff\ufdd0-\ufdef\ufe00-\ufe0f\U0000fffe-\U0010ffff]")

def string(value, max_len=65536, strict=False):
    require(isinstance(value, str) and len(value) <= max_len and not CONTROL.search(value), "text")
    if SPECIAL_TEXT.search(value):
        from .unicode_policy import filter_text
        require(filter_text(value,strict=strict)==value,"Unicode policy")


def shape(value, required, optional=()):
    require(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional), "object fields")


def nodes(items):
    stack = [(item, 1, False) for item in reversed(items)]
    while stack:
        node, depth, math = stack.pop()
        yield node, depth, math
        if isinstance(node, dict):
            children = node.get("children")
            require(isinstance(children, list), "children")
            stack.extend((child, depth + 1, math or node["tag"] == "math") for child in reversed(children))


def valid_attrs(tag, attrs, math, styles, images, options):
    require(isinstance(attrs, dict), "attributes")
    allowed = MATH_ATTRS if math else GLOBAL | LOCAL.get(tag, set())
    for key, val in attrs.items():
        require(key in allowed, "attribute " + str(key)[:36])
        string(val,strict=True)
        if math:
            from .mathml import attribute as math_attribute
            require(math_attribute(key,val)==val,"math attribute")
            continue
        if key == "href":
            live = options.get("links") == "live-https" and val.startswith("https://")
            if live:
                u = urlsplit(val)
                require(u.hostname and not u.username and not u.password and not re.search(r"[\s\\]", val), "external link")
            else:
                require(re.fullmatch(TARGET, val), "internal link")
        elif key == "src":
            match = re.fullmatch(IMAGE, val)
            require(match and 1 <= int(match[1]) <= images, "image reference")
        elif key == "id":
            require(re.fullmatch(ID, val), "id")
        elif key in ("lang", "xml:lang"):
            require(re.fullmatch(LANG, val), "language")
        elif key == "dir":
            require(val in ("ltr","rtl","auto"), "direction")
        elif key == "class":
            require(val in styles, "class")
        elif key in ("headers","aria-labelledby","aria-describedby"):
            require(val.split() and all(re.fullmatch(ID,x) for x in val.split()), "ID references")
        elif key == "role":
            require(val in ROLES, "role")
        elif key == "epub:type":
            require(val.split() and set(val.split()) <= SEMANTICS, "semantics")
        elif key in ("width","height","colspan","rowspan","span","columnspan"):
            require(re.fullmatch(r"[1-9][0-9]{0,4}", val), "size")
        elif key in ("aria-hidden", "reversed","scope","type"):
            choices = {"aria-hidden": ("true","false"), "reversed": ("","reversed"),
                       "scope": ("col","row","colgroup","rowgroup"), "type": ("1","a","A","i","I")}
            require(val in choices[key], key)
        elif key == "start":
            require(re.fullmatch(r"-?[0-9]{1,9}", val), "start")
        elif key == "datetime":
            require(re.fullmatch(r"[0-9TWZ:.,+\- ]{1,48}", val), "datetime")
        elif math and key != "alttext":
            require(re.fullmatch(r"[A-Za-z0-9# .%+\-]{1,80}", val), "math attribute")
    if tag == "img":
        require("src" in attrs and "alt" in attrs, "image attributes")


def pixel_bytes(img):
    shape(img, ("mode","width","height","pixels"), ("dct",))
    mode, w, h = img["mode"], img["width"], img["height"]
    require(mode in ("L","RGB","RGBA") and type(w) is int and type(h) is int
            and 0 < w <= 35000000 and 0 < h <= 35000000 and w*h <= 35000000, "pixel dimensions")
    size = w*h*len(mode)
    require(isinstance(img["pixels"], str) and len(img["pixels"]) == 4*((size+2)//3), "pixel envelope")
    try:
        raw = base64.b64decode(img["pixels"], validate=True)
    except (ValueError, binascii.Error) as e:
        raise Reject("IR_INVALID", "pixel encoding") from e
    require(len(raw) == size, "pixel count")
    return raw


def validate(book, options):
    from .css import valid_declaration
    shape(book, ("title","language","metadata","chapters","nav","pages","landmarks","images","cover","direction","styles"), ("credits",))
    string(book["title"], 8192)
    require(re.fullmatch(LANG, book["language"]) and book["direction"] in ("","ltr","rtl"), "language or direction")
    require(isinstance(book["metadata"], dict) and set(book["metadata"]) <= DC | META, "metadata")
    for values in book["metadata"].values():
        require(isinstance(values, list) and len(values) <= 5000, "metadata list")
        for value in values:
            string(value, 8192)
    from .credits import KINDS,allowed
    credits=book.get("credits",[])
    require(isinstance(credits,list) and len(credits)<=5000,"credits")
    for row in credits:
        shape(row,("kind","value","refinements"),("language",))
        require(row["kind"] in KINDS,"credit kind")
        string(row["value"],512)
        require("language" not in row or re.fullmatch(LANG,row["language"]),"credit language")
        require(isinstance(row["refinements"],list) and len(row["refinements"])<=200,"refinements")
        for ref in row["refinements"]:
            shape(ref,("property","value"),("language",))
            string(ref["value"],512)
            require(allowed(row["kind"],ref["property"],ref["value"]),"refinement")
            require("language" not in ref or re.fullmatch(LANG,ref["language"]),"refinement language")
    styles = book["styles"]
    require(isinstance(styles, dict) and len(styles) <= 50000, "styles")
    positioned = set()
    for name, decls in styles.items():
        require(re.fullmatch(r"c[1-9][0-9]*", name) and isinstance(decls, dict) and decls, "style")
        for prop, val in decls.items():
            require(isinstance(prop,str) and isinstance(val,str), "CSS property/value")
            pseudo, separator, actual = prop.partition("/")
            require(not separator or pseudo in ("first-line","first-letter"), "CSS pseudo-element")
            actual = actual if separator else prop
            require(valid_declaration(actual,val)==val,"CSS value")
            if actual in ("position","top","left","z-index"):
                require(not separator, "positioned pseudo-element")
                positioned.add(name)
    images = book["images"]
    require(isinstance(images, list) and len(images) <= 10000, "images")
    cover = book["cover"]
    require(cover is None or (type(cover) is int and 1 <= cover <= len(images)), "cover")
    require(isinstance(book["chapters"], list) and 0 < len(book["chapters"]) <= 5000, "chapters")
    for chapter in book["chapters"]:
        shape(chapter, ("title","body","linear"), ("viewport","spread"))
        string(chapter["title"], 8192)
        require(type(chapter["linear"]) is bool and isinstance(chapter["body"],list), "chapter")
        if "viewport" in chapter:
            require(isinstance(chapter["viewport"],list) and len(chapter["viewport"]) == 2 and
                    all(type(x) is int and 1 <= x <= 10000 for x in chapter["viewport"]), "viewport")
        if "spread" in chapter:
            require(chapter["spread"] in ("page-spread-left","page-spread-right","rendition:page-spread-center"),"spread")
        for i,(node,depth,math) in enumerate(nodes(chapter["body"])):
            require(i < 500000 and depth <= 256, "tree limit")
            if isinstance(node, str):
                string(node, 10_000_000)
                continue
            shape(node, ("tag","attrs","children"))
            tag = node["tag"]
            math = math or tag == "math"
            require(tag in (MATH if math else HTML), "element")
            require(tag not in VOID or not node["children"], "void children")
            valid_attrs(tag, node["attrs"], math, styles, len(images), options)
            if node["attrs"].get("class") in positioned:
                require("viewport" in chapter and book["metadata"].get("rendition:layout")==["pre-paginated"],
                        "positioning outside fixed layout")
    for group in ("nav","pages","landmarks"):
        require(isinstance(book[group], list) and len(book[group]) <= 5000, "nav count")
        for entry in book[group]:
            shape(entry, ("label","href","depth"), ("type",) if group == "landmarks" else ())
            string(entry["label"],8192)
            require(re.fullmatch(TARGET,entry["href"]) and type(entry["depth"]) is int and 0 <= entry["depth"] <= 6, "nav target")
            require("type" not in entry or entry["type"] in SEMANTICS, "landmark type")
    return book
