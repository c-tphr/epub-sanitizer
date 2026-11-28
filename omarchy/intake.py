"""Read a scoped, read-only transfer medium. Emit bounded records on stdout."""
import os
from pathlib import Path
import stat
import struct
import sys
import zipfile

MAGIC = b"EPUB-CDR-INTAKE/1\n"
MAX_FILES = 10_000
MAX_BOOK = 500_000_000
MAX_TOTAL = 2_000_000_000
CHUNK = 1024 * 1024


def emit(source, size, name, output):
    label = name.encode("utf-8", "replace")[:1024]
    if not 0 < size <= MAX_BOOK or not label:
        raise ValueError("bad book size or missing label")
    output.write(struct.pack(">HQ", len(label), size) + label)
    remaining = size
    while remaining:
        part = source.read(min(remaining, CHUNK))
        if not part:
            raise ValueError("short input")
        output.write(part)
        remaining -= len(part)
    if source.read(1):
        raise ValueError("input grew")


def send(directory, output):
    count = total = 0

    def book(source, size, name):
        nonlocal count, total
        count += 1
        total += size
        if count > MAX_FILES or total > MAX_TOTAL:
            raise ValueError("batch too large")
        emit(source, size, name, output)

    output.write(MAGIC)
    with os.scandir(directory) as files:
        for index, entry in enumerate(files):
            if index >= MAX_FILES:
                raise ValueError("too many input entries")
            suffix = Path(entry.name).suffix.lower()
            if suffix not in (".zip", ".epub", ".quarantined"):
                continue
            fd = os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_TOTAL:
                    raise ValueError("unsupported input file")
                if suffix != ".zip":
                    book(stream, info.st_size, entry.name)
                    continue
                with zipfile.ZipFile(stream) as archive:
                    if len(archive.infolist()) > MAX_FILES:
                        raise ValueError("too many bundle members")
                    for member in archive.infolist():
                        if not member.is_dir() and member.filename.lower().endswith(".epub"):
                            with archive.open(member) as source:
                                book(source, member.file_size, member.filename)
    if not count:
        raise ValueError("no EPUB inputs")
    output.write(struct.pack(">HQ", 0, 0))


if __name__ == "__main__":
    try:
        send("/incoming", sys.stdout.buffer)
    except Exception:
        sys.exit("intake failed")
