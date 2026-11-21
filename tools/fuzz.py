"""Local Atheris harnesses for parser termination and typed policy outcomes."""
import sys
import atheris

with atheris.instrument_imports():
    from epubcdr.errors import Reject
    from epubcdr.zipgate import read_zip
    from epubcdr.xmlsafe import parse
    from epubcdr.css import valid_declaration
    from epubcdr.ingest import ingest
    from epubcdr.package import package
    from epubcdr.gates import inspect_candidate


def target(kind,data):
    try:
        if kind=="zip": read_zip(data)
        elif kind=="xml": parse(data)
        elif kind=="css":
            prop,_,value=data.decode("utf-8","replace").partition(":")
            valid_declaration(prop,value)
        else:
            options={"profile":"device","embed_fonts":"none"}
            book,_=ingest(data,options)
            rebuilt,_=package(book,options)
            inspect_candidate(rebuilt,options)
    except Reject:
        pass


if __name__=="__main__":
    kind=sys.argv.pop(1)
    if kind not in ("zip","xml","css","ir"): raise SystemExit("target must be zip, xml, css or ir")
    atheris.Setup(sys.argv,lambda data:target(kind,data))
    atheris.Fuzz()
