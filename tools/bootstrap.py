"""Fetch pinned public dependencies into an operator-selected tool directory."""
import argparse
import concurrent.futures
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EPUBCHECK = ("https://github.com/w3c/epubcheck/releases/download/v5.3.0/epubcheck-5.3.0.zip",
             "6c07e68584b2e2ce2f89fe06e1246dfead3eb36b46b340e7d93524f29dcff6c5")


def fetch(url, digest):
    with urllib.request.urlopen(url,timeout=120) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("upstream digest mismatch for "+url)
    return data


def main(dest):
    dest.mkdir(parents=True,exist_ok=True)
    (dest/"fonts").mkdir(exist_ok=True)
    def font(row):
        name,entry = row
        target = dest/"fonts"/name
        if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest()!=entry["sha256"]:
            target.write_bytes(fetch(entry["url"],entry["sha256"]))
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(font,json.loads((ROOT/"epubcdr/data/fonts.json").read_text()).items()))
    with zipfile.ZipFile(io.BytesIO(fetch(*EPUBCHECK))) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            target = (dest/info.filename).resolve()
            if not target.is_relative_to(dest.resolve()):
                raise ValueError("invalid dependency path")
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(z.read(info))
    for row in json.loads((ROOT/"locks/tools.json").read_text()):
        with tarfile.open(fileobj=io.BytesIO(fetch(row["url"],row["sha256"]))) as t:
            target = dest/row["target"]
            target.write_bytes(t.extractfile(row["member"]).read())
            target.chmod(0o755 if row["target"]=="resvg" else 0o644)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("dest",type=Path)
    main(p.parse_args().dest)
