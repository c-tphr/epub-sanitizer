"""Local Atheris harnesses for parser termination and typed policy outcomes."""
import sys
import atheris

with atheris.instrument_imports():
    from xml.etree import ElementTree
    from epubcdr.errors import Reject
    from epubcdr.zipgate import read_zip
    from epubcdr.xmlsafe import parse
    from epubcdr.css import computed
    from epubcdr.ingest import ingest
    from epubcdr.package import package
    from epubcdr.gates import inspect_candidate

CSS_DOCUMENT=ElementTree.fromstring(
    '<html><body><section class="chapter"><p id="first">Text <em>sample</em>.</p>'
    '<table><tbody><tr><td>Cell</td></tr></tbody></table></section></body></html>'
)


def target(kind,data):
    try:
        if kind=="zip": read_zip(data)
        elif kind=="xml": parse(data)
        elif kind=="css":
            source=data.decode("utf-8","replace")
            # Exercise complete sheets and isolated declaration lists on matching nodes.
            computed(CSS_DOCUMENT,[source,"p {"+source+"}"],{})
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
