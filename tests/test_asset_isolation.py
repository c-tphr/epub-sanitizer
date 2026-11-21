"""Integration coverage in the read-only, networkless Linux runtime."""
import base64
import io
import json
import os
import unittest
from PIL import Image
from epubcdr import ir,isolation,package,zipgate
from epubcdr.images import sniff


@unittest.skipUnless(os.environ.get("EPUBCDR_TEST_CONTAINMENT")=="1","requires the provisioned networkless image")
class IsolatedAssets(unittest.TestCase):
    def check_roundtrip(self,source,profile,code):
        options={"profile":profile,"embed_fonts":"none"}
        b,a=isolation.invoke("book",json.dumps(options),source)
        ir.validate(b,options)
        self.assertIn(code,a["reason_codes"])
        self.assertEqual(len(b["images"]),1)
        pixels=ir.pixel_bytes(b["images"][0])
        self.assertGreater(len(set(pixels)),1)
        candidate,_=package.package(b,options)
        b2,_=isolation.invoke("book",json.dumps(options),candidate)
        repeat,_=package.package(b2,options)
        self.assertEqual(candidate,repeat)

    def sample(self,markup,extra_head="",fxl=False):
        meta='<meta property="rendition:layout">pre-paginated</meta>' if fxl else ""
        opf=(f'<package xmlns="{package.OPF}"><metadata xmlns:dc="{package.DC}"><dc:title>Illustrations</dc:title><dc:language>en</dc:language>{meta}</metadata>'
             '<manifest><item id="one" media-type="application/xhtml+xml" href="one.xhtml"/></manifest><spine><itemref idref="one"/></spine></package>')
        chapter=f'<html xmlns="{package.XHTML}"><head><title>Example</title>{extra_head}</head><body>{markup}</body></html>'
        return package.archive({"mimetype":package.MIME,"book.opf":opf.encode(),"one.xhtml":chapter.encode()})

    def test_sandbox(self):
        self.assertTrue(isolation.selftest())

    def test_math_chromium(self):
        source=self.sample('<p>Ratio <math xmlns="http://www.w3.org/1998/Math/MathML"><mfrac><mi>x</mi><mn>2</mn></mfrac></math>.</p>')
        self.check_roundtrip(source,"web-strict","MATHML_RASTERISED")

    def test_page_chromium(self):
        source=self.sample('<p style="position:absolute;top:5px;left:3px;transform:rotate(5deg)">Sample page</p>',
                           '<meta name="viewport" content="width=200,height=120"/>',True)
        self.check_roundtrip(source,"device","FXL_PAGE_RASTERISED")

    def test_custom_symbol_font_is_rasterized(self):
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        fb=FontBuilder(1000,isTTF=True)
        fb.setupGlyphOrder([".notdef","triangle"])
        fb.setupCharacterMap({0xe001:"triangle"})
        empty=TTGlyphPen(None); triangle=TTGlyphPen(None)
        triangle.moveTo((50,0)); triangle.lineTo((350,700)); triangle.lineTo((650,0)); triangle.closePath()
        fb.setupGlyf({".notdef":empty.glyph(),"triangle":triangle.glyph()})
        fb.setupHorizontalMetrics({".notdef":(700,0),"triangle":(700,50)})
        fb.setupHorizontalHeader(ascent=800,descent=-200)
        fb.setupOS2(sTypoAscender=800,sTypoDescender=-200,usWinAscent=800,usWinDescent=200)
        fb.setupNameTable({"familyName":"Illustration","styleName":"Regular","fullName":"Illustration Regular","psName":"Illustration-Regular"})
        fb.setupPost(); output=io.BytesIO(); fb.save(output)
        source=self.sample('<span class="sign">\ue001</span>',
            '<style>@font-face {font-family: Illustration;src:url(glyph.ttf)} .sign{font-family:Illustration}</style>')
        files,_=zipgate.read_zip(source)
        files["book.opf"]=files["book.opf"].replace(b"</manifest>",b'<item id="glyph" href="glyph.ttf" media-type="font/ttf"/></manifest>')
        files["glyph.ttf"]=output.getvalue()
        self.check_roundtrip(package.archive(files),"device","SYMBOL_RASTERISED")

    def test_descendants_reaped(self):
        from pathlib import Path
        from unittest.mock import patch
        def spawn(*args):
            pid=os.fork()
            if not pid:
                os.setsid()
                os.execl("/bin/sleep","sleep","30")
            return pid
        with patch.object(isolation,"_invoke",spawn):
            pid=isolation.supervised_book("{} ",b"",5)
        self.assertFalse(Path(f"/proc/{pid}").exists())

    def test_svg_resvg(self):
        source=self.sample('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 30 20"><title>Dot</title><circle cx="10" cy="10" r="6" fill="blue"/></svg>')
        self.check_roundtrip(source,"device","SVG_RASTERISED")


if __name__=="__main__": unittest.main()
