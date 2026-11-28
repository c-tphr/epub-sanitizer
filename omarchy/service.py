"""Dispatch only fixed operations from the systemd instance string."""
import os
import re
import sys
from pathlib import Path

action, = sys.argv[1:]
if action in ("run", "qualify"):
    args = [action]
elif re.fullmatch(r"export-[a-f0-9]{32}", action):
    args = ["export", action[7:]]
else:
    sys.exit("expected run, qualify or export-<job-id>")
os.execv(sys.executable, [sys.executable, "-I", str(Path(__file__).with_name("guest.py")), *args])
