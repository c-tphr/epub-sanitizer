import os
from pathlib import Path
import select
import subprocess
import tempfile
from .errors import Reject
from .fonts import tool_dir

class EpubCheck:
    def __init__(self):
        jar = tool_dir()/"epubcheck-5.3.0/epubcheck.jar"
        source = Path(__file__).with_name("data")/"EpubGate.java"
        self.log = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(["java","-Xmx768m","-cp",str(jar),str(source)],stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE,stderr=self.log,text=True,bufsize=1)
    def check(self, data):
        with tempfile.NamedTemporaryFile(suffix=".epub") as f:
            f.write(data)
            f.flush()
            self.proc.stdin.write(f.name+"\n")
            self.proc.stdin.flush()
            if not select.select([self.proc.stdout],[],[],120)[0] or self.proc.stdout.readline().strip()!="0 0":
                # Keep diagnostics local; library diagnostics may quote book text.
                self.log.seek(0)
                detail=self.log.read(2048).decode(errors="replace")
                raise Reject("GATE_EPUBCHECK",detail)
            self.log.seek(0)
            self.log.truncate()
    def close(self):
        self.proc.stdin.close()
        try: self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.log.close()
