"""Unicode filtering preserves body normalization and script-required joiners."""
import re
import json
from functools import lru_cache
from pathlib import Path
import unicodedata
import regex

SCRIPT = regex.compile(r"[\p{scx=Arabic}\p{scx=Devanagari}\p{scx=Bengali}\p{scx=Gurmukhi}\p{scx=Gujarati}\p{scx=Oriya}\p{scx=Tamil}\p{scx=Telugu}\p{scx=Kannada}\p{scx=Malayalam}\p{scx=Sinhala}\p{scx=Thai}\p{scx=Khmer}\p{scx=Myanmar}\p{Extended_Pictographic}]")
BASE = regex.compile(r"[\p{Emoji}\p{Unified_Ideograph}\p{sc=Han}]")
JOIN = "\u200b\u200c\u200d\u2060"
MARK = "\u200e\u200f\u061c"
START = {"\u202a":("span","ltr"), "\u202b":("span","rtl"), "\u202d":("bdo","ltr"), "\u202e":("bdo","rtl"),
         "\u2066":("bdi","ltr"), "\u2067":("bdi","rtl"), "\u2068":("bdi","auto")}
END = "\u202c\u2069"
FLAGS = re.compile("\U0001f3f4[\U000e0061-\U000e007a]{2,16}\U000e007f")
VS = re.compile("[\ufe00-\ufe0f\U000e0100-\U000e01ef]+")
LANG = re.compile(r"(?i)(?:[a-z]{2,8}(?:-[a-z0-9]{1,8})*|x(?:-[a-z0-9]{1,8})+)\Z")


def record(audit, code, n=1):
    if audit is not None:
        counts = audit.setdefault("counts", {})
        counts[code] = counts.get(code, 0) + n


def same_script_run(text,index):
    left,right=index-1,index+1
    while left>=0 and (unicodedata.category(text[left]).startswith("M") or 0x1f3fb<=ord(text[left])<=0x1f3ff):
        left-=1
    while right<len(text) and unicodedata.category(text[right]).startswith("M"):
        right+=1
    return left>=0 and right<len(text) and SCRIPT.fullmatch(text[left]) and SCRIPT.fullmatch(text[right])


def filter_text(text, audit=None, strict=False):
    out = []
    i = 0
    since_shy = 3
    while i < len(text):
        c = text[i]
        n = ord(c)
        if n == 0x1f3f4 and not strict and (flag := FLAGS.match(text,i)):
            out.append(flag[0])
            i = flag.end()
            continue
        if 0xe0000 <= n <= 0xe007f:
            record(audit, "ASCII_SMUGGLING")
        elif (vs := VS.match(text,i)):
            if not strict and len(vs[0]) == 1 and i and BASE.fullmatch(text[i-1]):
                out.append(c)
            else:
                record(audit,"INVISIBLE_REMOVED",len(vs[0]))
            i = vs.end()
            continue
        elif c in JOIN:
            if not strict and same_script_run(text,i):
                out.append(c)
            else:
                record(audit,"INVISIBLE_REMOVED")
        elif c in START or c in END or c in MARK and strict:
            record(audit,"BIDI_CONTROL_REMOVED")
        elif n < 32 and c not in "\t\n" or 127 <= n <= 159 or 0xfff9 <= n <= 0xfffb or 0xfdd0 <= n <= 0xfdef or n & 0xffff in (0xfffe,0xffff) or 0xd800 <= n <= 0xdfff:
            record(audit,"INVISIBLE_REMOVED")
        elif c == "\xad":
            if since_shy >= 2:
                out.append(c)
                since_shy = 0
            else:
                record(audit,"INVISIBLE_REMOVED")
        elif unicodedata.category(c) == "Co":
            out.append("\ufffd")
            record(audit,"SYMBOL_UNMAPPED")
        else:
            out.append(c)
            since_shy += 1
        i += 1
    return "".join(out)


def text_nodes(text, audit=None):
    if not text:
        return []
    if not any(c in text for c in (*START, *END)):
        return [s] if (s := filter_text(text,audit)) else []
    pending = []
    pairs = set()
    for i,c in enumerate(text):
        if c in START:
            pending.append((i, START[c][0] == "bdi"))
        elif c in END:
            if pending and pending[-1][1] == (c == "\u2069"):
                opening, _ = pending.pop()
                pairs.update((opening, i))
            else:
                pending.clear()
    root = []
    stack = [root]
    start = 0
    for i,c in enumerate(text):
        if c not in START and c not in END:
            continue
        if s := filter_text(text[start:i], audit):
            stack[-1].append(s)
        start = i + 1
        if i not in pairs:
            record(audit,"BIDI_CONTROL_REMOVED")
        elif c in START:
            if len(stack) >= 64:
                from .errors import Reject
                raise Reject("LIMIT_EXCEEDED")
            tag, direction = START[c]
            node = {"tag":tag, "attrs":{"dir":direction}, "children":[]}
            stack[-1].append(node)
            stack.append(node["children"])
        else:
            stack.pop()
    if s := filter_text(text[start:],audit):
        stack[-1].append(s)
    return root


def label(text, limit=512, audit=None, metadata=False):
    s = " ".join(filter_text(text or "",audit,strict=True).split())[:limit].rstrip()
    if metadata:
        new = s.translate(str.maketrans("<>`","＜＞｀"))
        if new != s or re.search(r"javascript:|\bon\w+\s*=|\{\{|\$\{",s,re.I):
            record(audit,"METADATA_SANITISED")
        s = new
    return s


def lang(value):
    return value if len(value) <= 63 and LANG.fullmatch(value) else ""

@lru_cache(maxsize=1)
def symbol_tables():
    return json.loads((Path(__file__).parent/"data"/"symbols.json").read_text())


@lru_cache(maxsize=1)
def confusables():
    return {int(k):v for k,v in json.loads((Path(__file__).parent/"data"/"confusables.json").read_text()).items()}


def report_strings(text):
    # Apply the UTS #39 skeleton transform to mixed Latin/Greek/Cyrillic
    # tokens. The original characters remain untouched.
    for token in regex.finditer(r"[\p{L}\p{M}]{2,128}",text):
        s=token[0]
        kinds=sum(bool(regex.search(fr"\p{{sc={k}}}",s)) for k in ("Latin","Greek","Cyrillic"))
        if kinds>1:
            skeleton=unicodedata.normalize("NFD",unicodedata.normalize("NFD",s).translate(confusables()))
            if skeleton!=s: yield "confusable",s,skeleton
    for m in re.finditer(r"(?i)\b(?:https?://|www\.)[^\s<>]{1,250}",text):
        yield "url",m[0],""
    for m in regex.finditer(r"[\p{Cf}\ufe00-\ufe0f\U000e0100-\U000e01ef]{4,}",text):
        yield "invisible",m[0],""
