"""Regeneration across a typed numeric trust boundary, including odd JPEG dimensions."""
import base64
import io
import json
import os
import unittest
from PIL import Image
from epubcdr import images,isolation,jpeg,package
from epubcdr.errors import Reject


class Coefficients(unittest.TestCase):
    def test_checked_lengths(self):
        bad={"width":19,"height":23,"mode":"RGB","dct":{"sampling":[[1,1]]*3,"blocks":[""]*3}}
        with self.assertRaises(Reject): jpeg.arrays(bad)

    @unittest.skipUnless(os.environ.get("EPUBCDR_TEST_CONTAINMENT")=="1","requires isolated JPEG tools")
    def test_decoder_encoder_and_reingestion(self):
        for mode,sampling,progressive in (("RGB",0,False),("RGB",1,True),("RGB",2,False),("L",0,False)):
            with self.subTest(mode=mode,sampling=sampling,progressive=progressive):
                im=Image.new(mode,(41,29))
                for y in range(29):
                    for x in range(41):
                        c=(31*x+y*7)%256
                        im.putpixel((x,y),c if mode=="L" else (c,(x*19)%256,(y*37)%256))
                src=io.BytesIO()
                im.save(src,format="JPEG",quality=87,subsampling=sampling,progressive=progressive,comment=b"Work in progress")
                pixels=Image.open(io.BytesIO(src.getvalue())).tobytes()
                def rebuild(data):
                    r=isolation.asset("raster",{"data":base64.b64encode(data).decode(),"jpeg_lossless":True})
                    self.assertIn("JPEG_COEFFICIENTS_REBUILT",r["reason_codes"])
                    self.assertEqual(set(r["image"]["dct"]),{"blocks","sampling"})
                    ext,new=package.encode_image(r["image"],False,{"jpeg_lossless":True})
                    self.assertEqual(ext,"jpg")
                    return new
                candidate=rebuild(src.getvalue())
                self.assertEqual(Image.open(io.BytesIO(candidate)).tobytes(),pixels)
                self.assertNotIn(b"Work in progress",candidate)
                self.assertEqual(rebuild(candidate),candidate)


    @unittest.skipUnless(os.environ.get("EPUBCDR_TEST_CONTAINMENT")=="1","requires isolated JPEG tools")
    def test_full_book_fixed_point(self):
        from epubcdr.zipgate import read_zip
        from epubcdr.gates import inspect_candidate
        im=Image.new("RGB",(79,53))
        for y in range(im.height):
            for x in range(im.width): im.putpixel((x,y),((17*x)%256,(31*y)%256,(x*y)%256))
        buf=io.BytesIO(); im.save(buf,format="JPEG",quality=84,comment=b"Photographer note")
        files={"mimetype":package.MIME,"art.jpg":buf.getvalue(),
            "book.opf":(f'<package xmlns="{package.OPF}"><metadata xmlns:dc="{package.DC}"><dc:title>Portrait</dc:title><dc:language>en</dc:language></metadata><manifest><item id="c" href="one.xhtml" media-type="application/xhtml+xml"/><item id="photo" href="art.jpg" media-type="image/jpeg"/></manifest><spine><itemref idref="c"/></spine></package>').encode(),
            "one.xhtml":(f'<html xmlns="{package.XHTML}"><head><title>Portrait</title></head><body><p>Sunset.</p><img src="art.jpg" alt="Sunset"/></body></html>').encode()}
        options={"profile":"device","embed_fonts":"none","jpeg_lossless":True}
        def make(data):
            b,a=isolation.invoke("book",json.dumps(options),data)
            self.assertIn("JPEG_COEFFICIENTS_REBUILT",a["reason_codes"])
            return package.package(b,options)[0]
        rebuilt=make(package.archive(files))
        self.assertEqual(make(rebuilt),rebuilt)
        inspect_candidate(rebuilt,options)
        members,_=read_zip(rebuilt); jpg=members["OEBPS/i/i0001.jpg"]
        self.assertNotIn(b"Photographer note",jpg)
        self.assertEqual(Image.open(io.BytesIO(jpg)).tobytes(),Image.open(buf).tobytes())


if __name__=="__main__": unittest.main()
