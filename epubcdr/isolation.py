"""Isolated processes exchange a bounded JSON envelope over inherited descriptors."""
import ctypes
import errno
import json
import os
from pathlib import Path
import resource
import signal
import socket
import struct
import time
from contextlib import contextmanager
import subprocess
import sys
import tempfile

from .errors import Reject

_ROOT = str(Path(__file__).resolve().parent.parent)
_ENTRY = "import sys;sys.path.insert(0,"+repr(_ROOT)+");from epubcdr.isolation import worker;worker()"
MAX_REPLY = 500_000_000
MAX_RENDER = 32 * 1024**2
RENDER_AS = 8 << 40
BOOK_AS = 4 << 30
_render_socket = None


def prctl(option,value):
    libc=ctypes.CDLL(None,use_errno=True)
    if libc.prctl(option,value,0,0,0):
        raise OSError(ctypes.get_errno(),"prctl")


def read_exact(channel,count):
    out=bytearray()
    while len(out)<count:
        part=channel.recv(min(count-len(out),65536))
        if not part: raise EOFError
        out.extend(part)
    return bytes(out)


def render_broker(channel):
    # Only two fixed job types. JSON request bytes pass straight to an isolated
    # child. The broker has neither the book input nor an orchestrator handle.
    for fd in (0,1,2):
        try: os.close(fd)
        except OSError: pass
    while True:
        kind=channel.recv(1)
        if not kind: return
        if kind not in (b"m",b"p"): return
        size=struct.unpack(">I",read_exact(channel,4))[0]
        if not 0<size<=MAX_RENDER: return
        request=read_exact(channel,size)
        try:
            result=_invoke("asset","math" if kind==b"m" else "page",request,timeout=45)
            reply=json.dumps({"value":result},separators=(",",":")).encode()
        except Reject as exc:
            reply=json.dumps({"error":exc.code}).encode()
        if len(reply)>MAX_REPLY: return
        channel.sendall(struct.pack(">I",len(reply))+reply)


@contextmanager
def book_limits():
    global _render_socket
    # Create the separately limited renderer before the book's irreversible hard
    # limit. No original bytes have been read at this point.
    a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_STREAM)
    parent=os.getpid()
    pid=os.fork()
    if pid==0:
        a.close()
        try:
            prctl(1,signal.SIGKILL)  # PR_SET_PDEATHSIG
            if os.getppid()==parent: render_broker(b)
        except (OSError,EOFError,ValueError): pass
        finally: os._exit(0)
    b.close()
    a.settimeout(50)
    _render_socket=a
    try:
        resource.setrlimit(resource.RLIMIT_AS,(BOOK_AS,BOOK_AS))
        yield
    finally:
        _render_socket=None
        a.close()
        try: os.kill(pid,signal.SIGKILL)
        except ProcessLookupError: pass
        os.waitpid(pid,0)


def broker_request(kind,data):
    if len(data)>MAX_RENDER: raise Reject("LIMIT_EXCEEDED")
    try:
        _render_socket.sendall((b"m" if kind=="math" else b"p")+struct.pack(">I",len(data))+data)
        size=struct.unpack(">I",read_exact(_render_socket,4))[0]
        if not 0<size<=MAX_REPLY: raise Reject("WORKER_CRASH")
        reply=json.loads(read_exact(_render_socket,size))
    except TimeoutError: raise Reject("WORKER_TIMEOUT") from None
    except (EOFError,ValueError,OSError): raise Reject("WORKER_CRASH") from None
    if "error" in reply: raise Reject(reply["error"])
    return reply["value"]


def cleanup_descendants():
    # Only the dedicated supervisor's descendants are in scope. A process that
    # called setsid/double-fork still gets adopted by this Linux subreaper.
    children=Path(f"/proc/self/task/{os.getpid()}/children")
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if children.is_file():
            pids=[int(s) for s in children.read_text().split()]
        else:
            # The Linux CHILDREN procfs option is absent on some Colab kernels.
            pids=[]
            for pidfile in Path("/proc").glob("[0-9]*/stat"):
                try:
                    fields=pidfile.read_text().rsplit(")",1)[1].split()
                    if int(fields[1])==os.getpid(): pids.append(int(pidfile.parent.name))
                except (FileNotFoundError,ProcessLookupError,PermissionError): continue
        if not pids: return
        for pid in pids:
            try: os.kill(pid,signal.SIGKILL)
            except ProcessLookupError: pass
        for pid in pids:
            try: os.waitpid(pid,os.WNOHANG)
            except ChildProcessError: pass
        time.sleep(.01)
    raise Reject("CONTAINMENT","descendant cleanup")


def supervised_book(argument,data,timeout):
    # A single trusted, private subreaper per book keeps simultaneous jobs and
    # long-lived validators outside one another's termination scope.
    parent=os.getpid()
    with tempfile.TemporaryFile() as result:
        pid=os.fork()
        if pid==0:
            try:
                def terminate(signum,frame): raise Reject("WORKER_TIMEOUT")
                signal.signal(signal.SIGTERM,terminate)
                prctl(1,signal.SIGTERM)
                prctl(36,1)  # PR_SET_CHILD_SUBREAPER
                if os.getppid()!=parent: os._exit(1)
                try: envelope={"value":_invoke("book",argument,data,timeout)}
                except Reject as exc: envelope={"error":exc.code}
                finally: cleanup_descendants()
                result.write(json.dumps(envelope,separators=(",",":")).encode())
                result.flush()
                os._exit(0)
            except BaseException: os._exit(1)
        try:
            waited,status=os.waitpid(pid,0)
        except BaseException:
            try: os.kill(pid,signal.SIGTERM)
            except ProcessLookupError: pass
            os.waitpid(pid,0)
            raise
        if status!=0: raise Reject("WORKER_CRASH")
        result.seek(0); reply=json.load(result)
        if "error" in reply: raise Reject(reply["error"])
        return reply["value"]


def render_memory_bound():
    # Chromium reserves sparse virtual address space. Require a finite kernel
    # memory bound before giving the browser its larger address-space limit.
    for path in ("/sys/fs/cgroup/memory.max","/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try: limit=int(Path(path).read_text().strip())
        except (OSError,ValueError): continue
        if 0<limit<=32<<30: return
    raise Reject("CONTAINMENT","renderer requires a bounded memory cgroup")



def network_off():
    lib = ctypes.CDLL("libseccomp.so.2",use_errno=True)
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x7fff0000)
    if not ctx:
        raise RuntimeError("seccomp_init")
    try:
        for name in (b"connect", b"io_uring_setup", b"ptrace",
                     b"process_vm_readv", b"process_vm_writev", b"pidfd_getfd",b"unshare",b"setns",b"mount"):
            number = lib.seccomp_syscall_resolve_name(name)
            if number >= 0 and lib.seccomp_rule_add(ctx,0x50000|errno.EPERM,number,0):
                raise RuntimeError("seccomp_rule_add")
        # Permit local socketpairs needed by browser subprocesses, never AF_INET,
        # AF_INET6, netlink or packet sockets. Named-socket connect is denied above.
        class Compare(ctypes.Structure):
            _fields_ = [("arg",ctypes.c_uint),("op",ctypes.c_int),
                        ("a",ctypes.c_uint64),("b",ctypes.c_uint64)]
        lib.seccomp_rule_add_array.argtypes = [ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,
                                               ctypes.c_uint,ctypes.POINTER(Compare)]
        for name in (b"socket",b"socketpair"):
            ne_unix = Compare(0,1,1,0)
            if lib.seccomp_rule_add_array(ctx,0x50000|errno.EPERM,
                    lib.seccomp_syscall_resolve_name(name),1,ctypes.byref(ne_unix)):
                raise RuntimeError("seccomp socket filter")
        if lib.seccomp_load(ctx):
            raise RuntimeError("seccomp_load")
    finally:
        lib.seccomp_release(ctx)


def worker():
    # No untrusted bytes are consumed before the OS enforces these restrictions.
    network_off()
    try:
        job = sys.argv[1]
        if job == "probe":
            import socket
            from shutil import which
            if os.geteuid()==0 or os.access(Path(__file__).with_name("__init__.py"),os.W_OK) or os.access(Path(__file__).parent,os.W_OK):
                raise Reject("CONTAINMENT", "code writable or worker privileged")
            if which("gs") or any(os.access(p,os.R_OK) for p in ["/content/drive","/content/gdrive","/incoming","/outgoing",sys.argv[2]]):
                raise Reject("CONTAINMENT","unexpected read access or Ghostscript installed")
            try:
                socket.socket()
            except PermissionError:
                pass
            else:
                raise Reject("CONTAINMENT","socket allowed")
            value = True
        elif job == "advisory":
            from .batch import clean_advisory
            try:
                source=json.load(sys.stdin.buffer)
                value=clean_advisory(source)
                if isinstance(source,dict):
                    import re
                    digest=source.get("input_sha256")
                    if isinstance(digest,str) and re.fullmatch("[a-f0-9]{64}",digest):
                        value["input_sha256"]=digest
            except (ValueError,RecursionError):
                value={}
        elif job == "book":
            from .ingest import ingest
            with book_limits():
                data = sys.stdin.buffer.read(500_000_001)
                if len(data)>500_000_000:
                    raise Reject("OVERSIZE")
                value = ingest(data,json.loads(sys.argv[2]))
        elif job == "asset":
            from .images import asset_main
            if sys.argv[2] in ("math","page"): render_memory_bound()
            value = asset_main(sys.argv[2],json.load(sys.stdin.buffer))
        elif job == "candidate":
            from .gates import inspect_candidate
            value = inspect_candidate(sys.stdin.buffer.read(500_000_001),json.loads(sys.argv[2]))
        else:
            raise Reject("CONTAINMENT")
        reply = {"value":value}
    except Reject as e:
        reply = {"error":e.code}
    sys.stdout.buffer.write(json.dumps(reply,ensure_ascii=True,separators=(",",":")).encode())


def invoke(kind,argument,data=b"",timeout=180):
    if kind=="book": return supervised_book(argument,data,timeout)
    return _invoke(kind,argument,data,timeout)


def _invoke(kind, argument, data=b"", timeout=180):
    with tempfile.TemporaryDirectory(prefix="cdr-") as scratch:
        root = os.geteuid()==0
        if root:
            os.chown(scratch,65534,65534)
        def limits():
            resource.setrlimit(resource.RLIMIT_CPU,(120,121))
            cap=RENDER_AS if kind=="book" or kind=="asset" and argument in ("math","page") else BOOK_AS
            resource.setrlimit(resource.RLIMIT_AS,(cap,cap))
            resource.setrlimit(resource.RLIMIT_DATA,(BOOK_AS,BOOK_AS))
            resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_REPLY,MAX_REPLY))
            resource.setrlimit(resource.RLIMIT_CORE,(0,0))
            if root:
                os.setgroups([])
                os.setgid(65534)
                os.setuid(65534)
            libc = ctypes.CDLL(None,use_errno=True)
            if libc.prctl(38,1,0,0,0):
                raise OSError(ctypes.get_errno(),"no_new_privs")
        env = {"PATH":"/opt/epubcdr-tools:/usr/local/bin:/usr/bin:/bin","PLAYWRIGHT_BROWSERS_PATH":os.environ.get("PLAYWRIGHT_BROWSERS_PATH","/ms-playwright"),"LANG":"C.UTF-8","HOME":scratch,"TMPDIR":scratch,
               "EPUBCDR_TOOLS": os.environ.get("EPUBCDR_TOOLS","/opt/epubcdr-tools"),
               "PYTHONDONTWRITEBYTECODE":"1"}
        # A file quota bounds the reply even when the worker is compromised.
        with tempfile.TemporaryFile() as response:
            proc = subprocess.Popen([sys.executable,"-I","-B","-c",_ENTRY,kind,argument],
                                    stdin=subprocess.PIPE,stdout=response,stderr=subprocess.DEVNULL,
                                    preexec_fn=limits,cwd=scratch,env=env,start_new_session=True)
            try:
                proc.communicate(input=data,timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()
                raise Reject("WORKER_TIMEOUT")
            if proc.returncode:
                raise Reject("WORKER_CRASH")
            response.seek(0)
            try:
                reply = json.load(response)
            except (ValueError,RecursionError) as e:
                raise Reject("WORKER_CRASH") from e
            if isinstance(reply,dict) and isinstance(reply.get("error"),str):
                import re
                code = reply["error"]
                raise Reject(code if re.fullmatch(r"[A-Z_]{1,60}",code) else "WORKER_CRASH")
            if not isinstance(reply,dict) or set(reply)!={"value"}:
                raise Reject("WORKER_CRASH")
            return reply["value"]


def asset(kind,payload):
    data=json.dumps(payload,separators=(",",":")).encode()
    if _render_socket is not None and kind in ("math","page"):
        return broker_request(kind,data)
    return invoke("asset",kind,data,timeout=45)


def selftest():
    if os.geteuid() != 0:
        raise Reject("CONTAINMENT","run inside the supplied local runtime or Colab as root")
    with tempfile.NamedTemporaryFile() as private:
        return invoke("probe",private.name)
