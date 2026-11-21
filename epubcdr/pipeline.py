"""Stage A constructs candidates. Stage B independently constructs the release bytes."""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import time

from . import __version__
from .browser import BrowserGates
from .conformance import EpubCheck
from .errors import Reject
from .fonts import subset_bytes
from .gates import inspect_candidate
from .isolation import invoke,selftest
from .package import package
from .zipgate import read_zip

def sha(data):
    return hashlib.sha256(data).hexdigest()


def build_id():
    h=hashlib.sha256()
    root=Path(__file__).resolve().parent
    for p in sorted([*root.glob("*.py"),*(root/"data").glob("*")]):
        if p.is_file():
            h.update(p.name.encode()+b"\0"+p.read_bytes())
    return h.hexdigest()


def rebuild(data,options):
    book,audit=invoke("book",json.dumps(options),data)
    try:
        from .audit import audit_record
        audit=audit_record(audit)
        result,provenance=package(book,options)
    except Reject:
        raise
    except (KeyError,TypeError,AttributeError,IndexError,ValueError,RecursionError,OverflowError) as exc:
        raise Reject("IR_INVALID","invalid worker data") from exc
    return result,audit,provenance


class Runtime:
    def __init__(self):
        selftest()
        self.java=EpubCheck()
        self.browsers=None

    def verify(self,candidate,options):
        reproduced,_,fonts=rebuild(candidate,options)
        if reproduced!=candidate:
            raise Reject("GATE_FIXED_POINT")
        # All following parsers see bytes generated locally from validated IR.
        static=inspect_candidate(reproduced,options)
        entries,_=read_zip(reproduced)
        for i,font in enumerate(fonts,1):
            check=subset_bytes(font["source"],tuple(font["points"]),i)
            if entries.get(f"OEBPS/f/f{i:02}.ttf")!=check:
                raise Reject("GATE_FONT_PROVENANCE")
        self.java.check(reproduced)
        if self.browsers is None:
            self.browsers=BrowserGates()
        browser=self.browsers.run(reproduced,static["trees"])
        return reproduced,{"G1":True,"G2":True,"G3":True,"G4":True,"G5":True,"G6":True,
                           "G7":True,"G8":True,"G9":True,"browser":browser,"font_files":len(fonts),
                           "epubcheck":"5.3.0","fatal_errors":0,"errors":0,"text_sha256":static["text_sha256"],"characters":static["characters"]}

    def candidate(self,data,options):
        start=time.monotonic()
        candidate,audit,fonts=rebuild(data,options)
        _,checks=self.verify(candidate,options)
        if audit["fidelity_output"]["normalized_sha256"]!=checks["text_sha256"]:
            raise Reject("GATE_FIDELITY","serialized text differs from the IR")
        audit.update({"input_sha256":sha(data),"output_sha256":sha(candidate),"gates":checks,
                      "fonts":fonts,"candidate_seconds":round(time.monotonic()-start,3)})
        return candidate,audit

    def close(self):
        self.java.close()
        if self.browsers is not None: self.browsers.close()


def versions():
    return {p:importlib.metadata.version(p) for p in ("lxml","pillow","html5lib","tinycss2","cssselect2","fonttools","nh3","regex","charset-normalizer","playwright")}


def record(options):
    return {"pipeline_version":__version__,"build_sha256":build_id(),"profile":options["profile"],
            "options":options,"versions":versions(),"css_media":"screen color 600x800"}
