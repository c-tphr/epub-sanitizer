"""Lossless reconstruction from numerical, dequantized 8×8 DCT blocks.

No JPEG header, quantization table, marker, entropy-coded scan or original file
is returned to the writer. Sampling and dimensions are the only coding traits
in the IR. Each canonical quantization table is derived from the coefficients.
"""
import base64
import binascii
import io
import math
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from .errors import Reject


def frame(data):
    """Read only the pre-scan marker framing in the disposable asset worker."""
    if data[:2]!=b"\xff\xd8": return None
    i=2; shape=None; huffman=False
    while i<len(data):
        if data[i]!=255: return None
        while i<len(data) and data[i]==255: i+=1
        if i+3>len(data): return None
        kind=data[i]; size=int.from_bytes(data[i+1:i+3],"big")
        if size<2 or i+1+size>len(data): return None
        segment=data[i+3:i+1+size]
        if kind==0xda: return shape if huffman else None
        if kind==0xc4: huffman=True
        elif kind in (0xc0,0xc1,0xc2):
            if shape or len(segment)<6 or segment[0]!=8: return None
            h,w,n=struct.unpack_from(">HHB",segment,1)
            if n not in (1,3) or len(segment)!=6+3*n: return None
            factors=[]
            for j in range(n):
                vh=segment[7+3*j]
                if vh not in (0x11,0x12,0x21,0x22): return None
                factors.append([vh & 15,vh >> 4])
            if sum(v*x for v,x in factors)>10: return None
            shape=w,h,factors
        elif 0xc0<=kind<=0xcf:
            return None
        i+=size+1
    return None


def _blocks(w,h,sampling):
    vmax=max(v for v,_ in sampling); hmax=max(x for _,x in sampling)
    return [(math.ceil(h*v/(8*vmax)), math.ceil(w*x/(8*hmax))) for v,x in sampling]


def extract(data,image):
    from PIL import Image
    geometry=frame(data)
    if not geometry: return None
    w,h,sampling=geometry
    if (w,h)!=(image["width"],image["height"]) or max(w,h)>3200: return None
    with Image.open(io.BytesIO(data),formats=["JPEG"]) as source:
        if source.mode not in ("RGB","L") or source.info.get("icc_profile") or source.getexif().get(274,1)!=1:
            return None
    executable=shutil.which("jpegtran")
    if not executable: raise Reject("JPEGTRAN_UNAVAILABLE")
    with tempfile.TemporaryDirectory() as wd:
        regenerated=Path(wd)/"coefficients.jpg"
        with regenerated.open("wb") as out:
            try:
                run=subprocess.run([executable,"-copy","none","-optimize"],input=data,stdout=out,stderr=subprocess.DEVNULL,timeout=25)
            except subprocess.TimeoutExpired: raise Reject("WORKER_TIMEOUT") from None
        if run.returncode<0: raise Reject("WORKER_CRASH")
        if run.returncode!=0: return None
        return read_regenerated_coefficients(regenerated,w,h,sampling)


def read_regenerated_coefficients(regenerated,w,h,sampling):
    import jpeglib
    import numpy as np
    jpeglib.version.set("turbo210")
    j=jpeglib.read_dct(str(regenerated))
    if j.jpeg_color_space not in (jpeglib.JCS_YCbCr,jpeglib.JCS_GRAYSCALE): return None
    planes=[j.Y] if len(sampling)==1 else [j.Y,j.Cb,j.Cr]
    blocks=[]
    for i,(plane,shape) in enumerate(zip(planes,_blocks(w,h,sampling))):
        if plane.shape!=(*shape,8,8): return None
        q=j.get_component_qt(i)
        if q.min()<1 or q.max()>255 or plane.min() < -1024 or plane.max()>1023: return None
        values=plane.astype(np.int32)*q.astype(np.int32)
        blocks.append(base64.b64encode(values.astype("<i4",copy=False).tobytes()).decode("ascii"))
    return {"sampling":sampling,"blocks":blocks}

def canonicalize_generated(data):
    # Only called on a JPEG freshly produced from a schema-validated pixel
    # buffer. A later lossless pass will generate the same quantizers and scan.
    from PIL import Image
    w,h,sampling=frame(data)
    with tempfile.TemporaryDirectory() as wd:
        generated=Path(wd)/"generated.jpg"
        generated.write_bytes(data)
        dct=read_regenerated_coefficients(generated,w,h,sampling)
    with Image.open(io.BytesIO(data),formats=["JPEG"]) as check:
        return encode({"width":w,"height":h,"mode":check.mode,"dct":dct},check.tobytes())


def arrays(image):
    """Validate all size, range and sampling constraints before native encoding."""
    import numpy as np
    info=image["dct"]
    w,h=image["width"],image["height"]
    if not isinstance(info,dict) or set(info)!={"sampling","blocks"} or not (2<w<=3200 and 2<h<=3200):
        raise Reject("IR_INVALID","DCT header")
    sampling=info["sampling"]; blocks=info["blocks"]
    n={"L":1,"RGB":3}.get(image["mode"])
    if not n or not isinstance(sampling,list) or not isinstance(blocks,list) or len(sampling)!=n or len(blocks)!=n:
        raise Reject("IR_INVALID","DCT component count")
    if not all(isinstance(pair,list) and len(pair)==2 and all(type(i) is int and i in (1,2) for i in pair) for pair in sampling):
        raise Reject("IR_INVALID","DCT sampling")
    if sum(v*x for v,x in sampling)>10: raise Reject("IR_INVALID","DCT MCU")
    planes=[]; tables=[]
    for encoded,(rows,cols) in zip(blocks,_blocks(w,h,sampling)):
        size=rows*cols*64*4
        if not isinstance(encoded,str) or len(encoded)!=4*((size+2)//3): raise Reject("IR_INVALID","DCT size")
        try: raw=base64.b64decode(encoded,validate=True)
        except (ValueError,binascii.Error): raise Reject("IR_INVALID","DCT envelope") from None
        if len(raw)!=size: raise Reject("IR_INVALID","DCT size")
        a=np.frombuffer(raw,dtype="<i4").reshape(rows,cols,8,8)
        if a.min() < -1024*255 or a.max()>1023*255: raise Reject("IR_INVALID","DCT value")
        gcd=np.gcd.reduce(np.abs(a).reshape(-1,64),axis=0)
        qs=[next((q for q in range(min(int(g),255),0,-1) if int(g)%q==0),1) for g in gcd]
        q=np.array(qs,dtype=np.int32).reshape(8,8)
        c=a//q
        if c.min() < -1024 or c.max()>1023 or c.reshape(-1,64)[:,1:].min() < -1023:
            raise Reject("IR_INVALID","DCT magnitude")
        planes.append(np.ascontiguousarray(c,dtype=np.int16))
        tables.append(q.astype(np.int16))
    return planes,tables,sampling


def encode(image,expected_pixels):
    import numpy as np
    import jpeglib
    from PIL import Image
    planes,tables,sampling=arrays(image)
    jpeglib.version.set("turbo210")
    j=jpeglib.from_dct(*planes,qt=np.stack(tables),quant_tbl_no=list(range(len(planes))))
    j.height,j.width=image["height"],image["width"]
    j.samp_factor=np.asarray(sampling,dtype=np.int32)
    with tempfile.TemporaryDirectory() as wd:
        dst=Path(wd)/"image.jpg"
        j.write_dct(str(dst),flags=["OPTIMIZE_CODING"])
        generated=dst.read_bytes()
    with Image.open(io.BytesIO(generated),formats=["JPEG"]) as check:
        if (check.size!=(image["width"],image["height"]) or check.mode!=image["mode"] or check.tobytes()!=expected_pixels):
            raise Reject("JPEG_COEFFICIENT_MISMATCH")
    return generated
