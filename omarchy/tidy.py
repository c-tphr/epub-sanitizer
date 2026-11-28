"""Preview or apply library metadata and filename cleanup to sanitized EPUBs."""
import argparse
from collections import Counter
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from convert import check_delivery, source_file
from guest import CHUNK, DIGEST, MAX_BOOK, PROFILES, deadline, guest_offline, sync_directory

DOCKER = ["sudo", "docker", "--host", "unix:///var/run/docker.sock"]
WORKER = HERE / "library_metadata.py"


def safe_text(value):
    value = unicodedata.normalize("NFC", value)
    value = "".join(" " if c.isspace() else "" if unicodedata.category(c).startswith("C") else c for c in value)
    return " ".join(re.sub(r'[<>:"/\\|?*]+', " - ", value).split()).strip(" .-")


def clip(text, count):
    return text.encode("utf-8")[:count].decode("utf-8", "ignore").rstrip(" .-")


def filename(info, number=1):
    title = safe_text(info["title"]) or "Untitled"
    author = ", ".join(filter(None, (safe_text(a) for a in info["authors"])))
    suffix = (f" ({number})" if number > 1 else "") + ".epub"
    room = 240 - len(suffix)
    if author:
        title = clip(title, min(room - 5, max(room * 2 // 3, room - 3 - len(author.encode()))))
        stem = title + " - " + clip(author, room - len(title.encode()) - 3)
    else:
        stem = clip(title, room)
    if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", stem, re.I):
        stem = "_" + stem
    return stem + suffix


def pick_names(infos, entries):
    def key(name):
        return unicodedata.normalize("NFC", name).casefold()
    occupied = Counter(key(name) for name in entries)
    result = {}
    for name, info in sorted(infos.items()):
        numbered = re.search(r" \(([1-9][0-9]{0,6})\)\.epub$", name)
        if name == filename(info) or (numbered and name == filename(info, int(numbered[1]))):
            result[name] = name
            continue
        index = 1
        while occupied[key(next_name := filename(info, index))] > int(key(next_name) == key(name)):
            index += 1
        occupied[key(next_name)] += 1
        result[name] = next_name
    return result


def metadata_task(image, operation, source, destination):
    name = "epubcdr-library-" + uuid.uuid4().hex
    command = [*DOCKER, "run", "--rm", "-i", "--pull=never", "--name", name, "--network=none",
               "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--log-driver=none",
               "--user=65534:65534", "--memory=2g", "--memory-swap=2g", "--cpus=1", "--pids-limit=64",
               "--ulimit=core=0:0", "--entrypoint", "python", image, "-I", "-B", "-c", WORKER.read_text(), operation]
    source.seek(0)
    limit = 256_000 if operation == "inspect" else MAX_BOOK
    with subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE) as proc:
        try:
            with deadline(240):
                total = 0
                while data := proc.stdout.read(CHUNK):
                    total += len(data)
                    if total > limit:
                        raise ValueError("metadata worker reply exceeds limit")
                    destination.write(data)
                if proc.wait():
                    raise ValueError("metadata worker could not process this EPUB")
        finally:
            if proc.poll() is None:
                proc.kill()
                subprocess.run([*DOCKER, "rm", "-f", name], stdout=subprocess.DEVNULL, timeout=60)


def inspect(image, source):
    response = io.BytesIO()
    metadata_task(image, "inspect", source, response)
    row = json.loads(response.getvalue())
    if (not isinstance(row["title"], str) or not isinstance(row["authors"], list) or
            any(not isinstance(a, str) for a in row["authors"]) or not isinstance(row["changes"], dict)
            or not all(DIGEST.fullmatch(row[k]) for k in ("input", "metadata", "content"))):
        raise ValueError("invalid metadata worker response")
    return row


def identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def apply_book(folder, directory, name, new_name, original, image, profile, backup):
    with source_file(directory, name) as source, tempfile.TemporaryFile() as candidate:
        initial = os.fstat(source.fileno())
        if hashlib.file_digest(source, "sha256").hexdigest() != original["input"]:
            raise ValueError("file changed after preview")
        if original["changes"]:
            metadata_task(image, "prepare", source, candidate)
            candidate.seek(0)
            incoming = candidate
        else:
            source.seek(0)
            incoming = source
        with tempfile.NamedTemporaryFile(dir=folder) as output:
            subprocess.run(["sudo", "/usr/bin/python", "-I", str(HERE / "convert.py"), "--one", image,
                            "--profile", profile], stdin=incoming, stdout=output, check=True)
            check_delivery(output)
            output.flush()
            actual = inspect(image, output)
            if (actual["changes"] or actual["metadata"] != original["metadata"] or actual["content"] != original["content"]
                    or (not original["changes"] and actual["input"] != original["input"])):
                raise ValueError("verified result differs beyond the planned metadata; check the source profile")
            os.fsync(output.fileno())
            if identity(os.stat(name, dir_fd=directory, follow_symlinks=False)) != identity(initial):
                raise ValueError("source changed during verification")
            if new_name != name and os.path.lexists(folder / new_name):
                raise FileExistsError("destination already exists")
            source.seek(0)
            with (backup / name).open("xb") as saved:
                shutil.copyfileobj(source, saved, CHUNK)
                saved.flush()
                os.fsync(saved.fileno())
            sync_directory(backup)
            if identity(os.stat(name, dir_fd=directory, follow_symlinks=False)) != identity(initial):
                raise ValueError("source changed during backup")
            if new_name == name:
                # Keep the temporary file descriptor valid through atomic replacement.
                with tempfile.TemporaryDirectory(dir=folder) as tmp:
                    link = Path(tmp) / "replacement"
                    os.link(output.name, link)
                    os.replace(link, folder / name)
            else:
                os.link(output.name, folder / new_name)
                sync_directory(folder)
                os.unlink(name, dir_fd=directory)
            sync_directory(folder)


def process(folder, apply, profile):
    if os.geteuid() == 0:
        sys.exit("Use your normal guest account.")
    guest_offline()
    directory = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with os.scandir(directory) as scan:
            entries = {e.name: e.is_file(follow_symlinks=False) for e in scan}
        books = sorted(n for n in entries if entries[n] and n.lower().endswith(".epub"))
        if not books:
            print("No top-level EPUBs in", folder)
            return True
        image = subprocess.check_output([*DOCKER, "image", "inspect", "--format", "{{.Id}}", "epubcdr:omarchy"], text=True).strip()
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
            raise ValueError("invalid local image ID")
        infos = {}
        failed = 0
        for name in books:
            try:
                with source_file(directory, name) as source:
                    infos[name] = inspect(image, source)
            except (OSError, ValueError, TimeoutError, subprocess.SubprocessError) as exc:
                print(f"Skipped {name!r}: {exc}", file=sys.stderr)
                failed += 1
        names = pick_names(infos, entries)
        pending = []
        for name, new_name in names.items():
            changes = infos[name]["changes"]
            note = ", ".join(f"{k} ({v})" for k, v in sorted(changes.items()))
            print(f"{name!r} → {new_name!r}  [{note or 'metadata already tidy'}]", flush=True)
            for field, before, after in infos[name]["examples"]:
                if after is None:
                    print(f"  Remove {field} {before!r}")
                else:
                    print(f"  {field} {before!r} → {after!r}")
            if changes or new_name != name:
                pending.append(name)
        if apply and pending:
            backup = Path(tempfile.mkdtemp(dir=folder, prefix=".epubcdr-backup-"))
            print("Backup directory:", backup, flush=True)
            for name in pending:
                try:
                    apply_book(folder, directory, name, names[name], infos[name], image, profile, backup)
                    print("Saved", repr(names[name]), flush=True)
                except (OSError, ValueError, TimeoutError, subprocess.SubprocessError) as exc:
                    print(f"Withheld {name!r}: {exc}", file=sys.stderr)
                    failed += 1
            if not any(backup.iterdir()):
                backup.rmdir()
        elif not apply:
            print(f"Preview: {len(pending)} of {len(books)} files would change.")
        return failed == 0
    finally:
        os.close(directory)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", nargs="?", type=Path, default=Path.home() / "Downloads" / "Sanitized EPUBs")
    p.add_argument("--apply", action="store_true", help="apply verified changes and back up affected originals")
    p.add_argument("--profile", choices=PROFILES, default="device", help="profile used to create these EPUBs")
    args = p.parse_args()
    try:
        sys.exit(0 if process(args.directory, args.apply, args.profile) else 1)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
