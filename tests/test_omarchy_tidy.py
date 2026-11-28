import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from epubcdr import ingest, package
from omarchy import library_metadata as metadata, tidy
from tests.test_output import OPTIONS, fixture


def library_fixture():
    book = fixture()
    author = {"kind": "creator", "value": "Alex Green", "refinements": [{"property": "role", "value": "aut"}]}
    book.update(title="Night Studies", credits=[
        {"kind": "title", "value": "Night Studies", "refinements": []}, author, author.copy(),
        {"kind": "contributor", "value": "Alex Green", "refinements": [{"property": "role", "value": "edt"}]}],
        metadata={"publisher": ["North Press"], "identifier": ["urn:isbn:9780306406157"], "belongs-to-collection": ["Field Notes"],
                  "collection-type": ["series"], "group-position": ["2"], "rights": ["Copyright retained"]})
    return package.package(book, OPTIONS)[0]


class LibraryTest(unittest.TestCase):
    def test_metadata_rebuild_preserves_content_and_bibliographic_graph(self):
        before = library_fixture()
        initial = metadata.describe(before)
        self.assertEqual(initial["changes"], {"duplicate creator": 1})
        self.assertEqual(initial["authors"], ["Alex Green"])
        self.assertEqual(initial["examples"], [["duplicate creator", "Alex Green", None]])
        interim = metadata.describe(before, prepare=True)
        book, _ = ingest.ingest(interim, OPTIONS)
        rebuilt, _ = package.package(book, OPTIONS)
        after = metadata.describe(rebuilt)
        self.assertEqual(after["changes"], {})
        self.assertEqual((initial["metadata"], initial["content"]), (after["metadata"], after["content"]))
        self.assertNotEqual(initial["input"], after["input"])
        self.assertEqual(metadata.describe(rebuilt, prepare=True), rebuilt)
        self.assertEqual(book["metadata"]["publisher"], ["North Press"])
        self.assertEqual(book["metadata"]["group-position"], ["2"])
        self.assertEqual(book["metadata"]["identifier"], ["urn:isbn:9780306406157"])
        self.assertEqual(book["metadata"]["belongs-to-collection"], ["Field Notes"])
        self.assertEqual(sum(c["kind"] == "creator" for c in book["credits"]), 1)
        self.assertEqual(book["credits"][-1]["refinements"][0]["value"], "edt")

    def test_names_and_collision_stability(self):
        row = {"title": "The Book", "authors": ["A. Smith", "B. Jones"]}
        first, second = tidy.filename(row), tidy.filename(row, 2)
        infos = {"download.epub": row, "other.EPUB": row}
        destinations = tidy.pick_names(infos, {*infos, first.upper()})
        self.assertEqual(set(destinations.values()), {second, tidy.filename(row, 3)})
        settled = {n: row for n in destinations.values()}
        self.assertEqual(tidy.pick_names(settled, {*settled, first.upper()}), {n: n for n in settled})
        self.assertEqual(tidy.filename({"title": "CON", "authors": []}), "_CON.epub")
        self.assertEqual(tidy.filename({"title": "A/B: C", "authors": []}), "A - B - C.epub")
        self.assertLessEqual(len(tidy.filename({"title": "山" * 450, "authors": ["雲" * 400]}, 15).encode()), 245)

    def test_failed_verification_preserves_both_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "old.epub"
            original.write_bytes(library_fixture())
            backup = root / "backup"
            backup.mkdir()
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            def prepare(image, operation, source, destination):
                source.seek(0)
                destination.write(metadata.describe(source.read(), prepare=True))
            def different_book(command, *, stdin, stdout, check):
                data, _ = package.package(fixture(), OPTIONS)
                stdout.write(data + hashlib.sha256(data).digest())
                stdout.flush()
            def inspect(image, source):
                source.seek(0)
                return metadata.describe(source.read())
            try:
                with (patch.object(tidy, "metadata_task", side_effect=prepare),
                      patch.object(tidy, "inspect", side_effect=inspect),
                      patch.object(tidy.subprocess, "run", side_effect=different_book)):
                    with self.assertRaisesRegex(ValueError, "planned metadata"):
                        tidy.apply_book(root, fd, original.name, "clean.epub", metadata.describe(original.read_bytes()),
                                        "image", "device", backup)
                self.assertEqual(original.read_bytes(), library_fixture())
                self.assertFalse((root / "clean.epub").exists())
                self.assertFalse(list(backup.iterdir()))
            finally:
                os.close(fd)
