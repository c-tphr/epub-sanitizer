"""Prepare pinned benign publications outside Git for local release tests."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request
from epubcdr.package import archive, MIME

ROOT=Path(__file__).resolve().parents[1]

def prepare(row,raw):
    if hashlib.sha256(raw).hexdigest()!=row["sha256"]:
        raise ValueError("upstream bytes differ from the pinned corpus")
    if row["format"]=="epub":
        return raw
    files={"mimetype":MIME}
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:gz") as t:
        for member in t:
            if "/src/" not in member.name or not member.isfile(): continue
            name=member.name.split("/src/",1)[1]
            if name.startswith("/") or ".." in name.split("/") or member.size>10_000_000:
                raise ValueError("unexpected source publication member")
            files[name]=t.extractfile(member).read()
    return archive(files)

def main(dest):
    dest.mkdir(mode=0o700,parents=True,exist_ok=True)
    for row in json.loads((ROOT/"tests/corpus/public.json").read_text()):
        with urllib.request.urlopen(row["url"],timeout=60) as resp:
            data=prepare(row,resp.read(16_000_001))
        digest=hashlib.sha256(data).hexdigest()
        (dest/(digest+".quarantined")).write_bytes(data)
        print(digest)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("directory",type=Path)
    main(p.parse_args().directory)
