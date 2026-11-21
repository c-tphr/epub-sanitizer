"""Subset only digest-pinned upstream fonts. Input font containers never enter here."""
import hashlib
import io
import json
import os
import unicodedata
from functools import lru_cache
from pathlib import Path

import regex
from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

from .errors import Reject
from .ir import nodes

DATA = Path(__file__).with_name("data")
SCRIPTS = tuple((s, regex.compile(fr"\p{{Script={s}}}")) for s in
                "Arabic Hebrew Devanagari Bengali Tamil Thai Khmer Kannada Malayalam Telugu Tibetan Georgian Armenian Gujarati Gurmukhi Sinhala Lao Myanmar Ethiopic".split())
CJK = regex.compile(r"[\p{sc=Han}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Hangul}\p{sc=Bopomofo}]")
WESTERN = regex.compile(r"[\p{sc=Latin}\p{sc=Greek}\p{sc=Cyrillic}]")
EMOJI = regex.compile(r"\p{Extended_Pictographic}")


def tool_dir():
    return Path(os.environ.get("EPUBCDR_TOOLS","/opt/epubcdr-tools"))


@lru_cache(maxsize=16)
def source(name):
    record = json.loads((DATA/"fonts.json").read_text())[name]
    data = (tool_dir()/"fonts"/name).read_bytes()
    if hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise Reject("GATE_FONT_PROVENANCE")
    return data


def families(cp, lang, mode, profile, generic):
    c = chr(cp)
    if CJK.fullmatch(c):
        region = "KR" if lang.startswith("ko") else "TC" if any(x in lang.lower() for x in ("hant","tw","hk")) else "SC" if lang.startswith("zh") else "JP"
        return [] if profile == "kindle" else [("NotoSans" if generic == "sans-serif" else "NotoSerif")+region+".ttf"]
    for script, pattern in SCRIPTS:
        if pattern.fullmatch(c):
            if script == "Arabic":
                return ["NotoNastaliqUrdu.ttf" if lang.startswith("ur") else "NotoNaskhArabic.ttf"]
            return ["NotoSerif"+script+".ttf"]
    if cp >= 0x2100 and unicodedata.category(c) in ("Sm","So"):
        return (["NotoEmoji.ttf"] if EMOJI.fullmatch(c) else [])+["NotoSansMath.ttf","NotoSansSymbols2.ttf","NotoSansSymbols.ttf","STIXTwoMath-Regular.ttf"]
    if mode == "all" and (WESTERN.fullmatch(c) or c.isprintable()):
        return [{"sans-serif":"NotoSans.ttf","monospace":"NotoSansMono.ttf"}.get(generic,"NotoSerif.ttf")]
    return []


@lru_cache(maxsize=40)
def coverage(name):
    with TTFont(io.BytesIO(source(name)),lazy=True) as f:
        return frozenset(f.getBestCmap())


@lru_cache(maxsize=64)
def subset_bytes(name,points,number):
    f = TTFont(io.BytesIO(source(name)),recalcTimestamp=False)
    opts = subset.Options()
    opts.hinting = False
    opts.layout_features = ["*"]
    opts.recalc_timestamp = False
    opts.name_IDs = [0,1,2,3,4,5,6,13,14]
    sub = subset.Subsetter(options=opts)
    sub.populate(unicodes=points)
    sub.subset(f)
    if "fvar" in f:
        f = instantiateVariableFont(f,{a.axisTag:a.defaultValue for a in f["fvar"].axes},inplace=True)
    family = "F"+str(number)
    for n in f["name"].names:
        if n.nameID in (1,3,4,6,16,17):
            n.string = family.encode(n.getEncoding())
    f["head"].created = f["head"].modified = 2082844800
    out = io.BytesIO()
    f.save(out)
    f.close()
    return out.getvalue()


def make_fonts(book, options):
    mode = options.get("embed_fonts","needed")
    if mode == "none":
        return [],"",[]
    # Select typefaces from the inherited language/family and MathML context.
    usage = {}
    for chapter in book["chapters"]:
        stack=[(node,book["language"],"serif",False) for node in reversed(chapter["body"])]
        while stack:
            node,language,generic,math = stack.pop()
            if isinstance(node,str):
                usage.setdefault((language,generic,math),set()).update(map(ord,node))
                continue
            attrs=node["attrs"]
            language=attrs.get("lang",language)
            generic=book["styles"].get(attrs.get("class"),{}).get("font-family",generic)
            math=math or node["tag"]=="math"
            stack.extend((c,language,generic,math) for c in reversed(node["children"]))
    sets,roles = {},{}
    for (language,generic,math),points in sorted(usage.items()):
        for cp in sorted(points):
            names=families(cp,language,mode,options["profile"],generic)
            if math: names=["STIXTwoMath-Regular.ttf","STIXTwoText.ttf",*names]
            for family in names:
                if cp in coverage(family):
                    sets.setdefault(family,set()).add(cp)
                    roles.setdefault(family,set()).add(generic)
                    break
    data,css,record = [],[],[]
    for i,(name,chars) in enumerate(sorted(sets.items()),1):
        result = subset_bytes(name,tuple(sorted(chars)),i)
        data.append(result)
        css.append(f"@font-face {{ font-family: F{i}; src: url(../f/f{i:02}.ttf); }}\n")
        record.append({"source":name,"families":sorted(roles[name]),"points":sorted(chars),"sha256":hashlib.sha256(result).hexdigest()})
    if data:
        css.append("body { font-family: "+", ".join("F"+str(i+1) for i in range(len(data)))+", serif; }\n")
    return data,"".join(css),record
