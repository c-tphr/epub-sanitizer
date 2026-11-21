"""Canonical EPUB title and contributor records and their supported refinements."""
import re
from .unicode_policy import label,lang
from .xmlsafe import XML,plain

DC="http://purl.org/dc/elements/1.1/"
OPF="http://www.idpf.org/2007/opf"
KINDS={"title","creator","contributor"}
TITLE_TYPES={"main","subtitle","short","collection","edition","expanded"}
# MARC relators used for publication, editorial, design and performance credits.
RELATORS=set("""abr acp act adi adp aft anl anm ann ant ape apl app aqt arc ard arr art asg asn ato
att auc aud aui aus aut bdd bjd bkd bkp blw bnd bpd brd brl bsl cas ccp chr clb cli cll clr
clt cmm cmp cmt cnc cnd cng cns coe col com con cor cos cot cou cov cpc cpe cph cpl cpt cre crp
crr crt csl csp cst ctb cte ctg ctr cts ctt cur cwt dbp dfc dfd dfe dft dgg dgs dis djo dln
dnc dnr dpc dpt drm drt dsr dst dtc dte dtm dto dub dvc edc edd edm edt egr elg elt eng enj
etr evp exp fac fds fld flm fmd fmk fmo fmp fnd fpy frg gdv gis his hnr hst ill ilu ins inv
isb itr ive ivr jud jug lbr lbt ldr led lee lel len let lgd lie lil lit lsa lse lso ltg lyr
mcp mdc med mfp mfr mod mon mrb mrk msd mte mtk mus nrt opn org orm osp oth own pad pan pat
pbd pbl pdr pfr pht plt pma pmn pop ppm ppt pra prc prd pre prf prg prm prn pro prp prs prt
prv pta pte ptf pth ptt pup rbr rcd rce rcp rdd red ren res rev rpc rps rpt rpy rse rsg rsp
rsr rst rth rtm sad sce scl scr sds sec sfx sgd sgn sht sll sng spk spn spy srv std stg stl
stm stn str tcd tch ths tld tlp trc trl tyd tyg uvp vac vdg voc wac wal wam wat wdc wde win
wit wpr wst""".split())

def allowed(kind,prop,value):
    if prop=="title-type": return kind=="title" and value in TITLE_TYPES
    if prop=="role": return kind in ("creator","contributor") and value in RELATORS
    return prop in ("file-as","alternate-script") and isinstance(value,str) and 0<len(value)<=512

def read(metadata,audit):
    indexed={}
    for e in metadata:
        if e.tag==f"{{{OPF}}}meta" and e.get("refines","").startswith("#"):
            indexed.setdefault(e.get("refines")[1:],[]).append(e)
    credits=[]
    for e in metadata:
        kind=e.tag.removeprefix("{"+DC+"}") if isinstance(e.tag,str) else ""
        if kind not in KINDS: continue
        value=label(plain(e),512,audit,metadata=True)
        if not value:continue
        refs=[]
        for prop in ("role","file-as"):
            v=label(e.get(f"{{{OPF}}}"+prop,""),512,audit,metadata=True)
            if allowed(kind,prop,v): refs.append({"property":prop,"value":v})
        for ref in indexed.get(e.get("id"),()):
            prop=ref.get("property","")
            v=label(plain(ref),512,audit,metadata=True)
            if not allowed(kind,prop,v): continue
            row={"property":prop,"value":v}
            language=lang(ref.get("{"+XML+"}lang",""))
            if language: row["language"]=language
            if row not in refs: refs.append(row)
        row={"kind":kind,"value":value,"refinements":refs}
        language=lang(e.get("{"+XML+"}lang",""))
        if language: row["language"]=language
        credits.append(row)
    return credits
