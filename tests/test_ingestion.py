"""Benign round-trips and isolated defensive boundary assertions."""
import base64
import io
import os
import unittest
import zipfile
from unittest.mock import patch
import html5lib
from lxml import etree
from PIL import Image
from epubcdr import css,document,images,ingest,ir,mathml,package,svg,unicode_policy,xmlsafe,zipgate
from epubcdr.errors import Reject

OPTIONS={"profile":"device","embed_fonts":"none"}
NS='xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'


def book(body,css_text="",extra=None,metadata="",doc_title="First"):
    entries={
        "mimetype":b"application/epub+zip",
        "book.opf":(f'<package xmlns="{ingest.OPF}" version="3.0" unique-identifier="uuid"><metadata xmlns:dc="{ingest.DC}"><dc:title>A Study</dc:title><dc:language>en</dc:language>{metadata}</metadata><manifest><item id="c" href="one.xhtml" media-type="application/xhtml+xml"/><item id="s" href="layout.css" media-type="text/css"/></manifest><spine><itemref idref="c"/></spine></package>').encode(),
        "one.xhtml":(f'<html {NS}><head><title>{doc_title}</title><link rel="stylesheet" href="layout.css"/></head><body>'+body+'</body></html>').encode(),
        "layout.css":css_text.encode()}
    entries.update(extra or {})
    return package.archive(entries)


class IngestionTests(unittest.TestCase):
    def assert_reject(self,code,fn,*args,**kwargs):
        with self.assertRaises(Reject) as caught:
            fn(*args,**kwargs)
        self.assertEqual(caught.exception.code,code)

    def test_zip_deflate_and_descriptor(self):
        class Stream(io.BytesIO):
            def seekable(self): return False
            def seek(self,*args): raise io.UnsupportedOperation
        stream=Stream()
        with zipfile.ZipFile(stream,"w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("book.txt","By the river.")
        entries,notes=zipgate.read_zip(stream.getvalue())
        self.assertEqual(entries,{"book.txt":b"By the river."})
        self.assertEqual(notes,["MIMETYPE_ANOMALY"])
        self.assert_reject("ZIP_STRUCTURE",zipgate.read_zip,b"")
        self.assert_reject("ZIP_NAME_INVALID",zipgate.name_for,b"../outside",0)

    def test_xml_preflight_precedes_parser(self):
        with patch.object(xmlsafe.etree,"fromstring",side_effect=AssertionError("should not reach parser")):
            self.assert_reject("XML_ENTITY_DECL",xmlsafe.parse,b"<!ENTITY sample 'book'>")
            self.assert_reject("XML_INTERNAL_SUBSET",xmlsafe.parse,b"<!DOCTYPE p []><p/>")
            self.assert_reject("XML_ENCODING",xmlsafe.parse,b"<?xml version='1.0' encoding='utf-7'?><p/>")
        r,_=xmlsafe.parse(b'<!DOCTYPE html SYSTEM "legacy.dtd"><p>&nbsp;&mdash;&amp;</p>')
        self.assertEqual(r.text,"\xa0—&")
        r,_=xmlsafe.parse('<?xml version="1.0" encoding="UTF-16"?><p>花</p>'.encode("utf-16"))
        self.assertEqual(r.text,"花")

    def test_ordered_retention(self):
        source=["First passage. Second passage."]
        ordered,_,_,_,_,bag=ingest.retention(source,["Second passage. First passage."])
        self.assertEqual(bag,100)
        self.assertLess(ordered,90)
        source=["".join("Word "+str(i)+" " for i in range(10000))]
        self.assertEqual(ingest.retention(source,[source[0]+"Addendum"])[0],100)

    def test_feature_settings_and_border(self):
        self.assertEqual(css.valid_declaration("font-feature-settings",'"smcp" on, "kern" off'),'"kern" 0, "smcp" 1')
        self.assertEqual(css.valid_declaration("line-height","150%"),"1.5")
        self.assertIsNone(css.valid_declaration("color","#ffff"))
        b,_=ingest.ingest(book("<p>Small caps</p>",'p{font-feature-settings:"smcp" 1; border:1px solid red;}'),OPTIONS)
        self.assertEqual(b["styles"]["c1"]["border-right-color"],"#ff0000")
        self.assert_roundtrip(b)

    def test_unicode(self):
        examples=["می\u200cخواهم","क्\u200dष","ภา\u200bษา","👩\u200d💻","葛\U000e0101","神","🏴\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f"]
        for s in examples:
            self.assertEqual(unicode_policy.filter_text(s),s)
        self.assertEqual(unicode_policy.filter_text("a\u200db"),"ab")
        nodes=unicode_policy.text_nodes("A \u2067עברית\u2069.")
        self.assertEqual(nodes[1],document.node("bdi",["עברית"],{"dir":"rtl"}))
        self.assertEqual(unicode_policy.label("A\u2067B\u2069"),"AB")

    def test_links_notes_cascade_fixed_point(self):
        body=('<h1 id="title">Study</h1><p class="verse">See <a epub:type="noteref" href="#note">1</a> '
              '<a href="https://example.org/">reference</a>.</p><aside id="note" class="quiet" epub:type="footnote">'
              '<p>Note text.</p></aside><div class="quiet">Printer directions.</div>')
        data=book(body,"p { text-align:left } .verse { text-align:center !important; margin: 0 1em; } .quiet { display:none; }")
        clean,audit=ingest.ingest(data,OPTIONS)
        ir.validate(clean,OPTIONS)
        content=document.text_of(clean["chapters"][0]["body"])
        self.assertIn("Note text.",content)
        self.assertIn("reference (https://example.org/)",content)
        self.assertNotIn("Printer directions",content)
        self.assertIn("HIDDEN_TEXT_REMOVED",audit["reason_codes"])
        self.assertTrue(any(s.get("text-align")=="center" for s in clean["styles"].values()))
        self.assert_roundtrip(clean)

    def assert_roundtrip(self,clean):
        one,_=package.package(clean,OPTIONS)
        rebuilt,_=ingest.ingest(one,OPTIONS)
        two,_=package.package(rebuilt,OPTIONS)
        self.assertEqual(one,two)

    def test_symbols_and_audit(self):
        b,a=ingest.ingest(book('<p class="symbols">J</p> <p>Αlpha</p>', '.symbols{font-family: Wingdings}'),OPTIONS)
        self.assertEqual(document.text_of(b["chapters"][0]["body"]),"☺ Αlpha")
        self.assertIn("SYMBOL_MAPPED",a["reason_codes"])
        self.assertEqual(a["text_review"]["confusable"][0]["untrusted_skeleton"],"Alpha")
        self.assert_roundtrip(b)

    def test_content_model(self):
        data=book('<p>Before<div>Block</div>After</p><h2>One<h3>Two</h3></h2><li>Loose</li><table>Caption<tr><td>Cell</td></tr></table><pre>\nLine</pre>')
        b,_=ingest.ingest(data,OPTIONS)
        self.assert_roundtrip(b)
        data,_=package.package(b,OPTIONS)
        x=zipgate.read_zip(data)[0]["OEBPS/t/c0001.xhtml"]
        xr=etree.fromstring(x); hr=html5lib.parse(x,treebuilder="etree")
        self.assertEqual([(e.tag,e.text,e.tail) for e in xr.iter()],[(e.tag,e.text,e.tail) for e in hr.iter()])

    def test_recovery_and_drm_markers(self):
        payload=book("<p>One<p>Two")
        b,a=ingest.ingest(payload,OPTIONS)
        self.assertTrue(a["recovered"])
        self.assertIn("Two",document.text_of(b["chapters"][0]["body"]))
        self.assert_reject("RECOVERY_REJECTED",ingest.ingest,payload,dict(OPTIONS,on_recovery="reject"))
        self.assert_reject("DRM",ingest.ingest,book("<p>One</p>",extra={"META-INF/rights.xml":b""}),OPTIONS)

    def test_mathml_and_math_fences(self):
        data=book('<p>Formula <math xmlns="'+xmlsafe.MATH+'"><mfenced><mi>a</mi><mi>b</mi></mfenced></math>.</p>')
        b,_=ingest.ingest(data,OPTIONS)
        m=next(n for n,_,_ in ir.nodes(b["chapters"][0]["body"]) if isinstance(n,dict) and n["tag"]=="math")
        self.assertEqual(document.text_of([m]),"(a,b)")
        self.assertTrue(m["attrs"]["alttext"])
        self.assert_roundtrip(b)

    def test_css_closed_values(self):
        for name,val in [("margin-left","-2em"),("color","#aabbcc"),("writing-mode","vertical-rl"),("font-size","1.25em")]:
            self.assertEqual(css.valid_declaration(name,val),val)
        self.assertEqual(css.valid_declaration("color","rgb(255 0 0)"),"#ff0000")
        for val in ("inherit","transparent","#aabbcc00","rgb(0 0 0 / 0)"):
            self.assertIsNone(css.valid_declaration("color",val))

    def test_raster_unit(self):
        b=io.BytesIO()
        Image.new("P",(8,6)).save(b,format="PNG")
        # Model an isolated image with Ghostscript absent. OS containment has
        # separate integration tests and is never changed for actual files.
        with patch.object(images.shutil,"which",return_value=None):
            raster,notes=images.raster(b.getvalue(),2048)
            self.assertEqual(raster["mode"],"RGB")
            self.assertEqual(len(ir.pixel_bytes(raster)),8*6*3)
            tiny=io.BytesIO(); Image.new("RGB",(2,8)).save(tiny,format="PNG")
            self.assertEqual(images.raster(tiny.getvalue(),2048),(None,["TRACKING_PIXEL_LIKE"]))
        self.assertTrue(images.sniff(svg.png_pixels(raster))=="PNG")

    def test_fixed_layout_positions(self):
        data=book('<div style="position:absolute; left:20px; top:10px">Label</div>',metadata='<meta property="rendition:layout">pre-paginated</meta>')
        entries,_=zipgate.read_zip(data)
        entries["one.xhtml"]=entries["one.xhtml"].replace(b"<head>",b'<head><meta name="viewport" content="width=300,height=400"/>')
        b,_=ingest.ingest(package.archive(entries),OPTIONS)
        self.assertEqual(b["chapters"][0]["viewport"],[300,400])
        self.assertIn("absolute",next(iter(b["styles"].values())).values())
        self.assert_roundtrip(b)

if __name__=="__main__": unittest.main()
