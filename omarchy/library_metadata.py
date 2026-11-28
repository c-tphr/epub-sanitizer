"""Process one canonical CDR package inside an unprivileged offline container."""
from collections import Counter, defaultdict
import hashlib
import json
import re
import sys
import unicodedata

from lxml import etree
from epubcdr import credits
from epubcdr.package import CONTAINER, DC, NCX, OPF, archive
from epubcdr.xmlsafe import parse
from epubcdr.zipgate import read_zip

PACKAGE = "OEBPS/package.opf"
TOC = "OEBPS/toc.ncx"
LIBRARY = {"title", "creator", "contributor", "publisher", "subject", "description", "rights"}
REFINED_TEXT = {"belongs-to-collection", "file-as", "alternate-script"}
INVISIBLE = str.maketrans("", "", "\u00ad\u200b\ufeff\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def tidy(value):
    return " ".join(unicodedata.normalize("NFC", value.translate(INVISIBLE)).split())


def element_key(el):
    return (el.tag, sorted((k, v) for k, v in el.attrib.items() if k not in ("id", "refines")), el.text or "")


def references(md):
    refs = defaultdict(list)
    for el in md:
        if el.get("refines"):
            refs[el.get("refines")].append(el)
    return refs


def record(el, refs):
    return [element_key(el), [element_key(r) for r in refs.get("#" + el.get("id", ""), [])]]


def tidy_metadata(md):
    changes = Counter()
    examples = []

    def note(field, before, after):
        changes[field] += 1
        if len(examples) < 12:
            def excerpt(value):
                return value[:157] + "…" if len(value) > 160 else value
            examples.append([field, excerpt(before), None if after is None else excerpt(after)])

    for el in md:
        key = etree.QName(el).localname
        field = el.get("property") if el.tag == f"{{{OPF}}}meta" else key
        if ((el.tag == f"{{{DC}}}{key}" and key in LIBRARY)
                or (el.tag == f"{{{OPF}}}meta" and field in REFINED_TEXT)):
            original = el.text or ""
            cleaned = tidy(original)
            if cleaned != original:
                if not cleaned:
                    raise ValueError("library field would become empty")
                el.text = cleaned
                note(field, original, cleaned)
    refs = references(md)
    seen = set()
    library_tags = {f"{{{DC}}}{key}" for key in LIBRARY}
    for el in list(md):
        if el.get("refines") or el.tag not in library_tags:
            continue
        # Distinct roles, languages, alternate scripts and sort names remain separate credits.
        key = json.dumps(record(el, refs), sort_keys=True)
        if key in seen:
            for ref in refs.get("#" + el.get("id", ""), []):
                md.remove(ref)
            md.remove(el)
            note("duplicate " + etree.QName(el).localname, el.text or "", None)
        seen.add(key)
    return dict(changes), examples


def framed_hash(items):
    digest = hashlib.sha256()
    for name, value in items:
        digest.update(name.encode() + b"\0" + len(value).to_bytes(8, "big"))
        digest.update(value)
    return digest.hexdigest()


def describe(raw, prepare=False):
    entries, _ = read_zip(raw)
    if entries.get("META-INF/container.xml") != CONTAINER:
        raise ValueError("expected an EPUB from the sanitizer")
    opf, _ = parse(entries[PACKAGE])
    md = opf.find(f"{{{OPF}}}metadata")
    if md is None or opf.get("unique-identifier") != "uid" or len(md) > 10000:
        raise ValueError("unexpected package metadata")
    uid = md.find(f"{{{DC}}}identifier[@id='uid']")
    if uid is None or not re.fullmatch(r"urn:uuid:[a-f0-9-]{36}", uid.text or ""):
        raise ValueError("missing generated publication identifier")
    changes, examples = tidy_metadata(md)
    if prepare:
        if not changes:
            return raw
        entries[PACKAGE] = etree.tostring(opf, encoding="UTF-8", xml_declaration=True)
        return archive(entries)  # Private input to A. Its content-derived UUID will be regenerated.
    bibliographic = credits.read(md, {"counts": {}})
    titles = [c for c in bibliographic if c["kind"] == "title"]
    if not titles:
        raise ValueError("missing book title")

    def values(credit, prop):
        return [r["value"] for r in credit["refinements"] if r["property"] == prop]

    title = next((c["value"] for c in titles if "main" in values(c, "title-type")), titles[0]["value"])
    people = [c for c in bibliographic if c["kind"] in ("creator", "contributor")]
    authors = [c["value"] for c in people if "aut" in values(c, "role")
               or (c["kind"] == "creator" and not values(c, "role"))]
    # Compare the complete planned metadata graph, including ISBNs, rights, series and refinements.
    # Only the generated UUID is allowed to depend on the changed metadata.
    uid.text = ""
    refs = references(md)
    records = [record(el, refs) for el in md if not el.get("refines")]
    metadata_hash = hashlib.sha256(json.dumps(records, ensure_ascii=True).encode()).hexdigest()
    opf.remove(md)
    ncx, _ = parse(entries[TOC])
    ncx_uid = ncx.find(f"{{{NCX}}}head/{{{NCX}}}meta[@name='dtb:uid']")
    ncx_title = ncx.find(f"{{{NCX}}}docTitle/{{{NCX}}}text")
    if ncx_uid is None or ncx_title is None:
        raise ValueError("unexpected generated navigation")
    ncx_uid.set("content", "")
    ncx_title.text = ""
    entries[PACKAGE] = etree.tostring(opf, method="c14n")
    entries[TOC] = etree.tostring(ncx, method="c14n")
    return {"title": title, "authors": list(dict.fromkeys(authors))[:32], "changes": changes, "examples": examples,
            "input": hashlib.sha256(raw).hexdigest(), "metadata": metadata_hash,
            "content": framed_hash(sorted(entries.items()))}


if __name__ == "__main__":
    operation, = sys.argv[1:]
    if operation not in ("inspect", "prepare"):
        sys.exit(2)
    data = sys.stdin.buffer.read(500_000_001)
    if len(data) > 500_000_000:
        sys.exit("EPUB exceeds the size limit")
    result = describe(data, operation == "prepare")
    if operation == "prepare":
        sys.stdout.buffer.write(result)
    else:
        print(json.dumps(result, ensure_ascii=True))
