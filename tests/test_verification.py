import copy
import io
import json
import os
from pathlib import Path
import tempfile
import zipfile
from unittest.mock import patch

import jsonschema
import pytest
from hypothesis import given, settings, strategies as st

from epubcdr import batch, ir
from epubcdr.errors import Reject
from epubcdr.package import package,archive
from epubcdr.css import valid_declaration
from epubcdr.ingest import ingest
from epubcdr.audit import audit_record
from tests.test_output import fixture,element,OPTIONS


def test_documented_and_runtime_schemas_accept_the_same_fixture():
    schema=json.loads(Path(ir.__file__).with_name("data").joinpath("ir.schema.json").read_text())
    validator=jsonschema.Draft202012Validator(schema)
    book=fixture()
    validator.validate(book)
    assert ir.validate(book,OPTIONS)==book
    book["chapters"][0]["script"]="unrecognized"
    with pytest.raises(jsonschema.ValidationError): validator.validate(book)
    with pytest.raises(Reject): ir.validate(book,OPTIONS)


def test_audit_cannot_override_status():
    data=package(fixture(),OPTIONS)[0]
    audit=ingest(data,OPTIONS)[1]
    audit["runtime"]="B"
    audit["status"]="RELEASED"
    audit["untrusted_hidden_text"]=["\x1b[31m"+"a"*800]
    clean=audit_record(audit)
    assert "runtime" not in clean and "status" not in clean
    assert len(clean["untrusted_hidden_text"][0])<=256 and "\x1b" not in clean["untrusted_hidden_text"][0]


def test_distinct_candidates_and_disk_ledger_on_error(tmp_path):
    incoming=tmp_path/"in"; incoming.mkdir()
    dest=tmp_path/"out"
    (incoming/"1111111111111111.epub").symlink_to(tmp_path/"absent")
    (incoming/"2222222222222222.epub").write_bytes(b"bounded verification test")
    (incoming/"2222222222222222.json").write_text("[malformed")
    class Fake:
        def verify(self,data,options): return data,{"G2":True}
        def close(self): pass
    with patch("epubcdr.batch.Runtime",Fake),patch("epubcdr.isolation.invoke",return_value={}):
        assert batch.run_batch("B",incoming,dest,dict(OPTIONS,retention_pass=98,retention_min=90)) is False
    assert json.loads((dest/"1111111111111111.json").read_text())["status"]=="REFUSED"
    assert json.loads((dest/"2222222222222222.json").read_text())["status"]=="REVIEW"


@given(st.sampled_from(["text-indent","margin-left","padding-top"]),st.integers(min_value=0,max_value=30))
def test_canonical_css_reparses(property_name,number):
    value=valid_declaration(property_name,str(number)+"px")
    assert value is not None and valid_declaration(property_name,value)==value


@given(st.lists(st.tuples(st.sampled_from(["p","blockquote","section"]),st.text(alphabet=list("abc漢 م&<>"),min_size=1,max_size=24)),min_size=1,max_size=8))
@settings(max_examples=80,deadline=None)
def test_generated_packages_are_fixed_points(rows):
    book=fixture([element(tag,text) for tag,text in rows])
    rebuilt=package(book,OPTIONS)[0]
    assert package(ingest(rebuilt,OPTIONS)[0],OPTIONS)[0]==rebuilt

def test_optional_xml_limit_drops_only_asset():
    from epubcdr.ingest import Context
    audit={}
    blob=b'<svg xmlns="http://www.w3.org/2000/svg"><path d="'+b"1 "*40000+b'"/></svg>'
    ctx=Context({"cover.svg":blob},{"cover.svg":"image/svg+xml"},OPTIONS,audit)
    assert not ctx.classify("cover.svg")
    assert audit["counts"]["RESOURCE_LIMIT_DROPPED"]==1
    ctx=Context({"cover.svg":blob},{"cover.svg":"image/svg+xml"},OPTIONS,{})
    with pytest.raises(Reject,match="LIMIT_EXCEEDED"):ctx.classify("cover.svg",spine=True)
