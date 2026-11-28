"""Convert top-level EPUBs inside the dedicated guest with the locally built image."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from guest import CHUNK, DIGEST, MAX_BOOK, PROFILES, check_work_volume, cleanup, guest_offline, regular, run
from volumes import volume


def convert_one(image, profile):
    # Preserve the caller-owned output descriptor. All phase logs, including
    # subprocess output, go to stderr before any bytes are sent to the caller.
    with os.fdopen(os.dup(1), "wb") as outgoing:
        os.dup2(2, 1)
        if os.geteuid() or not image.startswith("sha256:") or not DIGEST.fullmatch(image[7:]):
            sys.exit("Expected the privileged guest worker and a pinned local image.")
        guest_offline()
        os.umask(0o077)
        scratch = Path(tempfile.mkdtemp(prefix="epubcdr-book-", dir="/run"))
        try:
            with volume(scratch / "work", "size=4g,mode=0700") as work, volume(scratch / "input", "size=512m,mode=0755") as source:
                check_work_volume(work)
                original = source / "input.epub"
                size = 0
                digest = hashlib.sha256()
                with original.open("xb") as f:
                    while data := sys.stdin.buffer.read(CHUNK):
                        size += len(data)
                        if size > MAX_BOOK:
                            sys.exit("This EPUB exceeds the 500 MB input limit.")
                        digest.update(data)
                        f.write(data)
                original.chmod(0o644)
                subprocess.run(["mount", "-o", "remount,ro,nodev,nosuid,noexec", source], check=True)
                try:
                    job = run(work, image, source, [profile])
                finally:
                    cleanup(work)
                row, = json.loads((job / "release/manifest.json").read_bytes())["results"]
                if row["status"] != "RELEASED":
                    sys.exit("This book was withheld (" + row["status"] + ").")
                identity = digest.hexdigest()
                if row["input_sha256"] != identity or row["profile"] != profile:
                    sys.exit("Publication identity mismatch.")
                observed = hashlib.sha256()
                with regular(job / "release" / profile / (identity[:16] + ".epub"), MAX_BOOK) as verified:
                    while data := verified.read(CHUNK):
                        observed.update(data)
                        outgoing.write(data)
                if observed.hexdigest() != row["output_sha256"]:
                    sys.exit("Publication digest mismatch.")
                # The caller verifies the exact bytes delivered through sudo before publishing.
                outgoing.write(observed.digest())
        finally:
            scratch.rmdir()


@contextmanager
def source_file(directory, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BOOK:
            raise ValueError("expected a regular EPUB of at most 500 MB")
        yield source


def check_delivery(staged):
    length = os.fstat(staged.fileno()).st_size - hashlib.sha256().digest_size
    if not 0 < length <= MAX_BOOK:
        raise ValueError("invalid publication length")
    staged.seek(0)
    observed = hashlib.sha256()
    remaining = length
    while remaining:
        data = staged.read(min(CHUNK, remaining))
        if not data:
            raise ValueError("truncated publication")
        observed.update(data)
        remaining -= len(data)
    if observed.digest() != staged.read():
        raise ValueError("delivered EPUB hash mismatch")
    staged.truncate(length)


def convert_folder(downloads, profile):
    if os.geteuid() == 0:
        sys.exit("Run this command as your normal guest user. It calls sudo for Docker and temporary mounts.")
    guest_offline()
    with os.scandir(downloads) as entries:
        names = sorted(e.name for e in entries if e.name.lower().endswith(".epub") and e.is_file(follow_symlinks=False))
    if not names:
        sys.exit("No loose .epub files in " + str(downloads))
    image = subprocess.check_output(["sudo", "docker", "--host", "unix:///var/run/docker.sock", "image", "inspect",
                                     "--format", "{{.Id}}", "epubcdr:omarchy"], text=True).strip()
    target = downloads / "Sanitized EPUBs"
    try:
        target.mkdir(mode=0o700)
    except FileExistsError:
        target = Path(tempfile.mkdtemp(prefix="Sanitized EPUBs ", dir=downloads))
    print("Saving verified books in", target, flush=True)
    command = ["sudo", "/usr/bin/python", "-I", str(Path(__file__).resolve()), "--one", image, "--profile", profile]
    folder = os.open(downloads, os.O_DIRECTORY | os.O_RDONLY)
    completed = 0
    try:
        for name in names:
            print("Converting", ascii(name), flush=True)
            try:
                with source_file(folder, name) as source, tempfile.NamedTemporaryFile(dir=target) as staged:
                    subprocess.run(command, stdin=source, stdout=staged, check=True)
                    check_delivery(staged)
                    os.fsync(staged.fileno())
                    os.link(staged.name, target / name)
                completed += 1
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                print("Withheld", ascii(name), f"({error.__class__.__name__})", file=sys.stderr)
    finally:
        os.close(folder)
    print(f"{completed} of {len(names)} EPUBs saved in {target}", flush=True)
    return completed == len(names)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", nargs="?", type=Path, default=Path.home() / "Downloads")
    p.add_argument("--profile", choices=PROFILES, default="device")
    p.add_argument("--one", metavar="IMAGE", help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.one:
        def interrupt(signum, frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, interrupt)
        convert_one(args.one, args.profile)
    else:
        try:
            sys.exit(0 if convert_folder(args.directory, args.profile) else 1)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            sys.exit(str(exc))
