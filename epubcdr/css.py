"""Compute the cascade against the source tree and retain canonical values only."""
import math
import re
import cssselect2
import tinycss2
from tinycss2.color3 import parse_color
from .errors import Reject
from .unicode_policy import record
from .xmlsafe import local, plain

KEYWORDS = {
"font-style":"normal italic oblique", "font-weight":"normal bold 400 700", "font-variant":"normal small-caps",
"font-variant-caps":"normal small-caps all-small-caps petite-caps all-petite-caps unicase titling-caps",
"text-align":"start end left right center justify", "text-align-last":"auto start end left right center justify",
"text-transform":"none capitalize uppercase lowercase full-width full-size-kana", "text-decoration":"none underline overline line-through",
"vertical-align":"baseline sub super text-top text-bottom middle top bottom", "white-space":"normal nowrap pre pre-wrap pre-line break-spaces",
"hyphens":"none manual auto", "direction":"ltr rtl", "unicode-bidi":"normal embed isolate",
"writing-mode":"horizontal-tb vertical-rl vertical-lr", "text-orientation":"mixed upright sideways", "text-combine-upright":"none all",
"text-emphasis-style":"none filled open dot circle double-circle triangle sesame", "ruby-position":"over under inter-character",
"float":"none left right inline-start inline-end", "clear":"none left right both inline-start inline-end",
"display":"block inline inline-block list-item table inline-table table-row-group table-header-group table-footer-group table-row table-column-group table-column table-cell table-caption",
"list-style-type":"none disc circle square decimal decimal-leading-zero lower-roman upper-roman lower-alpha upper-alpha lower-greek hiragana katakana",
"list-style-position":"inside outside", "caption-side":"top bottom", "table-layout":"auto fixed", "empty-cells":"show hide",
"border-collapse":"collapse separate", "break-before":"auto avoid page left right recto verso", "break-after":"auto avoid page left right recto verso",
"break-inside":"auto avoid avoid-page", "page-break-before":"auto always avoid left right","page-break-after":"auto always avoid left right","page-break-inside":"auto avoid",
}
for side in ("top","right","bottom","left"):
    KEYWORDS["border-"+side+"-style"] = "none hidden dotted dashed solid double groove ridge inset outset"
for alias, prop in [("-epub-hyphens","hyphens"),("-epub-writing-mode","writing-mode"),("-epub-text-combine","text-combine-upright")]:
    KEYWORDS[alias] = KEYWORDS[prop]
KEYWORDS.update({"text-emphasis-position":"over under left right", "text-decoration-line":"none underline overline line-through",
                 "text-decoration-style":"solid double dotted dashed wavy", "text-emphasis-style":"none filled open dot circle double-circle triangle sesame",
                 "font-feature-settings":"normal"})
KEYWORDS["font-variant-caps"]+=" titling-caps"
KEYWORDS["text-align"]+=" match-parent justify-all"
KEYWORDS["ruby-position"]+=" alternate"
KEYWORDS["-epub-text-combine"]="none all horizontal"
FEATURES=set("kern liga clig dlig hlig rlig calt smcp c2sc pcap c2pc unic titl case onum lnum pnum tnum frac afrc ordn zero sups subs vert vrt2 ruby locl mark mkmk swsh cswh hist salt aalt ccmp nalt rand halt vhal vpal vkrn".split()) | {f"ss{i:02}" for i in range(1,21)} | {f"cv{i:02}" for i in range(1,100)}
LENGTHS = {"font-size","letter-spacing","word-spacing","text-indent","width","min-width","max-width","height","border-spacing"}
COLORS = {"color","background-color","text-emphasis-color"}
for side in ("top","bottom","left","right"):
    LENGTHS.update(("margin-"+side,"padding-"+side,"border-"+side+"-width"))
    COLORS.add("border-"+side+"-color")


def number(n):
    return f"{n:.4f}".rstrip("0").rstrip(".") if n else "0"


def tokens(value):
    return [x for x in (tinycss2.parse_component_value_list(value) if isinstance(value,str) else value) if x.type not in ("whitespace","comment")]


def length(t):
    if t.type == "number" and t.value == 0:
        return 0,"px"
    if t.type == "percentage":
        return t.value,"%"
    if t.type == "dimension" and t.lower_unit in ("em","rem","ex","px","pt"):
        return t.value,t.lower_unit
    return None


def color(t):
    if t.type not in ("ident","hash","function") or t.type == "function" and t.lower_name not in ("rgb","hsl"):
        return None
    if t.type=="hash" and len(t.value) not in (3,6): return None
    if t.type=="function":
        args=tokens(t.arguments)
        if any(a.type=="literal" and a.value=="/" for a in args): return None
        if len(args) not in (3,5): return None
        if len(args)==5 and not all(args[i].type=="literal" and args[i].value=="," for i in (1,3)): return None
    rgba = parse_color(t)
    if rgba is None and t.type == "function":
        args = tokens(t.arguments)
        if len(args)==3 and all(a.type in ("number","percentage") for a in args):
            rgba = parse_color(tinycss2.parse_component_value_list(t.lower_name+"("+",".join(tinycss2.serialize([a]) for a in args)+")")[0])
    if not rgba or isinstance(rgba,str) or rgba.alpha != 1:
        return None
    return "#" + "".join(f"{round(max(0,min(1,x))*255):02x}" for x in rgba[:3])


def valid_declaration(prop,val):
    """Validate independently at the IR boundary. Return the canonical CSS string."""
    ts = tokens(val)
    if not ts or len(ts)>40:
        return None
    if prop=="font-feature-settings" and ts[0].type=="string":
        settings={}; i=0
        while i<len(ts):
            t=ts[i]
            if t.type!="string" or t.value not in FEATURES: return None
            i+=1; value=1
            if i<len(ts) and ts[i].type!="literal":
                v=ts[i]; i+=1
                if v.type=="ident" and v.lower_value in ("on","off"): value=int(v.lower_value=="on")
                elif v.type=="number" and v.is_integer and 0<=v.int_value<=99: value=v.int_value
                else: return None
            settings[t.value]=value
            if i<len(ts):
                if ts[i].type!="literal" or ts[i].value!="," or i+1==len(ts): return None
                i+=1
        return ", ".join('"'+k+'" '+str(v) for k,v in sorted(settings.items()))
    if prop in ("text-decoration","text-decoration-line","text-emphasis-style","text-emphasis-position") and len(ts)>1:
        terms=[t.lower_value for t in ts if t.type=="ident"]
        if len(terms)!=len(ts) or len(set(terms))!=len(terms) or "none" in terms: return None
        allowed=KEYWORDS[prop].split()
        if all(v in allowed for v in terms):
            if prop=="text-emphasis-style" and (len(terms)!=2 or len(set(terms)&{"open","filled"})!=1): return None
            if prop=="text-emphasis-position" and (len(terms)!=2 or len(set(terms)&{"over","under"})!=1): return None
            return " ".join(v for v in allowed if v in terms)
        return None
    if prop=="border-spacing" and len(ts)==2:
        parts=[valid_declaration(prop,[v]) for v in ts]
        return " ".join(parts) if all(parts) else None
    if prop == "font-family":
        groups = [[]]
        for t in ts:
            if t.type in ("ident","string"):
                groups[-1].append(t.value.lower())
            elif t.type == "literal" and t.value == ",":
                groups.append([])
            else:
                return None
        names = [" ".join(g) for g in groups]
        for generic in names:
            if generic in ("serif","sans-serif","monospace"):
                return generic
        for n in names:
            if n in ("courier","courier new","consolas","menlo"): return "monospace"
            if n in ("helvetica","arial","myriad","open sans"): return "sans-serif"
        return "serif"
    if len(ts) != 1:
        return None
    t = ts[0]
    keyword = t.lower_value if t.type == "ident" else str(t.int_value) if t.type == "number" and t.is_integer else ""
    if prop == "position" and keyword == "absolute": return keyword
    if prop == "z-index" and t.type=="number" and t.is_integer and 0<=t.int_value<=10: return str(t.int_value)
    if prop in ("left","top"):
        sized=length(t)
        if sized and sized[1]=="px" and 0<=sized[0]<=10000: return number(sized[0])+"px"
        return None
    if prop=="font-weight" and t.type=="number" and t.is_integer and 1<=t.int_value<=1000:
        return "700" if t.int_value>=600 else "400"
    if prop=="font-style" and keyword=="oblique": return "italic"
    if prop in KEYWORDS and keyword in KEYWORDS[prop].split():
        return keyword
    if prop in COLORS:
        if prop=="background-color" and keyword=="transparent": return keyword
        return color(t)
    if prop in ("orphans","widows") and t.type == "number" and t.is_integer and 1<=t.value<=10:
        return str(t.int_value)
    if prop == "line-height":
        lh=numeric([t],0,relative=16) if t.type!="number" else t.value*16
        return number(lh/16) if 16<=lh<=48 else None
    if prop not in LENGTHS:
        return None
    if prop in ("word-spacing","letter-spacing") and keyword=="normal": return keyword
    if prop.endswith("-width") and prop.startswith("border-") and keyword in ("thin","medium","thick"):
        return {"thin":"1px","medium":"3px","thick":"5px"}[keyword]
    if keyword == "auto" and (prop in ("width","height") or prop.startswith("margin-")):
        return keyword
    if prop == "font-size" and keyword in ("xx-small","x-small","small","medium","large","x-large","xx-large"):
        return number({"xx-small":.6,"x-small":.75,"small":.875,"medium":1,"large":1.25,"x-large":1.5,"xx-large":2}[keyword])+"em"
    sized = length(t)
    if not sized:
        return None
    n,unit = sized
    if not math.isfinite(n):
        return None
    em = n*{"em":1,"rem":1,"ex":.5,"%":.01,"px":1/16,"pt":1/12}[unit]
    if prop == "font-size":
        return number(max(.5,min(4,em)))+("rem" if unit=="rem" else "em")
    if em < (-5 if prop.startswith("margin-") or prop in ("text-indent","word-spacing","letter-spacing") else 0) or abs(n)>{"em":150,"rem":150,"ex":300,"%":100,"px":3200,"pt":2400}[unit]:
        return None
    return number(n)+unit


def declarations(raw):
    for d in tinycss2.parse_declaration_list(raw,skip_comments=True,skip_whitespace=True):
        if d.type != "declaration":
            continue
        prop, vals = d.lower_name, tokens(d.value)
        if prop in ("text-emphasis","-epub-text-emphasis"):
            shapes=[]; shade=None
            for val in vals:
                if (v:=color(val)): shade=v
                else: shapes.append(val)
            if shapes: yield "text-emphasis-style",shapes,d.important
            if shade: yield "text-emphasis-color",tokens(shade),d.important
            continue
        if prop in ("border","border-top","border-right","border-bottom","border-left") and 1<=len(vals)<=3:
            sides=("top","right","bottom","left") if prop=="border" else (prop.split("-")[1],)
            parts={}
            for val in vals:
                part=next((part for part in ("style","width","color") if valid_declaration("border-top-"+part,[val]) is not None),None)
                if not part or part in parts: break
                parts[part]=[val]
            else:
                for side in sides:
                    for part,value in parts.items(): yield "border-"+side+"-"+part,value,d.important
            continue
        if prop in ("padding","margin","border-style","border-width","border-color") and 1 <= len(vals) <= 4:
            four = (vals[0],vals[1%len(vals)],vals[2] if len(vals)>2 else vals[0],vals[3] if len(vals)>3 else vals[1%len(vals)])
            for side,v in zip(("top","right","bottom","left"),four):
                name = (prop+"-"+side) if "-" not in prop else ("border-"+side+"-"+prop.split("-")[1])
                yield name,[v],d.important
        else:
            yield prop,vals,d.important


def media(prelude):
    value = tinycss2.serialize(prelude).strip().lower()
    for alternative in value.split(","):
        bits = [v.strip() for v in re.split(r"\s+and\s+",alternative)]
        passes = True
        for v in bits:
            if v in ("all","screen","only screen","amzn-kf8","(color)","(orientation: portrait)"):
                continue
            m = re.fullmatch(r"\((min|max)-(width|height):\s*(\d{1,4})px\)",v)
            if not m or (m[1]=="min" and int(m[3]) > {"width":600,"height":800}[m[2]]) or (m[1]=="max" and int(m[3]) < {"width":600,"height":800}[m[2]]):
                passes=False
                break
        if passes:
            return True
    return False


def stylesheet(matcher, sheet, audit):
    try:
        from .package import BASE_CSS
        base = BASE_CSS.decode() if isinstance(BASE_CSS,bytes) else BASE_CSS
        prefix, sep, rest = sheet.partition(base)
        fixed_font = (r"(?:@font-face \{ font-family: F[1-9][0-9]*; src: url\(\.\./f/f[0-9]{2,}\.ttf\); \}\n)+"
                      r"body \{ font-family: (?:F[1-9][0-9]*, )+serif; \}\n")
        if sep and (not prefix or re.fullmatch(fixed_font,prefix)):
            sheet = rest
    except ImportError:
        pass
    rules = list(reversed(tinycss2.parse_stylesheet(sheet,skip_comments=True,skip_whitespace=True)))
    count = 0
    while rules:
        r = rules.pop()
        count += 1
        if count > 5000:
            raise Reject("LIMIT_EXCEEDED")
        if r.type=="at-rule":
            if r.lower_at_keyword=="import": record(audit,"CSS_IMPORT_DROPPED")
            if r.lower_at_keyword=="media" and r.content and media(r.prelude):
                rules.extend(reversed(tinycss2.parse_rule_list(r.content,skip_comments=True,skip_whitespace=True)))
            continue
        if r.type!="qualified-rule":
            continue
        if len(r.prelude)>120 or len(tinycss2.serialize(r.prelude))>1024:
            record(audit,"CSS_SELECTOR_DROPPED")
            continue
        ds = list(declarations(r.content))
        try:
            for sel in cssselect2.compile_selector_list(r.prelude):
                if sel.pseudo_element in (None,"first-letter","first-line"):
                    matcher.add_selector(sel,ds)
                else:
                    record(audit,"CSS_PSEUDO_DROPPED")
        except (cssselect2.SelectorError, ValueError, SyntaxError, TypeError, RecursionError):
            record(audit,"CSS_SELECTOR_DROPPED")


def numeric(vals, default, *, relative=16):
    if len(vals)!=1: return default
    t = vals[0]
    if t.type == "number": return t.value
    if not (s := length(t)): return default
    n,u = s
    return n*{"em":relative,"rem":16,"ex":relative/2,"%":relative/100,"px":1,"pt":4/3}[u]


def clipped(values):
    # Legacy rect(top,right,bottom,left), plus frequent inset/circle clips.
    # Unimplemented complex clips are conservatively treated as concealed.
    if not values: return False
    if len(values)==1 and values[0].type=="ident" and values[0].lower_value in ("auto","none"): return False
    if len(values)!=1 or values[0].type!="function": return True
    f=values[0]; args=[t for t in tokens(f.arguments) if not(t.type=="literal" and t.value==",")]
    if f.lower_name=="rect" and len(args)==4:
        dims=[numeric([t],None) for t in args]
        return (dims[1] is not None and dims[3] is not None and dims[1]<=dims[3]
                or dims[2] is not None and dims[0] is not None and dims[2]<=dims[0])
    if f.lower_name=="circle" and args: return numeric([args[0]],0)<=0
    if f.lower_name=="inset" and 1<=len(args)<=4:
        n=[numeric([t],1,relative=100) for t in args]
        if all(t.type=="percentage" for t in args):
            edges=(n[0],n[1%len(n)],n[2] if len(n)>2 else n[0],n[3] if len(n)>3 else n[1%len(n)])
            return edges[0]+edges[2]>=100 or edges[1]+edges[3]>=100
        if all(x==0 for x in n): return False
    return True


def luminance(s):
    rgb = [int(s[i:i+2],16)/255 for i in (1,3,5)]
    return sum(v*w for v,w in zip([x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in rgb],(.2126,.7152,.0722)))


def dropped_declaration(audit,prop):
    record(audit,"CSS_DECLARATION_DROPPED")
    counts=audit.setdefault("css_drop_counts",{})
    name=prop[:256]
    if name not in counts and len(counts)>=512: name="other"
    counts[name]=counts.get(name,0)+1

def computed(root,sheets,audit,viewport=None):
    matcher = cssselect2.Matcher()
    for s in sheets:
        stylesheet(matcher,s,audit)
    result, states, families = {}, {}, {}
    for w in cssselect2.ElementWrapper.from_html_root(root).iter_subtree():
        el = w.etree_element
        wins = {}
        matches = matcher.match(w)
        inline = el.get("style","")
        if inline:
            matches.append(((100000,0,0),100000,None,list(declarations(inline))))
        pseudo_wins = {"first-letter": {}, "first-line": {}}
        for specificity,order,pseudo,ds in matches:
            destination = pseudo_wins[pseudo] if pseudo else wins
            for prop, vals, imp in ds:
                rank = (imp,specificity,order)
                if prop not in destination or rank >= destination[prop][0]:
                    destination[prop] = (rank,vals)
        inherited = ("#000000","#ffffff",16,False)
        symbol=families.get(w.parent.etree_element if w.parent is not None else None,"")
        fg,bg,size,was_hidden = states.get(w.parent.etree_element if w.parent is not None else None, inherited)
        v = {p:vv for p,(_,vv) in wins.items()}
        family_tokens=v.get("font-family") or (tokens(el.get("face","")) if local(el)=="font" else [])
        if family_tokens:
            names=[]
            for tok in family_tokens:
                if tok.type=="literal" and tok.value==",": break
                if tok.type in ("ident","string"): names.append(tok.value.lower())
            symbol=" ".join(names).replace("zapfdingbats","zapf dingbats")
            if len(symbol)>128: symbol=""
        families[el]=symbol
        safe = {}
        for p,vals in v.items():
            if p in ("position","left","top","right","bottom","z-index","transform") and not viewport:
                dropped_declaration(audit,p)
                continue
            if viewport and p in ("position","top","left","z-index","right","bottom","transform"):
                if not (canon:=valid_declaration(p,vals)):
                    record(audit,"FXL_COMPLEX_LAYOUT")
                    continue
                if p in ("top","left"): canon=number(min(float(canon[:-2]),viewport[1 if p=="top" else 0]))+"px"
                safe[p]=canon
                continue
            if (canon:=valid_declaration(p,vals)) is not None:
                if p not in ("width","height","min-width","max-width") or local(el) in ("td","th","img") or viewport:
                    safe[p]=canon
            else: dropped_declaration(audit,p)
        fg = safe.get("color",fg)
        if safe.get("background-color") not in (None,"transparent"): bg=safe["background-color"]
        size = numeric(v.get("font-size",[]),size,relative=size)
        if "font-size" in safe:
            if len(v["font-size"])==1 and v["font-size"][0].type=="ident":
                size=16*float(safe["font-size"][:-2])
            safe["font-size"]=number(max(.5,min(4,size/16)))+"rem"
        def ident(p):
            vals = v.get(p,[])
            return vals[0].lower_value if len(vals)==1 and vals[0].type=="ident" else ""
        low = (max(luminance(fg),luminance(bg))+.05)/(min(luminance(fg),luminance(bg))+.05) < 1.5
        invisible_color = False
        for t in v.get("color",[]):
            if t.type == "ident" and t.lower_value=="transparent": invisible_color=True
            if t.type=="hash" and len(t.value) in (4,8):
                try: invisible_color = int(t.value[-(len(t.value)//4):],16) <= (1 if len(t.value)==4 else 25)
                except ValueError: pass
            if t.type=="function" and t.lower_name in ("rgba","hsla","rgb","hsl"):
                args=tokens(t.arguments)
                has_alpha = t.lower_name in ("rgba","hsla") or any(a.type=="literal" and a.value=="/" for a in args)
                if has_alpha and args and numeric([args[-1]],1,relative=1)<.1: invisible_color=True
        hidden = (was_hidden or low or invisible_color or "hidden" in el.attrib or ident("display")=="none"
                  or ident("visibility") in ("collapse","hidden") or numeric(v.get("opacity",[]),1,relative=1)<.1
                  or size<4 or any(numeric(v.get(p,[]),0)<-1600 for p in ("text-indent","margin-left","margin-right","margin-top"))
                  or (clipped(v.get("clip-path",[])) or clipped(v.get("clip",[]))) or ident("overflow")=="hidden" and any(numeric(v.get(p,[]),1)==0 for p in ("width","height","max-height")))
        if low and not was_hidden: record(audit,"LOW_CONTRAST_HIDDEN_TEXT")
        for pseudo,declarations_for_pseudo in pseudo_wins.items():
            for prop,(_,values) in declarations_for_pseudo.items():
                if prop in ("position","left","top","z-index"): continue
                canonical=valid_declaration(prop,values)
                if canonical is not None: safe[pseudo+"/"+prop]=canonical
        states[el]=(fg,bg,size,hidden)
        result[el]=(safe,hidden,symbol)
    return result

def font_faces(sheet,base,ctx):
    """Only consider local manifest font entries for isolated glyph rendering."""
    out={}
    if "@font-face" not in sheet.casefold(): return out
    for r in tinycss2.parse_stylesheet(sheet,skip_comments=True,skip_whitespace=True):
        if r.type!="at-rule" or r.lower_at_keyword!="font-face" or not r.content: continue
        ds={k:v for k,v,_ in declarations(r.content)}
        family=" ".join(t.value for t in ds.get("font-family",[]) if t.type in ("string","ident")).lower()
        if not family or len(family)>128: continue
        for t in ds.get("src",[]):
            ref=""
            if t.type=="url": ref=t.value
            elif t.type=="function" and t.lower_name=="url":
                args=tokens(t.arguments)
                if len(args)==1 and args[0].type=="string": ref=args[0].value
            target=ctx.resolve(base,ref)
            if not target or target[1] or target[0] not in ctx.items: continue
            raw=ctx.entries.get(target[0],b"")
            if 0<len(raw)<=16*1024**2 and raw.startswith((b"OTTO",b"\0\1\0\0",b"ttcf",b"wOFF",b"wOF2")):
                out[family.replace("zapfdingbats","zapf dingbats")]=target[0]
                break
    return out
