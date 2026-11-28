"""Reconcile two completed sample jobs against the private reference publication hashes."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from omarchy.guest import MAX_AUDIT, MAX_BOOK, PROFILES, ledger_records, regular, verify_gates


def index(rows):
    table = {}
    for row in rows:
        key = row["input_sha256"], row["profile"]
        if (key in table or not re.fullmatch("[0-9a-f]{64}", key[0]) or key[1] not in PROFILES
                or row["status"] != "RELEASED" or not re.fullmatch("[0-9a-f]{64}", row["output_sha256"])):
            raise ValueError("duplicate, unpublished or invalid result")
        table[key] = row["output_sha256"]
    return table


def verify_export(directory, manifest):
    expected = index(manifest["results"])
    if directory.is_symlink() or directory.name != "epubcdr-" + manifest["job"]:
        raise ValueError("export directory differs from the selected job")
    with regular(directory / "manifest.json", 24_000_000) as exported:
        if json.load(exported) != manifest:
            raise ValueError("export manifest differs from the selected job")
    if {p.name for p in directory.iterdir()} != {"manifest.json", *PROFILES}:
        raise ValueError("unexpected export contents")
    for profile in PROFILES:
        folder = directory / profile
        files = {book[:16] + ".epub": digest for (book, p), digest in expected.items() if p == profile}
        if folder.is_symlink() or {p.name for p in folder.iterdir()} != set(files):
            raise ValueError("export file set differs from the selected job")
        for name, digest in files.items():
            with regular(folder / name, MAX_BOOK) as epub:
                if hashlib.file_digest(epub, "sha256").hexdigest() != digest:
                    raise ValueError("exported file differs from reference")
    return len(expected)


def verify(reference, jobs, export=None):
    expected = index(reference["results"])
    books = {book for book, profile in expected}
    if len(expected) != 39 or len(books) != 13 or reference["books"] != 13:
        raise ValueError("expected the 13-book, three-profile private reference")
    manifests = {}
    images = set()
    for job in jobs:
        job = job.resolve(strict=True)
        manifest = json.loads((job / "release/manifest.json").read_text())
        if manifest["job"] != job.name or not re.fullmatch("[0-9a-f]{32}", job.name) or job.name in manifests:
            raise ValueError("expected different job IDs")
        if not re.fullmatch("sha256:[0-9a-f]{64}", manifest["image"]):
            raise ValueError("expected a pinned image ID")
        manifests[job.name] = manifest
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
            ledger = ledger_records(b, len(books))
            for book in books:
                digest = expected[book, profile]
                name = book[:16]
                with regular(b / (name + ".json"), MAX_AUDIT) as f:
                    raw = f.read().removesuffix(b"\n")
                if not ledger.pop(hashlib.sha256(raw).digest(), 0):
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
    if len(manifests) != 2 or len(images) != 1:
        raise ValueError("two jobs must use the same image")
    result = {"independent_jobs": 2, "books": 13, "released_per_job": 39, "reference_digests_matched": 78,
              "image": images.pop()}
    if export is not None:
        job_id = export.name.removeprefix("epubcdr-")
        if job_id not in manifests:
            raise ValueError("export does not belong to either verified job")
        result["exported_files_verified"] = verify_export(export, manifests[job_id])
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("reference", type=Path)
    p.add_argument("jobs", type=Path, nargs=2)
    p.add_argument("--export", type=Path, help="also rehash a completed export from either job")
    args = p.parse_args()
    print(json.dumps(verify(json.loads(args.reference.read_text()), args.jobs, args.export)))
