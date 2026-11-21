"""Asset worker entry point. Only validated raw pixels cross the output boundary."""
import base64
import binascii
import io
import math
import os
import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path
from .errors import Reject


def sniff(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"): return "PNG"
    if data.startswith(b"\xff\xd8\xff"): return "JPEG"
    if data.startswith((b"GIF87a",b"GIF89a")): return "GIF"
    if data[:4]==b"RIFF" and data[8:12]==b"WEBP": return "WEBP"
    return None


def data_image(uri):
    if len(uri)>7_000_000: return None
    header, comma, body = uri.partition(",")
    if not comma or header.lower() not in {f"data:image/{f};base64" for f in ("png","jpeg","gif","webp")}: return None
    try: data=base64.b64decode(body,validate=True)
    except (ValueError,binascii.Error): return None
    return data if len(data)<=5*1024**2 and sniff(data) else None


def raster(data,limit):
    import PIL
    from PIL import Image, ImageOps, ImageCms, UnidentifiedImageError
    if int(PIL.__version__.split(".")[0])<13 or shutil.which("gs") is not None:
        raise Reject("ASSET_ENVIRONMENT")
    Image.MAX_IMAGE_PIXELS = 35_000_000
    warnings.simplefilter("error",Image.DecompressionBombWarning)
    if not sniff(data): return None, ["IMAGE_DECODE_FAILED"]
    notes=[]
    try:
        with Image.open(io.BytesIO(data),formats=["JPEG","PNG","GIF","WEBP"]) as source:
            if min(source.size)<=2: return None, ["TRACKING_PIXEL_LIKE"]
            if source.width*source.height>35_000_000: return None, ["IMAGE_DECODE_FAILED"]
            frame=None
            if getattr(source,"is_animated",False):
                notes.append("ANIMATED_FLATTENED")
                for i in range(5):
                    try: source.seek(i)
                    except EOFError: break
                    test=source.convert("RGBA")
                    if frame is None: frame=test
                    if test.getbbox() and any(a!=b for a,b in test.convert("RGB").getextrema()):
                        frame=test
                        break
            if frame is None: frame=source
            im = ImageOps.exif_transpose(frame)
            alpha = im.convert("RGBA").getchannel("A") if "A" in im.getbands() or "transparency" in im.info else None
            icc=source.info.get("icc_profile",b"")
            if icc and len(icc)<=1024**2:
                try:
                    im=ImageCms.profileToProfile(im,io.BytesIO(icc),ImageCms.createProfile("sRGB"),outputMode="RGB")
                except (OSError,ValueError,TypeError,ImageCms.PyCMSError):
                    notes.append("ICC_CONVERSION_FALLBACK")
            mode = "L" if im.mode in ("1","L","LA") else "RGB"
            im=im.convert(mode)
            if alpha is not None and alpha.getextrema()[0]<255:
                im=im.convert("RGBA")
                im.putalpha(alpha)
            im.thumbnail((limit,limit),Image.Resampling.LANCZOS)
            raw=im.tobytes()
            return {"width":im.width,"height":im.height,"mode":im.mode,"pixels":base64.b64encode(raw).decode("ascii")},notes
    except (OSError,ValueError,SyntaxError,IndexError,OverflowError,UnidentifiedImageError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        return None,["IMAGE_DECODE_FAILED"]


def render_svg(markup,w,h):
    resvg=Path(os.environ.get("EPUBCDR_TOOLS","/opt/epubcdr-tools"))/"resvg"
    # Some upstream Linux binaries require a newer glibc than Colab/Noble.
    # Probe the binary itself without book data, then choose a pinned backend.
    native=(resvg.is_file() and subprocess.run([resvg,"--version"],stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=5,check=False).returncode==0)
    if not native:
        import resvg_py
        fonts=[str(p) for p in sorted((resvg.parent/"fonts").glob("*.ttf"))]
        try:
            return resvg_py.svg_to_bytes(svg_string=markup,background="#ffffff",width=w,height=h,
                                         skip_system_fonts=True,font_files=fonts)
        except ValueError:
            return b""
    with tempfile.TemporaryDirectory() as td:
        src=Path(td)/"vector.svg"
        out=Path(td)/"pixels.png"
        src.write_text(markup,"utf-8")
        cmd=[resvg,"--skip-system-fonts","--background","#ffffff","--width",str(w),"--height",str(h)]
        for font in sorted((resvg.parent/"fonts").glob("*.ttf")):
            cmd.extend(("--use-font-file",str(font)))
        try:
            p=subprocess.run(cmd+[str(src),str(out)],cwd=td,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=25,check=False)
        except subprocess.TimeoutExpired: raise Reject("WORKER_TIMEOUT") from None
        if p.returncode<0: raise Reject("WORKER_CRASH")
        return out.read_bytes() if p.returncode==0 and out.is_file() and out.stat().st_size<=32*1024**2 else b""


def render_html(markup,kind,w,h):
    from playwright.sync_api import sync_playwright
    import html
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get("EPUBCDR_CHROMIUM") or None)
        try:
            page=browser.new_page(viewport={"width":w,"height":h},device_scale_factor=2 if kind=="math" else 1,java_script_enabled=False)
            page.route("**/*",lambda route: route.abort())
            # All markup here is generated; browser parsing has no role in input ingestion.
            font=""
            matches=[Path(os.environ.get("EPUBCDR_TOOLS","/opt/epubcdr-tools"))/"fonts"/"STIXTwoMath-Regular.ttf"]
            if matches[0].is_file():
                font="@font-face{font-family:CDRMath;src:url(data:font/ttf;base64,"+base64.b64encode(matches[0].read_bytes()).decode()+")}"
            page.set_content("<!doctype html><meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline'\"><style>"+font+"body{background:white;margin:0}math{font-family:CDRMath,math}#content{display:inline-block;max-width:100%}</style><div id=content>"+markup+"</div>",timeout=10000)
            if kind=="math":
                elt=page.locator("#content")
                bounds=elt.bounding_box()
                if not bounds or bounds["width"]*bounds["height"]>4_000_000: return b""
                return elt.screenshot(timeout=10000)
            return page.screenshot(timeout=10000)
        finally: browser.close()


def asset_main(kind,payload):
    if kind=="symbol":
        import PIL
        if int(PIL.__version__.split(".")[0])<13 or shutil.which("gs"): raise Reject("ASSET_ENVIRONMENT")
        pixels=symbol_run(payload)
        return {"image":pixels,"reason_codes":["SYMBOL_RASTERISED"] if pixels else []}
    if kind=="raster":
        try: data=base64.b64decode(payload["data"],validate=True)
        except (ValueError,KeyError,binascii.Error): raise Reject("ASSET_INVALID") from None
    elif kind in ("svg","math","page"):
        markup=payload["markup"]
        w,h=payload.get("width",1200),payload.get("height",800)
        if not isinstance(markup,str) or len(markup)>24*1024**2 or not all(type(n) is int and 1<=n<=3200 for n in (w,h)):
            raise Reject("ASSET_INVALID")
        data = render_svg(markup,w,h) if kind=="svg" else render_html(markup,kind,w,h)
    else: raise Reject("ASSET_INVALID")
    image,reason_codes=raster(data,3200 if payload.get("fixed") else 2048)
    if kind=="raster" and payload.get("jpeg_lossless") and image is not None and sniff(data)=="JPEG":
        from .jpeg import extract
        dct=extract(data,image)
        if dct is not None:
            image["dct"]=dct
            reason_codes.append("JPEG_COEFFICIENTS_REBUILT")
    return {"image":image,"reason_codes":reason_codes}


def symbol_run(payload):
    """Render only glyphs actually present in the selected font's character map."""
    import ctypes
    from PIL import Image,ImageDraw,ImageFont
    text=payload.get("text")
    if not isinstance(text,str) or not 0<len(text)<=128: raise Reject("ASSET_INVALID")
    encoded=payload.get("font")
    if not isinstance(encoded,str) or len(encoded)>24*1024**2: raise Reject("ASSET_INVALID")
    try: data=base64.b64decode(encoded,validate=True)
    except (ValueError,binascii.Error): raise Reject("ASSET_INVALID") from None
    if not data.startswith((b"OTTO",b"\0\1\0\0",b"ttcf",b"wOFF",b"wOF2")): return None
    ft=ctypes.CDLL("libfreetype.so.6")
    pointer=ctypes.c_void_p
    ft.FT_Init_FreeType.argtypes=[ctypes.POINTER(pointer)]
    ft.FT_New_Memory_Face.argtypes=[pointer,ctypes.c_char_p,ctypes.c_long,ctypes.c_long,ctypes.POINTER(pointer)]
    ft.FT_Select_Charmap.argtypes=[pointer,ctypes.c_uint]
    ft.FT_Get_Char_Index.argtypes=[pointer,ctypes.c_ulong]
    ft.FT_Get_Char_Index.restype=ctypes.c_uint
    ft.FT_Done_Face.argtypes=[pointer]
    ft.FT_Done_FreeType.argtypes=[pointer]
    library=pointer(); face=pointer()
    if ft.FT_Init_FreeType(ctypes.byref(library)): return None
    try:
        if ft.FT_New_Memory_Face(library,data,len(data),0,ctypes.byref(face)): return None
        for encoding in ("unic","symb"):
            if ft.FT_Select_Charmap(face,int.from_bytes(encoding.encode(),"big")): continue
            chars=[]
            for char in text:
                cp=ord(char)
                alternatives=[cp]
                if cp<=255: alternatives.append(cp+0xf000)
                if 0xf000<=cp<=0xf0ff: alternatives.append(cp-0xf000)
                chosen=next((c for c in alternatives if ft.FT_Get_Char_Index(face,c)),None)
                if chosen is None: break
                chars.append(chr(chosen))
            if len(chars)!=len(text): continue
            try:
                font=ImageFont.truetype(io.BytesIO(data),size=40,encoding=encoding)
                run="".join(chars); left,top,right,bottom=font.getbbox(run)
                w,h=right-left+4,bottom-top+4
                if not (3<=w<=2048 and 3<=h<=256): return None
                im=Image.new("RGB",(w,h),"white")
                ImageDraw.Draw(im).text((2-left,2-top),run,font=font,fill="black")
                if im.getextrema()[0][0]==255: return None
                return {"width":w,"height":h,"mode":"RGB","pixels":base64.b64encode(im.tobytes()).decode("ascii")}
            except (ValueError,OSError): continue
    finally:
        if face: ft.FT_Done_Face(face)
        ft.FT_Done_FreeType(library)
    return None
