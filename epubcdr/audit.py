"""Bound and validate the worker's advisory data before persisting it or displaying status."""
import re
from .errors import Reject
from .ingest import audit_string

CODE=re.compile(r"[A-Z][A-Z0-9_]{0,63}")
HASH=re.compile("[a-f0-9]{64}")
METRICS={"headings","images","tables","internal_links","navigation_entries","note_references","footnotes","characters"}

def check(ok):
    if not ok: raise Reject("IR_INVALID","invalid worker audit")

def count(i):
    return type(i) is int and 0<=i<=1_000_000_000

def bounded_string(s):
    check(isinstance(s,str))
    return audit_string(s)

def audit_record(value):
    check(isinstance(value,dict))
    result={}
    for field in ("container_anomalies","reason_codes"):
        items=value[field]
        check(isinstance(items,list) and len(items)<=512 and all(isinstance(v,str) and CODE.fullmatch(v) for v in items))
        result[field]=items
    counts=value["counts"]
    check(isinstance(counts,dict) and len(counts)<=512 and all(CODE.fullmatch(k) and count(v) for k,v in counts.items()))
    result["counts"]=counts
    check(type(value["recovered"]) is bool)
    result.update(recovered=value["recovered"],css_media_profile="screen 600x800 color")
    for field in ("fidelity_source","fidelity_output"):
        items=value[field]
        check(isinstance(items,dict) and set(items)==METRICS|{"normalized_sha256"} and
              all(count(items[k]) for k in METRICS) and isinstance(items["normalized_sha256"],str) and HASH.fullmatch(items["normalized_sha256"]))
        result[field]=items
    fidelity=value["fidelity"]
    check(isinstance(fidelity,dict))
    result["fidelity"]={"method":"ordered_nonoverlapping_character_matches"}
    for key in ("character_retention","character_multiset_retention"):
        pct=fidelity[key]
        check(type(pct) in (int,float) and 0<=pct<=100)
        result["fidelity"][key]=pct
    result["resource_dispositions"]=[]
    for row in value["resource_dispositions"]:
        check(isinstance(row,dict) and count(row["resource"]) and row["disposition"] in
              ("kept","regenerated","rasterised","dropped") and CODE.fullmatch(row["reason"]))
        result["resource_dispositions"].append({k:row[k] for k in ("resource","disposition","reason")})
    check(len(result["resource_dispositions"])<=10000)
    for field in ("dropped_elements","dropped_attributes","dropped_css"):
        result[field]=[]
        for row in value.get(field,[]):
            check(isinstance(row,dict) and count(row["count"]))
            result[field].append({"count":row["count"],"untrusted_name":bounded_string(row["untrusted_name"])})
    result["untrusted_hidden_text"]=[bounded_string(v) for v in value.get("untrusted_hidden_text",[])[:64]]
    result["text_review"]={}
    for kind in ("confusable","url","invisible"):
        rows=value.get("text_review",{}).get(kind,[])
        check(isinstance(rows,list) and len(rows)<=64)
        result["text_review"][kind]=[{k:bounded_string(row[k]) for k in ("untrusted_text","untrusted_skeleton") if k in row} for row in rows]
    return result
