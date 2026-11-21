"""Compare real Chromium/WebKit document trees and instrument an epub.js reading session."""
import base64
import secrets
from playwright.sync_api import Error as BrowserError
from pathlib import Path
from playwright.sync_api import sync_playwright
from .errors import Reject
from .fonts import tool_dir
from .zipgate import read_zip

# Each Blob is loaded into an actual frame with its supplied MIME type. We hash
# the same event stream as the independent XML/HTML parsers in gates.py.
COMPARE = """async docs => {
  async function measure(name, type) {
    const url=location.origin+'/'+type+'/'+name;
    const frame=document.createElement("iframe");
    const loaded=new Promise((resolve,reject)=>{frame.onload=resolve;frame.onerror=reject});
    frame.src=url; document.body.append(frame);
    try {
      await Promise.race([loaded,new Promise((_,rej)=>setTimeout(()=>rej(Error("frame load timed out")),15000))]);
      const out=[], stack=[[frame.contentDocument.documentElement,false]];
      while(stack.length) {
        const [n,closing]=stack.pop();
        if(closing){out.push(["/"]);continue}
        if(n.nodeType===Node.TEXT_NODE){out.push(["t",n.data]);continue}
        if(n.nodeType!==Node.ELEMENT_NODE)throw Error("Unexpected document node");
        const attrs=Array.from(n.attributes,a=>[a.name,a.value]).sort((a,b)=>a[0]<b[0]?-1:a[0]>b[0]?1:0);
        out.push([n.namespaceURI||"",n.localName,attrs]); stack.push([n,true]);
        for(let i=n.childNodes.length-1;i>=0;i--)stack.push([n.childNodes[i],false]);
      }
      const bytes=new TextEncoder().encode(JSON.stringify(out));
      return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),b=>b.toString(16).padStart(2,"0")).join("");
    } finally {frame.remove()}
  }
  const result=[];
  for(const [name,expected] of docs) {
    const [x,h]=await Promise.all([measure(name,"xml"),measure(name,"html")]);
    if(x!==expected||h!==expected) result.push([name,x===expected,h===expected]);
  }
  return result;
}"""
ORIGIN = "https://reader.invalid/"


class BrowserGates:
    def __init__(self):
        self.playwright=sync_playwright().start()
        self.browsers={}
        try:
            for name in ("chromium","webkit"):
                self.browsers[name]=getattr(self.playwright,name).launch(headless=True)
        except BaseException:
            self.close()
            raise

    def context(self, browser, files=None, nonce=None):
        context=browser.new_context()
        requests=[]
        def intercept(route):
            url=route.request.url
            if url==ORIGIN and route.request.is_navigation_request() and route.request.frame.parent_frame is None:
                headers={}
                if nonce:
                    headers["Content-Security-Policy-Report-Only"]=f"script-src 'nonce-{nonce}'; report-uri /policy-report"
                route.fulfill(headers=headers,content_type="text/html",body="<!doctype html><html><body><div id='book'></div></body></html>")
            elif nonce and url==ORIGIN+"policy-report" and route.request.method=="POST":
                route.fulfill(status=204)
            elif files is not None and url.startswith((ORIGIN+"xml/",ORIGIN+"html/")):
                mime,path=url[len(ORIGIN):].split("/",1)
                body=files.get(path)
                if body is None:
                    route.abort()
                else:
                    suffix=path.rsplit(".",1)[-1]
                    types={"xhtml":"text/html" if mime=="html" else "application/xhtml+xml","css":"text/css",
                           "png":"image/png","jpg":"image/jpeg","ttf":"font/ttf"}
                    route.fulfill(content_type=types[suffix],body=body)
            else:
                requests.append(route.request.resource_type)
                route.abort()
        context.route("**/*",intercept)
        if nonce:
            # WebKit emits securitypolicyviolation in the srcdoc frame. Report-only
            # observes the execution attempt while leaving the reading session active.
            context.add_init_script("""addEventListener('securitypolicyviolation',event=>{
                if(self!==top && event.disposition==='report' && event.effectiveDirective.startsWith('script-src'))
                    console.warn('epubcdr-book-script-observed');
            });""")
        page=context.new_page()
        page.set_default_timeout(30000)
        page.goto(ORIGIN)
        return context,page,requests

    def run(self,data,trees):
        entries,_=read_zip(data)
        docs=list(trees.items())
        count=0
        for name,browser in self.browsers.items():
            context,page,_=self.context(browser,entries)
            try:
                for start in range(0,len(docs),8):
                    diff=page.evaluate(COMPARE,docs[start:start+8])
                    if diff: raise Reject("GATE_BROWSER_DIFF",f"{name} {diff[0]}")
                count+=len(docs)*2
            finally: context.close()
        for name,browser in self.browsers.items():
            try:
                self.reader_open(name,browser,data)
            except BrowserError as exc:
                raise Reject("GATE_ACTIVITY",name+" reader session failed") from exc
        return {"document_loads":count,"engines":{n:b.version for n,b in self.browsers.items()},
                "activity_engines":list(self.browsers),"reader":"epub.js 0.3.93","requests":0,"book_scripts":0}

    def reader_open(self,name,browser,data):
        nonce=secrets.token_urlsafe(24) if name=="webkit" else None
        context,page,requests=self.context(browser,nonce=nonce)
        scripts=[]
        try:
            page.on("console",lambda m: scripts.append("policy") if m.text=="epubcdr-book-script-observed" else None)
            for filename in ("jszip.min.js","epub.min.js"):
                source=(tool_dir()/filename).read_text()
                page.evaluate("""([text,nonce])=>{
                    const script=document.createElement('script');
                    if(nonce)script.nonce=nonce;
                    script.textContent=text;document.head.append(script);
                }""",[source,nonce])
            if name=="chromium":
                devtools=context.new_cdp_session(page)
                devtools.send("Page.enable")
                main=devtools.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
                frame_context={}
                def created(event):
                    c=event["context"]; aux=c.get("auxData",{})
                    frame_context[c["id"]]=aux.get("frameId")!=main and aux.get("isDefault") is True
                devtools.on("Runtime.executionContextCreated",created)
                devtools.on("Debugger.scriptParsed",lambda e: scripts.append("compiled") if frame_context.get(e["executionContextId"]) else None)
                devtools.send("Runtime.enable")
                devtools.send("Debugger.enable")
            result=page.evaluate("""async encoded => {
              const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
              const book=ePub(bytes.buffer,{openAs:"binary",replacements:"base64"});
              const render=book.renderTo("book",{width:600,height:800,allowScriptedContent:true});
              return await Promise.race([
                (async()=>{await book.ready;await render.display();return render.getContents().length})(),
                new Promise((_,reject)=>setTimeout(()=>reject(Error("epub.js open timed out")),30000))]);
            }""",base64.b64encode(data).decode("ascii"))
            page.wait_for_timeout(100)
            if not result or requests or scripts:
                raise Reject("GATE_ACTIVITY",f"{name} documents={result}, requests={len(requests)}, scripts={len(scripts)}")
        finally: context.close()

    def close(self):
        for browser in self.browsers.values(): browser.close()
        self.playwright.stop()
