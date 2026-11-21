"""Restartable batch ledger with atomic output publication after verification."""
import errno
import fcntl
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
from pathlib import Path

from .errors import Reject
from .pipeline import Runtime, record, sha

def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(data); f.flush(); os.fsync(f.fileno())
            if os.geteuid() == 0:
                owner = path.parent.stat()
                os.fchown(f.fileno(),owner.st_uid,owner.st_gid)
            os.replace(tmp,path)
        finally: tmp.unlink(missing_ok=True)


def read_file(path,limit=500_000_000):
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except OSError as exc:
        if exc.errno in (errno.ELOOP,errno.ENOENT,errno.ENXIO,errno.EACCES):
            raise Reject("SOURCE_UNREADABLE") from None
        raise
    st=os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_size>limit:
        os.close(fd)
        raise Reject("OVERSIZE" if stat.S_ISREG(st.st_mode) else "SOURCE_UNREADABLE")
    with os.fdopen(fd,"rb") as f:
        data=f.read(limit+1)
        if len(data)>limit: raise Reject("OVERSIZE")
        return data


def clean_advisory(value):
    # The dirty runtime is untrusted. Preserve only bounded numeric metrics,
    # known machine fields and explicitly marked escaped text for human review.
    if not isinstance(value,dict): return {}
    r={}
    metrics=value.get("fidelity",{})
    if isinstance(metrics,dict) and type(metrics.get("character_retention")) in (float,int):
        pct=metrics["character_retention"]
        if 0<=pct<=100:r["fidelity"]={"character_retention":pct}
    flags=value.get("reason_codes",[])
    if isinstance(flags,list):
        r["reason_codes"]=[s for s in flags[:512] if isinstance(s,str) and re.fullmatch("[A-Z_]{1,64}",s)]
    for side in ("fidelity_source","fidelity_output"):
        side_data=value.get(side,{})
        if isinstance(side_data,dict):
            r[side]={k:v for k,v in side_data.items() if k in ("headings","images","tables","internal_links","navigation_entries","note_references","footnotes","characters") and type(v) is int and 0<=v<=1_000_000_000}
    return r


def withdraw(dst,name):
    published=dst/(name+".epub")
    if published.is_file():
        retired=dst/"superseded"
        retired.mkdir(mode=0o700,exist_ok=True)
        os.replace(published,retired/(name+"-"+sha(read_file(published))+".previous"))

def run_batch(phase,src,dst,options):
    if src.resolve()==dst.resolve() or src.resolve() in dst.resolve().parents:
        raise ValueError("input and output directories must be separate")
    dst.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (dst/".batch.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _run_locked(phase,src,dst,options)

def _run_locked(phase,src,dst,options):
    meta=record(options)
    db=sqlite3.connect(dst/"ledger.sqlite",timeout=60)
    db.execute("CREATE TABLE IF NOT EXISTS ledger (key TEXT PRIMARY KEY, record TEXT NOT NULL)")
    runtime=Runtime()
    success=True
    try:
        for path in sorted(src.iterdir()):
            if path.suffix not in ((".epub",".quarantined") if phase=="A" else (".epub",)): continue
            if phase=="B" and not re.fullmatch(r"[0-9a-f]{16}\.epub",path.name): continue
            try:
                data=read_file(path)
            except Reject as exc:
                # No input digest is claimed when we cannot read a regular bounded file.
                name_hash=sha(os.fsencode(path.name))
                name=path.stem if phase=="B" else name_hash[:16]
                bad={**meta,"runtime":phase,"input_sha256":None,"source_name_sha256":name_hash,
                     "status":"REFUSED" if phase=="B" else "QUARANTINED","reason_codes":[exc.code],"gates":{}}
                line=json.dumps(bad,sort_keys=True)
                withdraw(dst,name)
                atomic(dst/(name+".json"),(line+"\n").encode())
                with db: db.execute("INSERT OR REPLACE INTO ledger VALUES(?,?)",("unreadable-"+name_hash,line))
                success=False
                continue
            digest=sha(data)
            name=digest[:16] if phase=="A" else path.stem
            report={**meta,"runtime":phase,"input_sha256":digest,"reason_codes":[],"gates":{}}
            advisory_data={}
            advisory_sha=None
            if phase=="B":
                try:
                    advisory_raw=read_file(src/(name+".json"),16_000_000)
                    advisory_sha=sha(advisory_raw)
                    from .isolation import invoke
                    advisory_data=invoke("advisory","",advisory_raw,timeout=20)
                except (Reject,ValueError,RecursionError):
                    pass
            key=sha(json.dumps([phase,name,digest,advisory_sha,meta["build_sha256"],options],sort_keys=True).encode())
            target=dst/(name+".epub")
            old=db.execute("SELECT record FROM ledger WHERE key=?",(key,)).fetchone()
            if old:
                prior=json.loads(old[0])
                old_target=dst/"held"/target.name if prior["status"]=="DEGRADED" else target
                if old_target.is_file() and prior.get("output_sha256")==sha(read_file(old_target)):
                    atomic(dst/(name+".json"),(old[0]+"\n").encode())
                    continue
            start=time.monotonic()
            try:
                if phase=="A":
                    result,audit=runtime.candidate(data,options)
                    report.update(audit,status="CANDIDATE")
                else:
                    result,gates=runtime.verify(data,options)
                    a=advisory_data
                    advisory=clean_advisory(a)
                    pct=advisory.get("fidelity",{}).get("character_retention")
                    status="RELEASED"
                    if pct is None or pct<options["retention_pass"] or "SYMBOL_UNMAPPED" in advisory.get("reason_codes",[]): status="REVIEW"
                    if pct is not None and pct<options["retention_min"]: status="DEGRADED"
                    original=a.get("input_sha256") if isinstance(a,dict) else ""
                    if isinstance(original,str) and re.fullmatch("[a-f0-9]{64}",original) and original.startswith(name):
                        report["input_sha256"]=original
                    report.update(advisory,status=status,gates=gates,candidate_sha256=digest,output_sha256=sha(result))
                    if status=="DEGRADED": target=dst/"held"/target.name
                atomic(target,result)
            except Reject as e:
                is_gate=e.code.startswith("GATE_") or e.code in ("IR_INVALID","CONTAINMENT","ASSET_ENVIRONMENT") or phase=="B"
                report.update(status="REFUSED" if is_gate else "QUARANTINED",reason_codes=[e.code])
                if e.detail: report["untrusted_detail"]=str(e.detail)[:256]
                success=False
            # Withdraw a previous publication if a changed build/profile refuses or holds it.
            if report["status"] in ("QUARANTINED","REFUSED","DEGRADED"):
                withdraw(dst,name)
            report["elapsed_seconds"]=round(time.monotonic()-start,3)
            line=json.dumps(report,ensure_ascii=True,allow_nan=False,sort_keys=True)
            atomic(dst/(name+".json"),(line+"\n").encode())
            with db:
                db.execute("INSERT OR REPLACE INTO ledger VALUES(?,?)",(key,line))
            print(json.dumps({"book":name,"runtime":phase,"status":report["status"],"seconds":report["elapsed_seconds"],"reasons":report["reason_codes"][:1]}),flush=True)
    finally:
        runtime.close(); db.close()
    return success
