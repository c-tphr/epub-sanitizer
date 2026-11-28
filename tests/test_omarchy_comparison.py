"""The reference check must observe both jobs' files and B decisions."""
import hashlib
import json
import shutil
import sqlite3

import pytest

from tools.verify_omarchy import PROFILES, verify


def test_two_jobs_and_reference_digest_are_independently_checked(tmp_path):
    books = [hashlib.sha256(str(n).encode()).hexdigest() for n in range(13)]
    data = b"verified sample"
    digest = hashlib.sha256(data).hexdigest()
    rows = [{"input_sha256": book, "output_sha256": digest, "profile": profile, "status": "RELEASED"}
            for profile in PROFILES for book in books]
    reference = {"books": 13, "build_sha256": "b" * 64, "results": rows}
    jobs = [tmp_path / ("1" * 32), tmp_path / ("2" * 32)]
    for job in jobs:
        release = job / "release"
        release.mkdir(parents=True)
        (job / "inventory.json").write_text(json.dumps([{"input_sha256": book} for book in books]))
        (release / "manifest.json").write_text(json.dumps({"job": job.name, "image": "sha256:" + "a" * 64,
                                                          "results": rows}))
        for profile in PROFILES:
            base = job / profile
            clean = base / "sanitized"
            for folder in (base / "handoff", clean, release / profile):
                folder.mkdir(parents=True)
            with sqlite3.connect(clean / "ledger.sqlite") as db:
                db.execute("CREATE TABLE ledger(record TEXT)")
                for row in (r for r in rows if r["profile"] == profile):
                    stem = row["input_sha256"][:16]
                    audit = {**row, "build_sha256": reference["build_sha256"], "runtime": "B",
                             "candidate_sha256": digest,
                             "gates": {**{f"G{i}": True for i in range(1, 10)}, "errors": 0, "fatal_errors": 0,
                                       "browser": {"engines": {"chromium": "c", "webkit": "w"},
                                                   "activity_engines": ["chromium", "webkit"], "requests": 0,
                                                   "book_scripts": 0, "document_loads": 4}}}
                    db.execute("INSERT INTO ledger VALUES (?)", (json.dumps(audit),))
                    (clean / (stem + ".json")).write_text(json.dumps(audit) + "\n")
                    for folder in (base / "handoff", clean, release / profile):
                        (folder / (stem + ".epub")).write_bytes(data)
    assert verify(reference, jobs)["reference_digests_matched"] == 78
    export = tmp_path / ("epubcdr-" + jobs[1].name)
    shutil.copytree(jobs[1] / "release", export)
    assert verify(reference, jobs, export)["exported_files_verified"] == 39
    extra = export / "kindle/extra.epub"
    extra.touch()
    with pytest.raises(ValueError, match="export file set"):
        verify(reference, jobs, export)
    extra.unlink()
    (export / "kindle" / (books[0][:16] + ".epub")).write_bytes(b"damaged")
    with pytest.raises(ValueError, match="exported file differs"):
        verify(reference, jobs, export)
    with pytest.raises(ValueError, match="different job IDs"):
        verify(reference, [jobs[0], jobs[0]])
    (jobs[1] / "release/device" / (books[0][:16] + ".epub")).write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs"):
        verify(reference, jobs)
