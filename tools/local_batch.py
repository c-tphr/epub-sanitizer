"""Emulate two Colab runtimes with separate offline Docker containers and scoped mounts."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zipfile

def stage_samples(archive, private):
    """Stage the operator-provided outer bundle. Inner EPUBs remain opaque."""
    private.mkdir(parents=True,exist_ok=True,mode=0o700)
    inventory=[]
    with zipfile.ZipFile(archive) as z:
        entries=z.infolist()
        if len(entries)>10000 or sum(i.file_size for i in entries)>2_000_000_000:
            raise ValueError("sample bundle too large")
        for info in entries:
            if info.is_dir() or not info.filename.lower().endswith(".epub"): continue
            if info.file_size>500_000_000: raise ValueError("sample too large")
            with z.open(info) as f:
                raw=f.read(500_000_001)
            if len(raw)!=info.file_size: raise ValueError("sample size mismatch")
            digest=hashlib.sha256(raw).hexdigest()
            (private/(digest+".quarantined")).write_bytes(raw)
            inventory.append({"input_sha256":digest,"untrusted_name":info.filename[:256]})
    return inventory

def command(image,phase,source,dest,profile,dev=None):
    dest.mkdir(parents=True,exist_ok=True,mode=0o700)
    args=["docker","run","--rm","--network=none","--read-only","--pids-limit=512","--shm-size=512m",
          "--cap-drop=ALL","--cap-add=SETUID","--cap-add=SETGID","--cap-add=CHOWN","--cap-add=DAC_OVERRIDE",
          "--cap-add=KILL","--security-opt=no-new-privileges","--tmpfs","/tmp:rw,nosuid,nodev,size=3g,mode=1777",
          "--mount",f"type=bind,src={source.resolve()},dst=/incoming,readonly",
          "--mount",f"type=bind,src={dest.resolve()},dst=/outgoing"]
    if dev:
        args.extend(["--mount",f"type=bind,src={dev.resolve()},dst=/opt/epubcdr/epubcdr,readonly"] )
    return [*args,image,"batch",phase,"/incoming","/outgoing","--profile",profile]

def main():
    p=argparse.ArgumentParser()
    p.add_argument("bundle",type=Path)
    p.add_argument("work",type=Path)
    p.add_argument("--image",default="epubcdr:local")
    p.add_argument("--profile",action="append",choices=("device","web-strict","kindle"))
    args=p.parse_args()
    work=args.work.resolve()
    work.mkdir(parents=True,exist_ok=True,mode=0o700)
    inventory=stage_samples(args.bundle,work/"inputs")
    if not inventory: raise ValueError("empty sample inventory")
    (work/"inventory.json").write_text(json.dumps(inventory,ensure_ascii=True,indent=2))
    ok=True
    for profile in args.profile or ["device","web-strict","kindle"]:
        candidate=work/profile/"candidates"
        released=work/profile/"sanitized"
        for phase,src,dst in (("A",work/"inputs",candidate),("B",candidate,released)):
            if subprocess.run(command(args.image,phase,src,dst,profile)).returncode: ok=False
        for entry in inventory:
            name=entry["input_sha256"][:16]
            report=released/(name+".json")
            if not report.exists(): ok=False;continue
            row=json.loads(report.read_text())
            path=released/(name+".epub")
            if not (row.get("status") in ("RELEASED","REVIEW") and path.is_file() and
                    hashlib.sha256(path.read_bytes()).hexdigest()==row.get("output_sha256")): ok=False
    raise SystemExit(0 if ok else 1)

if __name__=="__main__":
    main()
