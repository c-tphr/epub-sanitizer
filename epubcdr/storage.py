"""Operator-provided, per-object HTTPS capabilities for separate Colab runtimes."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.request
from urllib.parse import urlsplit

from .batch import atomic,run_batch,read_file

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        raise ValueError("a scoped object URL redirected")

def transfer(url, data=None):
    parsed=urlsplit(url)
    if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.fragment:
        raise ValueError("invalid scoped HTTPS URL")
    # No cookies, account credentials, or environment proxy authentication.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    req=urllib.request.Request(url,data=data,method="GET" if data is None else "PUT")
    try:
        with opener.open(req,timeout=180) as f:
            result=f.read(500_000_001 if data is None else 1024)
            if len(result)>500_000_000: raise ValueError("storage object exceeds size limit")
            return result
    except OSError:
        # A presigned query string is a credential. Never include it in a traceback.
        raise RuntimeError("scoped object transfer failed") from None

def run_scoped(phase,manifest_path,options,work):
    os.umask(0o077)
    if phase not in ("A","B"): raise ValueError("runtime must be A or B")
    path=Path(manifest_path)
    if path.stat().st_mode & 0o077: raise ValueError("capability manifest must have mode 0600")
    rows=json.loads(read_file(path,4_000_000))
    work=Path(work)
    work.mkdir(parents=True,exist_ok=True,mode=0o700)
    for row in rows:
        digest=row["input_sha256"]
        if not re.fullmatch("[0-9a-f]{64}",digest): raise ValueError("invalid original digest")
        name=digest[:16]
        dest=work/"outgoing"
        with tempfile.TemporaryDirectory(dir=work) as t:
            incoming=Path(t)
            raw=transfer(row["get"])
            if phase=="A" and hashlib.sha256(raw).hexdigest()!=digest:
                raise ValueError("input digest mismatch")
            atomic(incoming/(name+".epub"),raw)
            if phase=="B": atomic(incoming/(name+".json"),transfer(row["get_audit"]))
            run_batch(phase,incoming,dest,options)
        report=read_file(dest/(name+".json"),16_000_000)
        status=json.loads(report)["status"]
        if status in ("CANDIDATE","RELEASED","REVIEW"):
            transfer(row["put_book"],read_file(dest/(name+".epub")))
        elif status=="DEGRADED":
            transfer(row["put_held"],read_file(dest/"held"/(name+".epub")))
        transfer(row["put_audit"],report)
        transfer(row["put_ledger"],read_file(dest/"ledger.sqlite"))
