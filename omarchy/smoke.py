"""Run one generated book through the installed supervisor, using temporary guest volumes."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

SUPERVISOR = Path("/usr/local/lib/epubcdr-vm/guest.py")
PROFILES = {"device", "web-strict", "kindle"}


def example(path):
    with ZipFile(path, "x") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", """<container version="1.0"
          xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
          <rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>
          </rootfiles></container>""")
        book.writestr("book.opf", """<package xmlns="http://www.idpf.org/2007/opf"
          version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
          <dc:identifier id="id">urn:example:omarchy</dc:identifier><dc:title>Example</dc:title>
          <dc:language>en</dc:language><meta property="dcterms:modified">2025-01-01T00:00:00Z</meta>
          </metadata><manifest><item id="n" href="nav.xhtml" media-type="application/xhtml+xml"
          properties="nav"/><item id="c" href="chapter.xhtml" media-type="application/xhtml+xml"/>
          </manifest><spine><itemref idref="c"/></spine></package>""")
        book.writestr("nav.xhtml", """<html xmlns="http://www.w3.org/1999/xhtml"
          xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body>
          <nav epub:type="toc"><ol><li><a href="chapter.xhtml">Chapter</a></li></ol></nav></body></html>""")
        book.writestr("chapter.xhtml", """<html xmlns="http://www.w3.org/1999/xhtml">
          <head><title>Chapter</title></head><body><h1>Chapter</h1>
          <p>A generated book for the offline guest verification.</p></body></html>""")
    path.chmod(0o644)


@contextmanager
def volume(path, options):
    path.mkdir(mode=0o700)
    try:
        subprocess.run(["mount", "-t", "tmpfs", "-o", "nodev,nosuid,noexec," + options, "tmpfs", path], check=True)
        try:
            yield path
        finally:
            subprocess.run(["umount", path], check=True)
    finally:
        path.rmdir()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    if os.geteuid() or not SUPERVISOR.is_file():
        sys.exit("Run as root inside the Omarchy guest after installing the supervisor.")
    os.umask(0o077)
    root = Path(tempfile.mkdtemp(prefix="epubcdr-smoke-", dir="/run"))
    try:
        with volume(root / "work", "size=1g,mode=0700") as work, volume(root / "input", "size=4m,mode=0755") as inbox:
            original = inbox / "example.epub"
            example(original)
            source = sha(original)
            subprocess.run(["mount", "-o", "remount,ro,nodev,nosuid,noexec", inbox], check=True)
            command = [sys.executable, "-I", str(SUPERVISOR)]
            try:
                subprocess.run([*command, "run", "--state", work, "--input", inbox], check=True)
            finally:
                subprocess.run([*command, "cleanup", "--state", work], check=True)
            manifest_path, = work.glob("*/release/manifest.json")
            manifest = json.loads(manifest_path.read_bytes())
            rows = manifest["results"]
            if (len(rows) != 3 or {r["profile"] for r in rows} != PROFILES
                    or any(r["input_sha256"] != source or r["status"] != "RELEASED" for r in rows)):
                sys.exit("The generated book did not reach RELEASED under every profile.")
            with volume(root / "export", "size=16m,mode=0700") as medium:
                subprocess.run([*command, "export", manifest["job"], "--state", work, "--output", medium], check=True)
                exported = medium / ("epubcdr-" + manifest["job"])
                if json.loads((exported / "manifest.json").read_bytes()) != manifest:
                    sys.exit("Export manifest mismatch.")
                for row in rows:
                    if sha(exported / row["profile"] / (source[:16] + ".epub")) != row["output_sha256"]:
                        sys.exit("Export hash mismatch.")
    finally:
        root.rmdir()
    print("PASS: 3 profiles released, 3 exported EPUBs rehashed.")


if __name__ == "__main__":
    main()
