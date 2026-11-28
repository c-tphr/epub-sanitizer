"""Reconcile two completed sample jobs against the private reference publication hashes."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from omarchy.guest import MAX_BOOK, PROFILES, regular, verify_gates


def index(rows):
    table = {}
    for row in rows:
        key = row["input_sha256"], row["profile"]
        if (key in table or not re.fullmatch("[0-9a-f]{64}", key[0]) or key[1] not in PROFILES
                or row["status"] != "RELEASED" or not re.fullmatch("[0-9a-f]{64}", row["output_sha256"])):
            raise ValueError("duplicate, unpublished or invalid result")
        table[key] = row["output_sha256"]
    return table


def verify(reference, jobs):
    expected = index(reference["results"])
    books = {book for book, profile in expected}
    if len(expected) != 39 or len(books) != 13 or reference["books"] != 13:
        raise ValueError("expected the 13-book, three-profile private reference")
    seen = set()
    images = set()
    for job in jobs:
        job = job.resolve(strict=True)
        manifest = json.loads((job / "release/manifest.json").read_text())
        if manifest["job"] != job.name or job.name in seen:
            raise ValueError("expected different job IDs")
        seen.add(job.name)
        images.add(manifest["image"])
        if index(manifest["results"]) != expected:
            raise ValueError("guest manifest differs from reference")
        original_rows = json.loads((job / "inventory.json").read_text())
        if len(original_rows) != len(books) or {r["input_sha256"] for r in original_rows} != books:
            raise ValueError("inventory differs from reference")
        for profile in PROFILES:
            base = job / profile
            b = base / "sanitized"
            # The dirty runtime's SQLite and JSON files are never parsed by this utility.
            with sqlite3.connect((b / "ledger.sqlite").as_uri() + "?mode=ro&immutable=1", uri=True) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                ledger = {r[0].encode() for r in db.execute("SELECT record FROM ledger")}
            if len(ledger) != len(books):
                raise ValueError("incomplete B ledger")
            for book in books:
                digest = expected[book, profile]
                name = book[:16]
                with regular(b / (name + ".json"), 16_000_000) as f:
                    raw = f.read().removesuffix(b"\n")
                if raw not in ledger:
                    raise ValueError("B audit missing from ledger")
                row = json.loads(raw)
                if (row["build_sha256"] != reference["build_sha256"] or row["runtime"] != "B" or
                        row["status"] != "RELEASED" or row["profile"] != profile or row["input_sha256"] != book or
                        row["candidate_sha256"] != digest or row["output_sha256"] != digest):
                    raise ValueError("B provenance differs from reference")
                verify_gates(row["gates"])
                for directory in (base / "handoff", b, job / "release" / profile):
                    with regular(directory / (name + ".epub"), MAX_BOOK) as f:
                        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                            raise ValueError("publication differs from reference")
    if len(seen) != 2 or len(images) != 1:
        raise ValueError("two jobs must use the same image")
    return {"independent_jobs": 2, "books": 13, "released_per_job": 39, "reference_digests_matched": 78,
            "image": images.pop()}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("reference", type=Path)
    p.add_argument("jobs", type=Path, nargs=2)
    args = p.parse_args()
    print(json.dumps(verify(json.loads(args.reference.read_text()), args.jobs)))
