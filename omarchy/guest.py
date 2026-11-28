"""Supervisor for a dedicated, offline Omarchy guest. Standard library only."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import uuid

CODE = Path(__file__).resolve().parent
sys.path.insert(0, str(CODE))
from intake import CHUNK, MAGIC, MAX_BOOK, MAX_FILES, MAX_TOTAL

PROFILES = ("device", "web-strict", "kindle")
DIGEST = re.compile(r"[a-f0-9]{64}")
JOB = re.compile(r"[a-f0-9]{32}")
PHASE_TIMEOUT = 6 * 3600
MAX_AUDIT = 16_000_000
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, value):
    with path.open("x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=True, allow_nan=False, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def regular(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit,
                "unexpected file type, link count or length")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def copy_stream(source, dest, size):
    digest = hashlib.sha256()
    with dest.open("xb") as out:
        while size:
            data = source.read(min(size, CHUNK))
            require(data, "truncated stream")
            out.write(data)
            digest.update(data)
            size -= len(data)
        out.flush()
        os.fsync(out.fileno())
    return digest.hexdigest()


def copy_regular(src, dst, limit):
    with regular(src, limit) as f:
        digest = copy_stream(f, dst, os.fstat(f.fileno()).st_size)
        require(not f.read(1), "file changed during copy")
        return digest


def read_exact(f, n):
    data = f.read(n)
    require(len(data) == n, "truncated intake protocol")
    return data


def receive(stream, dst):
    require(read_exact(stream, len(MAGIC)) == MAGIC, "invalid intake protocol")
    rows = {}
    count = total = 0
    while True:
        length, size = struct.unpack(">HQ", read_exact(stream, 10))
        if length == size == 0:
            break
        count += 1
        total += size
        require(0 < length <= 1024 and 0 < size <= MAX_BOOK and count <= MAX_FILES and total <= MAX_TOTAL,
                "intake exceeds bounds")
        label = read_exact(stream, length).decode("utf-8", "replace")
        scratch = dst / ".receiving"
        digest = copy_stream(stream, scratch, size)
        previous = rows.get(digest[:16])
        if previous:
            require(previous["input_sha256"] == digest, "input filename prefix collision")
            previous["untrusted_names"].append(label)
            scratch.unlink()
        else:
            scratch.rename(dst / (digest + ".quarantined"))
            rows[digest[:16]] = {"input_sha256": digest, "untrusted_names": [label]}
    require(count and not stream.read(1), "empty or trailing intake stream")
    return [rows[key] for key in sorted(rows)]


def mountpoint(path, readonly):
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_dir() and path.is_mount(),
            "a dedicated mounted filesystem is required: " + str(path))
    require(bool(os.statvfs(path).f_flag & os.ST_RDONLY) == readonly, "wrong mount access: " + str(path))


def room(path):
    require(shutil.disk_usage(path).free >= 512 * 1024**2, "less than 512 MiB of work space remains")


def check_work_volume(state):
    mountpoint(state, False)
    require(state.stat().st_mode & 0o077 == 0 and state.stat().st_uid == os.geteuid(),
            "work volume must be privately owned by the supervisor")
    # Linux can identify a Btrfs subvolume as a mount point even when it shares
    # the OS volume's unbounded pool. Compare the backing filesystem identities.
    def source(path):
        value = subprocess.check_output(["findmnt", "-n", "-o", "SOURCE", "-T", str(path)], text=True).strip()
        return os.path.realpath(value.split("[", 1)[0])
    work = source(state)
    for reserved in (Path("/"), Path("/var/lib/docker"), Path("/var/lib/containerd")):
        if reserved.exists():
            require(work != source(reserved), "the work volume shares operating-system or runtime storage")


def guest_offline(net=Path("/sys/class/net")):
    for interface in net.iterdir():
        if interface.name == "lo" or not int((interface / "flags").read_text(), 16) & 1:
            continue
        require((interface / "carrier").read_text().strip() == "0",
                "disconnect the guest network adapter and stop unrelated networked containers")


def bind(source, target, readonly=True):
    # Docker's --mount CSV syntax is unsuitable for arbitrary user filenames.
    value = str(source.resolve(strict=True))
    require(not any(c in value for c in ',\"\r\n'), "unsupported mount path")
    return ["--mount", f"type=bind,src={value},dst={target}" + (",readonly" if readonly else "")]


def docker_args(image, name, phase, incoming, outgoing=None, profile=None):
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "image must be pinned by local image ID")
    cpus = min(2, len(os.sched_getaffinity(0)))
    args = [*DOCKER, "run", "--rm", "--pull=never", "--name", name, "--network=none",
            "--read-only", "--log-driver=none", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--memory=6g", "--memory-swap=6g", f"--cpus={cpus}", "--pids-limit=512", "--ulimit=core=0:0", "--shm-size=512m",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=3g,mode=1777",
            *bind(CODE, "/opt/guest"), *bind(incoming, "/incoming")]
    if phase == "intake":
        args += ["--user=65534:65534"]
    else:
        for cap in ("SETUID", "SETGID", "CHOWN", "DAC_OVERRIDE", "KILL"):
            args.append("--cap-add=" + cap)
        if outgoing is not None:
            args += bind(outgoing, "/outgoing", False)
        if phase in ("qualify", "probe"):
            args += ["-e", "EPUBCDR_TEST_CONTAINMENT=1", "-e", "HYPOTHESIS_STORAGE_DIRECTORY=/tmp/hypothesis"]
        if phase == "qualify":
            args += ["--tmpfs", "/qa-small:rw,nosuid,nodev,size=128k,mode=0700"]
    return args + ["--entrypoint", "python", image, "-I", "/opt/guest/container_phase.py", phase] + (
        [profile] if profile else [])


def cleanup(state):
    marker = state / "active-container"
    if marker.exists():
        name = marker.read_text().strip()
        require(re.fullmatch(r"epubcdr-[0-9a-f]{32}", name), "invalid container marker")
        # Wait for the daemon to confirm that no process can still change the handoff.
        result = subprocess.run([*DOCKER, "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                timeout=60)
        if result.returncode and b"No such container" not in result.stderr:
            raise RuntimeError("could not confirm container removal")
        marker.unlink()


@contextmanager
def deadline(seconds):
    def expired(signum, frame):
        raise TimeoutError("phase timed out")
    old = signal.signal(signal.SIGALRM, expired)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def execute(state, image, phase, incoming, outgoing=None, profile=None, into=None):
    name = "epubcdr-" + uuid.uuid4().hex
    marker = state / "active-container"
    with marker.open("x") as f:
        f.write(name)
    args = docker_args(image, name, phase, incoming, outgoing, profile)
    records = None
    try:
        synthetic = phase in ("probe", "qualify")
        output = subprocess.PIPE if phase == "intake" else (None if synthetic else subprocess.DEVNULL)
        # Only qualification with synthetic data writes diagnostics to the console.
        with subprocess.Popen(args, stdout=output, stderr=None if synthetic else subprocess.DEVNULL) as proc:
            try:
                with deadline(600 if phase == "intake" else PHASE_TIMEOUT):
                    if into is not None:
                        records = receive(proc.stdout, into)
                    code = proc.wait()
            finally:
                if proc.poll() is None:
                    proc.kill()
        require(code == 0 or (phase in ("A", "B") and code == 3), f"{phase} failed (exit {code})")
    finally:
        cleanup(state)
    return records, code


def handoff(inventory, dirty, clean, code):
    clean.mkdir(mode=0o700)
    candidates = {}
    for row in inventory:
        digest = row["input_sha256"]
        stem = digest[:16]
        audit = stem + ".json"
        # A's audit stays opaque to the guest supervisor.
        copy_regular(dirty / audit, clean / audit, MAX_AUDIT)
        filename = stem + ".epub"
        try:
            candidates[digest] = copy_regular(dirty / filename, clean / filename, MAX_BOOK)
        except FileNotFoundError:
            require(code == 3, "successful A omitted a candidate")
            (clean / audit).unlink()
    return candidates


def verify_gates(gates):
    require(all(gates.get(f"G{i}") is True for i in range(1, 10)), "missing release gate")
    browser = gates["browser"]
    require(set(browser["activity_engines"]) == {"chromium", "webkit"}
            and set(browser["engines"]) == {"chromium", "webkit"}
            and browser["document_loads"] >= 4 and browser["requests"] == browser["book_scripts"] == 0
            and gates["errors"] == gates["fatal_errors"] == 0, "release evidence disagrees")


def ledger_records(verified, expected):
    # B has stopped. Pin the regular file before opening SQLite and bound the result by the handoff.
    volume = os.statvfs(verified)
    with regular(verified / "ledger.sqlite", volume.f_blocks * volume.f_frsize) as source:
        uri = f"file:/proc/self/fd/{source.fileno()}?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_AUDIT + 1024)
            db.execute("PRAGMA trusted_schema=OFF")
            records = Counter(hashlib.sha256(record.encode()).digest() for record, in
                              db.execute("SELECT record FROM ledger LIMIT ?", (expected + 1,)))
    require(len(records) == expected and all(n == 1 for n in records.values()),
            "incomplete, duplicate or unexpected B ledger")
    return records


def publish_profile(inventory, candidates, verified, target, profile):
    target.mkdir(mode=0o700)
    ledger = ledger_records(verified, len(candidates))
    rows = []
    for item in inventory:
        source = item["input_sha256"]
        row = {"input_sha256": source, "profile": profile}
        rows.append(row)
        if source not in candidates:
            row["status"] = "NO_CANDIDATE"
            continue
        stem = source[:16]
        with regular(verified / (stem + ".json"), MAX_AUDIT) as f:
            raw = f.read().removesuffix(b"\n")
        require(ledger.pop(hashlib.sha256(raw).digest(), 0) == 1, "release audit differs from ledger")
        audit = json.loads(raw)
        status = audit["status"]
        require(audit["runtime"] == "B" and audit["profile"] == profile and
                status in ("RELEASED", "REVIEW", "DEGRADED", "REFUSED"), "invalid B decision")
        row["status"] = status
        if status == "REFUSED":
            require(audit["input_sha256"] == candidates[source], "refused candidate digest mismatch")
            continue
        # B may route an unusable A sidecar to REVIEW using the candidate digest.
        identities = {source, candidates[source]} if status == "REVIEW" else {source}
        require(audit["input_sha256"] in identities and
                audit["candidate_sha256"] == audit["output_sha256"] == candidates[source], "B identity mismatch")
        verify_gates(audit["gates"])
        if status in ("RELEASED", "REVIEW"):
            filename = stem + ".epub"
            digest = copy_regular(verified / filename, target / filename, MAX_BOOK)
            require(digest == candidates[source], "release bytes differ")
            row["output_sha256"] = digest
    sync_directory(target)
    return rows


def run(state, image, inbox, profiles):
    guest_offline()
    mountpoint(inbox, True)
    require(inbox.stat().st_dev != state.stat().st_dev, "input and work disks must be separate")
    job = state / uuid.uuid4().hex
    job.mkdir(mode=0o700)
    print("Job", job.name, flush=True)
    inputs = job / "inputs"
    inputs.mkdir(mode=0o700)
    execute(state, image, "probe", inputs)
    guest_offline()
    inventory, _ = execute(state, image, "intake", inbox, into=inputs)
    save(job / "inventory.json", inventory)
    release = job / ".pending"
    release.mkdir(mode=0o700)
    rows = []
    for profile in profiles:
        guest_offline()
        room(state)
        base = job / profile
        base.mkdir(mode=0o700)
        dirty, clean, verified = (base / n for n in ("candidates", "handoff", "sanitized"))
        dirty.mkdir(mode=0o700)
        verified.mkdir(mode=0o700)
        print(profile, "A", flush=True)
        _, code = execute(state, image, "A", inputs, dirty, profile)
        candidates = handoff(inventory, dirty, clean, code)
        room(state)
        guest_offline()
        print(profile, "B", flush=True)
        execute(state, image, "B", clean, verified, profile)
        rows.extend(publish_profile(inventory, candidates, verified, release / profile, profile))
    manifest = {"job": job.name, "image": image, "guest_kernel": platform.release(), "results": rows}
    guest_offline()
    save(release / "manifest.json", manifest)
    sync_directory(release)
    release.rename(job / "release")
    sync_directory(job)
    print("Completed", job.name, dict(Counter(r["status"] for r in rows)), flush=True)
    return job


def export(state, job_id, medium):
    require(JOB.fullmatch(job_id), "invalid job identifier")
    mountpoint(medium, False)
    require(state.stat().st_dev != medium.stat().st_dev, "export requires a separate volume")
    src = state / job_id / "release"
    with regular(src / "manifest.json", 24_000_000) as f:
        manifest = json.load(f)
    require(manifest["job"] == job_id, "job mismatch")
    final = medium / ("epubcdr-" + job_id)
    require(not os.path.lexists(final), "export already exists")
    pending = Path(tempfile.mkdtemp(dir=medium, prefix=".epubcdr-pending-"))
    try:
        for r in manifest["results"]:
            if r["status"] not in ("RELEASED", "REVIEW"):
                continue
            require(r["profile"] in PROFILES and DIGEST.fullmatch(r["input_sha256"]), "bad release filename")
            directory = pending / r["profile"]
            directory.mkdir(exist_ok=True, mode=0o700)
            name = r["input_sha256"][:16] + ".epub"
            digest = copy_regular(src / r["profile"] / name, directory / name, MAX_BOOK)
            require(digest == r["output_sha256"], "export digest differs")
        for directory in pending.iterdir():
            sync_directory(directory)
        save(pending / "manifest.json", manifest)
        sync_directory(pending)
        pending.rename(final)
        sync_directory(medium)
    finally:
        if pending.exists():
            shutil.rmtree(pending)
    print("Exported", job_id)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("run", "export", "qualify", "cleanup"))
    p.add_argument("job", nargs="?")
    p.add_argument("--state", type=Path, default=Path("/var/lib/epubcdr-vm"))
    p.add_argument("--image-file", type=Path, default=Path("/etc/epubcdr-vm/image-id"))
    p.add_argument("--input", type=Path, default=Path("/mnt/epubcdr-input"))
    p.add_argument("--output", type=Path, default=Path("/mnt/epubcdr-export"))
    p.add_argument("--profile", action="append", choices=PROFILES)
    args = p.parse_args()
    os.umask(0o077)
    check_work_volume(args.state)
    with (args.state / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cleanup(args.state)
        if args.action == "cleanup":
            return
        if args.action == "export":
            return export(args.state, args.job or "", args.output)
        room(args.state)
        image = args.image_file.read_text().strip()
        if args.action == "qualify":
            guest_offline()
            with tempfile.TemporaryDirectory(dir=args.state) as tmp:
                execute(args.state, image, "qualify", Path(tmp))
        else:
            run(args.state, image, args.input, list(dict.fromkeys(args.profile or PROFILES)))


if __name__ == "__main__":
    main()
