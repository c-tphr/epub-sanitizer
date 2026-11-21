"""Independently reconcile every supplied input with its A and B outputs and ledger."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sqlite3


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def collect(inventory,root):
    rows=[]
    builds=set()
    for item in inventory:
        original=item["input_sha256"]
        if not re.fullmatch("[0-9a-f]{64}",original):
            raise ValueError("invalid inventory digest")
        name=original[:16]
        for profile in ("device","web-strict","kindle"):
            # Accept either the simple command's layout or grouped scoped runtime mounts.
            a=root/"candidates"/profile if (root/"candidates").is_dir() else root/profile/"candidates"
            b=root/"sanitized"/profile if (root/"sanitized").is_dir() else root/profile/"sanitized"
            processing=json.loads((a/(name+".json")).read_text())
            release=json.loads((b/(name+".json")).read_text())
            for rec,runtime in ((processing,"A"),(release,"B")):
                if rec["runtime"]!=runtime or rec["profile"]!=profile or rec['input_sha256']!=original:
                    raise ValueError("audit identity disagrees with inventory")
                if not all(rec["gates"].get(f"G{i}") is True for i in range(1,10)):
                    raise ValueError("missing verification gate")
                browser = rec["gates"]["browser"]
                if set(browser.get("activity_engines", ())) != {"chromium", "webkit"}:
                    raise ValueError("epub.js activity was not checked in both engines")
                if set(browser["engines"]) != {"chromium", "webkit"} or browser["document_loads"] < 4:
                    raise ValueError("missing browser document loads")
            if release["status"] not in ("REVIEW","RELEASED") or processing["status"]!="CANDIDATE":
                raise ValueError("input did not reach publication")
            digest=sha(b/(name+".epub"))
            if not digest==sha(a/(name+".epub"))==release["candidate_sha256"]==release["output_sha256"]==processing["output_sha256"]:
                raise ValueError("output checksum mismatch")
            for d,rec in ((a,processing),(b,release)):
                with sqlite3.connect(f"file:{d/'ledger.sqlite'}?mode=ro",uri=True) as db:
                    if not any(json.loads(r[0])==rec for r in db.execute("SELECT record FROM ledger")):
                        raise ValueError("audit missing from durable ledger")
                builds.add(rec["build_sha256"])
            gates=release["gates"]
            if gates["browser"]["book_scripts"] or gates["browser"]["requests"] or gates["errors"] or gates["fatal_errors"]:
                raise ValueError("gate counters disagree with release")
            rows.append({"input_sha256":original,"profile":profile,"status":release["status"],
                         "output_sha256":digest,"bytes":(b/(name+".epub")).stat().st_size,
                         "text_retention_percent":processing["fidelity"]["character_retention"],
                         "G1_G9":"pass","browser_document_loads":gates["browser"]["document_loads"],
                         "activity_engines":gates["browser"]["activity_engines"],
                         "browser_versions":gates["browser"]["engines"],"epubcheck":gates["epubcheck"],
                         "font_files":gates["font_files"]})
    if len(builds)!=1 or len({(x['profile'],x['input_sha256']) for x in rows})!=len(rows):
        raise ValueError("verification must use one build and unique book/profile pairs")
    return {
        "build_sha256": builds.pop(),
        "books": len(inventory),
        "runs": len(rows),
        "status_counts": dict(Counter(row["status"] for row in rows)),
        "minimum_text_retention_percent": min(row["text_retention_percent"] for row in rows),
        "runtime_B_browser_document_loads": sum(row["browser_document_loads"] for row in rows),
        "results": rows,
    }


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("inventory",type=Path)
    ap.add_argument("root",type=Path)
    ap.add_argument("output",type=Path)
    args=ap.parse_args()
    report=collect(json.loads(args.inventory.read_text()),args.root)
    args.output.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
