"""Inert policy specimens. All source and output bytes stay in memory."""
import io
import zipfile
from xml.etree import ElementTree

import pytest

from epubcdr import document, ingest, package, zipgate
from epubcdr.errors import Reject
from epubcdr.gates import inspect_candidate
from tests.test_ingestion import OPTIONS, book


@pytest.mark.parametrize("name", [b"/root.txt", b"C:/root.txt", b"a/../b", b"./a", b"a//b", b"a\x00b"])
def test_reject_noncanonical_member_name(name):
    with pytest.raises(Reject, match="ZIP_NAME_INVALID"):
        zipgate.name_for(name, 0)


def test_reject_case_collision():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("Chapter.txt", "one")
        archive.writestr("chapter.txt", "two")
    with pytest.raises(Reject, match="ZIP_NAME_COLLISION"):
        zipgate.read_zip(data.getvalue())


@pytest.mark.parametrize("prefix,suffix,reason", [
    (b"extra", b"", "ZIP_NOT_TILED"),
    (b"", b"extra", "ZIP_NOT_TILED"),
    (b"", zipfile.stringEndArchive, "ZIP_MULTIPLE_EOCD"),
])
def test_reject_extra_archive_bytes(prefix, suffix, reason):
    data = package.archive({"mimetype": package.MIME})
    with pytest.raises(Reject, match=reason):
        zipgate.read_zip(prefix + data + suffix)


@pytest.mark.parametrize("style", [
    "display:none", "visibility:hidden", "font-size:0", "color:rgb(0 0 0 / 0)",
    "color:#11223300", "color:white;background-color:white", "text-indent:-2000px",
])
def test_concealed_text_has_an_explicit_disposition(style):
    source = book('<p>Visible.</p><p class="concealed">Printer instruction.</p>', ".concealed{" + style + "}")
    rebuilt, audit = ingest.ingest(source, OPTIONS)
    text = document.text_of(rebuilt["chapters"][0]["body"])
    assert "Visible." in text and "Printer instruction." not in text
    assert "HIDDEN_TEXT_REMOVED" in audit["reason_codes"]
    inspect_candidate(package.package(rebuilt, OPTIONS)[0], OPTIONS)


@pytest.mark.parametrize("element", [
    '<script type="application/json">{}</script>', '<iframe/>',
    '<form><input type="text"/></form>', '<object/>', '<template/>',
])
def test_reconstructed_markup_has_no_active_element(element):
    source = book("<p>Introduction.</p>" + element + "<p>Afterword.</p>")
    rebuilt, _ = ingest.ingest(source, OPTIONS)
    text = document.text_of(rebuilt["chapters"][0]["body"])
    assert "Introduction." in text and "Afterword." in text
    data, _ = package.package(rebuilt, OPTIONS)
    inspect_candidate(data, OPTIONS)
    chapter = zipgate.read_zip(data)[0]["OEBPS/t/c0001.xhtml"]
    tags = {node.tag.rsplit("}", 1)[-1] for node in ElementTree.fromstring(chapter).iter()}
    assert tags.isdisjoint({"script", "iframe", "form", "input", "object", "template"})
