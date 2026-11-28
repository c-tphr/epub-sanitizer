"""Trusted image entry point for the two offline guest phases and qualification."""
import argparse
from pathlib import Path
import os
import sys

MEMORY = 6 << 30
PIDS = 512
CPUS = 2


def preflight():
    root = Path("/sys/fs/cgroup")
    try:
        memory = int((root / "memory.max").read_text())
        swap = int((root / "memory.swap.max").read_text())
        quota, period = map(int, (root / "cpu.max").read_text().split())
        pids = int((root / "pids.max").read_text())
    except (OSError, ValueError) as exc:
        raise RuntimeError("finite cgroup v2 memory, CPU and PID limits are required") from exc
    if not (0 < memory <= MEMORY and swap == 0 and 0 < quota <= CPUS * period and 0 < pids <= PIDS):
        raise RuntimeError("required cgroup limits are not enforced")
    if set(os.listdir("/sys/class/net")) != {"lo"}:
        raise RuntimeError("container has a non-loopback interface")
    if not os.statvfs("/").f_flag & os.ST_RDONLY:
        raise RuntimeError("container root is writable")
    if not os.statvfs("/incoming").f_flag & os.ST_RDONLY:
        raise RuntimeError("incoming mount is writable")
    if Path("/var/run/docker.sock").exists() or os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"):
        raise RuntimeError("unexpected guest integration")


def main():
    preflight()
    phase = sys.argv[1]
    if phase == "intake":
        sys.path.insert(0, "/opt/guest")
        from intake import send
        send("/incoming", sys.stdout.buffer)
        return
    if phase in ("probe", "qualify"):
        import subprocess
        tests = ["tests/test_asset_isolation.py", "-k", "sandbox or math_chromium or page_chromium"] if phase == "probe" else []
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests], check=True)
        if phase == "qualify":
            subprocess.run([sys.executable, "-I", "-m", "unittest", "discover", "-s", "/opt/guest",
                            "-p", "test_guest.py"], check=True)
            subprocess.run([sys.executable, "-m", "tools.output_campaign", "--trees", "100000"], check=True)
        return
    from epubcdr.batch import run_batch
    from epubcdr.cli import arguments, options
    parser = argparse.ArgumentParser()
    arguments(parser)
    settings = options(parser.parse_args(["--profile", sys.argv[2]]))
    if phase not in ("A", "B"):
        raise ValueError("unknown phase")
    if not run_batch(phase, Path("/incoming"), Path("/outgoing"), settings):
        sys.exit(3)  # Batch completed with one or more policy dispositions.


if __name__ == "__main__":
    main()
