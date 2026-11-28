import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from omarchy import convert


class DownloadsTest(unittest.TestCase):
    def test_folder_preserves_names_and_withholds_incomplete_transfers(self):
        with tempfile.TemporaryDirectory() as temp:
            downloads = Path(temp)
            (downloads / "good [1].EPUB").write_bytes(b"original")
            (downloads / "failed.epub").write_bytes(b"fail")
            (downloads / "corrupt.epub").write_bytes(b"corrupt")
            (downloads / "link.epub").symlink_to(downloads / "good [1].EPUB")
            (downloads / "private.zip").write_bytes(b"unrelated")
            prior = downloads / "Sanitized EPUBs"
            prior.mkdir()
            (prior / "good [1].EPUB").write_bytes(b"previous run")
            seen = []

            def worker(command, *, stdin, stdout, check):
                self.assertTrue(check)
                self.assertNotIn(str(downloads), " ".join(command))
                seen.append(stdin.read())
                stdout.write(b"rebuilt")
                if seen[-1] == b"fail":
                    raise subprocess.CalledProcessError(1, command)
                digest = hashlib.sha256(b"rebuilt" if seen[-1] == b"original" else b"other").digest()
                stdout.write(digest)
                stdout.flush()

            with (patch.object(convert.os, "geteuid", return_value=1000),
                  patch.object(convert, "guest_offline"),
                  patch.object(convert.subprocess, "check_output", return_value="sha256:" + "0" * 64),
                  patch.object(convert.subprocess, "run", side_effect=worker)):
                self.assertFalse(convert.convert_folder(downloads, "device"))

            self.assertCountEqual(seen, [b"original", b"fail", b"corrupt"])
            output, = downloads.glob("Sanitized EPUBs *")
            self.assertEqual([p.name for p in output.iterdir()], ["good [1].EPUB"])
            self.assertEqual((output / "good [1].EPUB").read_bytes(), b"rebuilt")
            self.assertEqual((prior / "good [1].EPUB").read_bytes(), b"previous run")
            self.assertEqual((downloads / "good [1].EPUB").read_bytes(), b"original")
