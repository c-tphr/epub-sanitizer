"""Temporary bounded Linux filesystems for interactive guest commands."""
from contextlib import contextmanager
import subprocess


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
