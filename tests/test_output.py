import base64
import copy
import io
import zipfile

from hypothesis import given, settings, strategies as st
import pytest

from epubcdr import ir
from epubcdr.gates import inspect_candidate
from epubcdr.errors import Reject
from epubcdr.package import package,markup,archive
from epubcdr.ingest import ingest

OPTIONS={"profile":"device","embed_fonts":"none","mathml":"native","links":"text","keep_isbn":"yes"}

def element(tag,*children,**attrs):
    return {"tag":tag,"attrs":attrs,"children":list(children)}

def fixture(children=None):
    return {"title":"Reading","language":"en","metadata":{},"chapters":[{"title":"Chapter 1","linear":True,
            "body":children if children is not None else [element("p","A quiet afternoon. ",element("em","Read."))]}],
            "images":[],"cover":None,"styles":{},"nav":[{"label":"Chapter 1","href":"c0001.xhtml","depth":1}],
            "landmarks":[{"label":"Start","href":"c0001.xhtml","type":"bodymatter","depth":1}],"pages":[],"direction":""}

def test_literal_fixed_point():
    data,_=package(fixture(),OPTIONS)
    ir2,audit=ingest(data,OPTIONS)
    assert audit["fidelity"]["character_retention"]==100
    assert package(ir2,OPTIONS)[0]==data
    assert inspect_candidate(data,OPTIONS)["count"]==7

def test_rejects_extra_worker_fields():
    book=fixture()
    book["chapters"][0]["body"][0]["attrs"]["style"]="color: red"
    with pytest.raises(Reject,match="IR_INVALID"): package(book,OPTIONS)

def test_wrong_pixel_envelope():
    book=fixture()
    book["images"]=[{"width":10,"height":10,"mode":"RGB","pixels":"QQ=="}]
    with pytest.raises(Reject,match="IR_INVALID"): package(book,OPTIONS)

def test_zip_change_refused():
    data,_=package(fixture(),OPTIONS)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files={p:z.read(p) for p in z.namelist()}
    files["OEBPS/t/c0001.xhtml"]=files["OEBPS/t/c0001.xhtml"].replace(b"<p>",b'<p class="unused" style="color:red">')
    with pytest.raises(Reject,match="GATE_TRIPWIRE"): inspect_candidate(archive(files),OPTIONS)

@given(st.text(alphabet=st.sampled_from(list("A𐐀甲ż&<>\"]]>אבش")+["\n","\t","\u2028"]),min_size=1,max_size=70))
@settings(max_examples=125,deadline=None)
def test_generated_text_roundtrip(text):
    b=fixture([element("p",text,element("em","123"))])
    out,_=package(b,OPTIONS)
    assert inspect_candidate(out,OPTIONS)["trees"]

def test_drop_caps_survive_both_passes():
    from tests.test_ingestion import book
    raw=book('<p>Verse</p>',css_text='p::first-letter {float:left;font-size:2em}')
    b,_=ingest(raw,OPTIONS)
    data,_=package(b,OPTIONS)
    assert any('first-letter/float' in style for style in b['styles'].values())
    assert inspect_candidate(data,OPTIONS)['trees']
    assert package(ingest(data,OPTIONS)[0],OPTIONS)[0]==data

def test_native_math_agreement():
    b=fixture([element("p",element("math",element("mi","x"),alttext="x"))])
    assert inspect_candidate(package(b,OPTIONS)[0],OPTIONS)["trees"]

def test_positioned_class_is_scoped():
    b=fixture([element("p","text",**{"class":"c1"})])
    b['styles']={'c1':{'position':'absolute'}}
    with pytest.raises(Reject,match='IR_INVALID'):
        package(b,OPTIONS)

def test_nested_list_and_legacy_anchors_roundtrip():
    from tests.test_ingestion import book
    raw=book('<ul><a id="old"></a><li>Parent<ul><li>Child</li></ul></li></ul><p><a href="#old">Earlier</a></p>')
    rebuilt=package(ingest(raw,OPTIONS)[0],OPTIONS)[0]
    assert package(ingest(rebuilt,OPTIONS)[0],OPTIONS)[0]==rebuilt
    assert inspect_candidate(rebuilt,OPTIONS)["trees"]

def test_truncation_stays_fixed_at_a_word_boundary():
    from epubcdr.unicode_policy import label
    s="0123456789 abc"
    assert label(label(s,11),11)==label(s,11)

def test_zip_redundant_options_still_require_matching_stream():
    from epubcdr.zipgate import read_zip
    import struct
    data=bytearray(package(fixture(),OPTIONS)[0])
    for sig,offset in [(b"PK\x03\x04",6),(b"PK\x01\x02",8)]:
        start=0
        while (at:=data.find(sig,start))>=0:
            bits,=struct.unpack_from("<H",data,at+offset)
            struct.pack_into("<H",data,at+offset,bits|0x16)
            start=at+4
    assert "ZIP_COMPRESSION_HINTS" in read_zip(data)[1]
    data[data.index(b"application/epub+zip")]=0
    with pytest.raises(Reject):
        read_zip(data)

def test_metadata_refinements_and_collection():
    from tests.test_ingestion import book
    raw=book("<p>Book</p>",metadata='<dc:creator id="writer">Author</dc:creator><meta refines="#writer" property="role" scheme="marc:relators">aut</meta><meta name="calibre:series" content="Shelf"/><meta name="calibre:series_index" content="2"/>')
    b,_=ingest(raw,OPTIONS)
    data,_=package(b,OPTIONS)
    assert package(ingest(data,OPTIONS)[0],OPTIONS)[0]==data
    from epubcdr.zipgate import read_zip
    opf=read_zip(data)[0]['OEBPS/package.opf']
    assert b'scheme="marc:relators"' in opf and b'refines="#series1"' in opf

def test_nested_definition_normalization():
    from tests.test_ingestion import book
    b,_=ingest(book("<p><dfn>One <dfn>two</dfn></dfn></p>"),OPTIONS)
    data,_=package(b,OPTIONS)
    from epubcdr.zipgate import read_zip
    assert read_zip(data)[0]["OEBPS/t/c0001.xhtml"].count(b"<dfn>")==1
    assert package(ingest(data,OPTIONS)[0],OPTIONS)[0]==data
