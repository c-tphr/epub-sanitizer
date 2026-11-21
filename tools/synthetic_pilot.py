"""Create benign inputs for end-to-end verification and containment tests."""
from pathlib import Path
from epubcdr.package import package
from tests.test_output import fixture,element,OPTIONS
import sys

dest=Path(sys.argv[1])
dest.mkdir(parents=True,exist_ok=True)
for i,children in enumerate([
    [element("h1","Chapter"),element("p","Text & punctuation. ",element("em","Details."))],
    [element("p","Persian فارسی and Devanagari नमस्ते."),element("blockquote",element("p","The end."))],
    [element("table",element("tbody",element("tr",element("th","Year"),element("td","2026"))))],
]):
    book=fixture(children)
    data,_=package(book,OPTIONS)
    (dest/f"generated-{i}.epub").write_bytes(data)
