"""Read-only, local WeChat desktop evidence. No GUI input or network access.

Recognizers use actual window pixels; absence, OCR discord, ambiguous identity,
unexpected layout, or unsupported bubble theme results in None/empty list.
"""
import hashlib,re,unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from difflib import SequenceMatcher
from PIL import Image,ImageOps
import screen_local as screen

BASE=(1265,789)
CJK=r"\u3400-\u9fff"
SECTIONS={"联系人","聊天记录","群聊","公众号","小程序","文件","网页","网络搜索","网络查找微信号","更多"}
def normalize(text):
    # WinRT splits Chinese glyphs with spaces; don't remove punctuation,
    # ASCII word spaces, a stray caret/backslash, or change case of names.
    s=unicodedata.normalize("NFKC",str(text or "")).strip()
    s=re.sub(r"(?<=["+CJK+r"])\s+(?=["+CJK+r"：，。！？、；（）()])","",s)
    s=re.sub(r"(?<=[(（])\s+|\s+(?=[)）])","",s)
    # NFKC turns Chinese punctuation into ASCII punctuation. WinRT's visual
    # line output may insert spaces on either side; preserve every actual
    # punctuation character while removing only CJK-adjacent OCR spacing.
    s=re.sub(r"(?<=["+CJK+r"])\s+(?=[,.!?;:])|(?<=[,.!?;:])\s+(?=["+CJK+r"])","",s)
    s=re.sub(r"(?<=["+CJK+r"])\s+(?=[(（])|(?<=[)）])\s+(?=["+CJK+r"])","",s)
    return s

def _valid(frame,box):
    try:l,t,r,b=map(int,box)
    except (TypeError,ValueError):return False
    return 0<=l<r<=frame.width and 0<=t<b<=frame.height and 700<=r-l<=2200 and 500<=b-t<=1500

def _region(box,rel):
    l,t,r,b=box;w=r-l;h=b-t
    a,c,d,e=rel
    return (max(l,round(l+a*w/BASE[0])),max(t,round(t+c*h/BASE[1])),
            min(r,round(l+d*w/BASE[0])),min(b,round(t+e*h/BASE[1])))

def _rect(r):
    return isinstance(r,(list,tuple)) and len(r)==4 and all(type(x) in (int,float) for x in r) and r[0]<r[2] and r[1]<r[3]

def _area(r):return max(0,r[2]-r[0])*max(0,r[3]-r[1])
def _overlap(a,b):
    return max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
def _center(r):return ((r[0]+r[2])//2,(r[1]+r[3])//2)
def _same(a,b):
    if not _rect(a) or not _rect(b):return False
    x,y=_center(a);u,v=_center(b)
    return _overlap(a,b)>=.50*min(_area(a),_area(b)) and abs(x-u)<=max(10,min(a[2]-a[0],b[2]-b[0])*.35) and abs(y-v)<=max(7,min(a[3]-a[1],b[3]-b[1]))
def _union(rows):
    return (min(r["rect"][0] for r in rows),min(r["rect"][1] for r in rows),max(r["rect"][2] for r in rows),max(r["rect"][3] for r in rows))

def _read(frame,rect,scale=3,contrast=False):
    if not _rect(rect):return None
    l,t,r,b=map(int,rect)
    if not (0<=l<r<=frame.width and 0<=t<b<=frame.height):return None
    patch=frame.crop((l,t,r,b)).convert("RGB")
    if contrast:patch=ImageOps.autocontrast(patch.convert("L")).convert("RGB")
    scale=min(scale,3500/max(patch.size))
    if scale>1:patch=patch.resize((round(patch.width*scale),round(patch.height*scale)),Image.Resampling.LANCZOS)
    sx=patch.width/(r-l);sy=patch.height/(b-t)
    try:data=screen.probe(0,patch)
    except Exception:return None
    if not isinstance(data,dict) or any("OCR" in str(e).upper() for e in data.get("errors",[])):return None
    if not isinstance(data.get("ocr"),list):return None
    rows=[]
    for item in data.get("ocr",[]):
        q=item.get("rect");text=normalize(item.get("text",""))
        if not text or not _rect(q):continue
        target=(round(l+q[0]/sx),round(t+q[1]/sy),round(l+q[2]/sx),round(t+q[3]/sy))
        if _rect(target) and l<=target[0]<target[2]<=r and t<=target[1]<target[3]<=b:
            rows.append(dict(text=text,rect=target,role=item.get("role",""),line_id=item.get("line_id")))
    return _lines(rows)

def _lines(rows):
    groups={};others=[]
    for item in rows:
        key=item.get("line_id")
        if type(key) is int:groups.setdefault(key,[]).append(item)
        elif item.get("role") in ("word","line","region"):others.append(item)
    out=[]
    for items in groups.values():
        lines=[x for x in items if x.get("role") in ("line","region")]
        if len(lines)==1:out.append(lines[0]);continue
        words=sorted((x for x in items if x.get("role")=="word"),key=lambda z:z["rect"][0])
        if words:
            value=normalize(" ".join(x["text"] for x in words))
            out.append(dict(text=value,rect=_union(words),role="line"))
    # Some providers omit line_id. Keep actual complete lines but don't
    # assemble arbitrary neighboring text across different columns.
    for row in others:
        if row.get("role")=="word" and any(x.get("role") in ("line","region") and row["text"] in x["text"] and _overlap(row["rect"],x["rect"])>=.6*_area(row["rect"]) for x in others):continue
        out.append(row)
    unique=[]
    for row in sorted(out,key=lambda x:(x["rect"][1],x["rect"][0])):
        if not any(row["text"]==x["text"] and _same(row["rect"],x["rect"]) for x in unique):unique.append(row)
    return unique

def _dual(frame,rect,variants=((3,False),(2,True))):
    # Separate local OCR reads from the same confirmed frame, bounded to two.
    # Caller must still obtain an independent later frame before acting.
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(lambda v:_read(frame,rect,*v),variants))

def _unique_pair(reads,predicate):
    if len(reads)!=2 or any(rows is None for rows in reads):return None
    hits=[[r for r in rows if predicate(r)] for rows in reads]
    if any(len(h)!=1 for h in hits):return None
    a,b=hits[0][0],hits[1][0]
    if a["text"]!=b["text"] or not _same(a["rect"],b["rect"]):return None
    return dict(text=a["text"],rect=tuple(a["rect"]),ocr_verified=True)

def _title_matches(value,expected):
    val,exp=normalize(value),normalize(expected)
    if not val or not exp:return False
    if val==exp:return True
    if "(" in exp or ")" in exp:return False
    # Exact requested name followed by a single explicit parenthetical alias.
    # Don't accept a substring, extra words, phone/ID, or prefix match.
    return bool(re.fullmatch(re.escape(exp)+r"\s*\([^()\r\n]{1,80}\)",val))

def observe_search_placeholder(frame,box):
    if not _valid(frame,box):return None
    crop=_region(box,(92,22,395,88))
    reads=_dual(frame,crop,((2,True),(3,True)))
    result=_unique_pair(reads,lambda r:r["text"]=="搜索")
    if result:
        l,t,r,b=result["rect"];cy=(t+b)//2
        patch=frame.crop((r+10,cy-5,r+38,cy+6)).convert("L");hist=patch.histogram()
        result["field_bg"]=hist.index(max(hist))
        return result
    # Some WeChat themes lose the placeholder after contrast transformation.
    # Fall back to two original-pixel magnifications only when contrast saw
    # no contradictory text, never when it read a different label.
    if all(rows==[] for rows in reads):
        return _unique_pair(_dual(frame,crop,((2,False),(3,False))),lambda r:r["text"]=="搜索")
    return None

def _clear_cross(frame,region):
    """Find one real compact X-like dark component in the search field."""
    gray=frame.crop(region).convert("L");w,h=gray.size
    if w<12 or h<10:return None
    pix=gray.load();hist=gray.histogram();bg=hist.index(max(hist))
    if bg<210:return None
    mask={(x,y) for y in range(h) for x in range(w) if pix[x,y]<bg-16}
    found=[]
    while mask:
        p=mask.pop();stack=[p];component=[p]
        while stack:
            x,y=stack.pop()
            for q in ((x-1,y),(x+1,y),(x,y-1),(x,y+1),(x-1,y-1),(x+1,y-1),(x-1,y+1),(x+1,y+1)):
                if q in mask:mask.remove(q);stack.append(q);component.append(q)
        x0=min(x for x,y in component);x1=max(x for x,y in component)+1
        y0=min(y for x,y in component);y1=max(y for x,y in component)+1
        rw,rh=x1-x0,y1-y0
        if not (4<=rw<=24 and 4<=rh<=24 and .55<=rw/rh<=1.8):continue
        # Both diagonal arms must pass through the real component, not an
        # arbitrary point or merely a vertical border.
        norm=[((x-x0)/max(1,rw-1),(y-y0)/max(1,rh-1)) for x,y in component]
        diag1=[(x,y) for x,y in norm if abs(x-y)<=.28]
        diag2=[(x,y) for x,y in norm if abs(x+y-1)<=.28]
        bare=(len(diag1)>=max(3,rw*.55) and len(diag2)>=max(3,rw*.55)
              and all(any(x<.35 for x,y in d) and any(x>.65 for x,y in d) for d in (diag1,diag2)))
        # WeChat commonly draws the clear control as a gray circular disk
        # with a lighter X cut into it. Inspect actual inner contrast, excluding
        # the bright outer corners: a plain disk is NOT enough.
        circular=False
        if 6<=rw<=22 and 6<=rh<=22 and .72<=rw/rh<=1.4 and .25<=len(component)/(rw*rh)<=.88:
            disk=median(pix[x,y] for x,y in component)
            inner=[]
            for yy in range(y0,y1):
                for xx in range(x0,x1):
                    u=(xx-x0)/max(1,rw-1);v=(yy-y0)/max(1,rh-1)
                    if .16<=u<=.84 and .16<=v<=.84 and pix[xx,yy]>=disk+12:inner.append((u,v))
            d1=[(u,v) for u,v in inner if abs(u-v)<=.29]
            d2=[(u,v) for u,v in inner if abs(u+v-1)<=.29]
            circular=all(len(q)>=3 and any(u<.43 for u,v in q) and any(u>.57 for u,v in q) for q in (d1,d2))
        # A dense plain circular component could satisfy loose diagonal
        # counts; require actual interior X contrast for disk-like shapes.
        disk_like=.75<=rw/rh<=1.35 and len(component)/(rw*rh)>.48
        if not (circular or bare and not disk_like):continue
        found.append((region[0]+x0,region[1]+y0,region[0]+x1,region[1]+y1))
    return found[0] if len(found)==1 else None


def observe_search_active(frame,box,placeholder):
    if not _valid(frame,box) or not placeholder or placeholder.get("text")!="搜索" or not placeholder.get("ocr_verified") or not _rect(placeholder.get("rect")):return None
    crop=_region(box,(92,22,395,88));p=placeholder["rect"];cy=_center(p)[1]
    if _overlap(p,crop)<.8*_area(p):return None
    # Actual Windows WeChat also exposes a real blinking text caret in the
    # now-empty field. When a freshly verified placeholder anchored the click,
    # a thin foreground caret plus an independently blank center is stronger
    # focus evidence than a theme-dependent circular clear icon detector.
    middle=(p[0]-8,max(crop[1],cy-17),min(crop[2]-100,p[0]+140),min(crop[3],cy+18))
    if _rect(middle):
        caret=_caret_geometry(frame,(middle[0],middle[1],min(middle[2],p[2]+35),middle[3]))
        inside=(middle[0],max(middle[1],cy-10),middle[2],min(middle[3],cy+11))
        if _rect(inside) and _blank_pixels(frame,inside,caret):
            gray=frame.crop(inside).convert("L");hist=gray.histogram();bg=hist.index(max(hist))
            prior=placeholder.get("field_bg")
            transitioned=isinstance(prior,int) and prior<240 and bg>=235 and bg-prior>=12
            if caret or transitioned:
                reads=_dual(frame,inside,((2,False),(3,True)))
                if all(rows is not None and all(caret and row["text"] in ("|","丨","l","I",chr(92)) and _overlap(row["rect"],caret)>=.20*min(_area(row["rect"]),_area(caret)) for row in rows) for rows in reads):
                    return dict(rect=crop,empty=True,ocr_verified=True,caret_rect=caret)
    # The actual initial placeholder anchors the row; look for a real X in
    # the right part of that same field, not fixed model/pixel guesses.
    xregion=(max(p[2]+35,crop[0]+int((crop[2]-crop[0])*.50)),max(crop[1],cy-13),crop[2]-3,min(crop[3],cy+14))
    if not _rect(xregion):return None
    clear=_clear_cross(frame,xregion)
    if clear is None:return None
    middle=(p[0]-4,max(crop[1],cy-10),clear[0]-8,min(crop[3],cy+11))
    if not _rect(middle) or middle[2]-middle[0]<25:return None
    gray=frame.crop(middle).convert("L");hist=gray.histogram();bg=hist.index(max(hist))
    # Focused field observed as white, not the earlier gray placeholder.
    if bg<225:return None
    caret=_caret_geometry(frame,middle)
    if not _blank_pixels(frame,middle,caret):return None
    reads=_dual(frame,crop,((2,False),(3,True)))
    for rows in reads:
        if rows is None:return None
        for row in rows:
            if row["text"] in ("X","x","×","✕") and _overlap(row["rect"],clear)>=.25*min(_area(row["rect"]),_area(clear)):continue
            if caret and row["text"] in ("|","丨","l","I") and _overlap(row["rect"],caret)>=.3*min(_area(row["rect"]),_area(caret)):continue
            return None
    return dict(rect=crop,clear_rect=clear,empty=True,ocr_verified=True,caret_rect=caret)


def observe_query(frame,box,expected):
    if not _valid(frame,box) or not normalize(expected):return None
    crop=_region(box,(89,18,405,90))
    return _unique_pair(_dual(frame,crop,((3,False),(2,True))),lambda r:r["text"]==normalize(expected))


def conversation_list(frame,box,rows):
    """A search field above multiple timestamped conversations in the native chat sidebar."""
    if not _valid(frame,box):return False
    left,top,right,bottom=_region(box,(65,84,426,775))
    stamps=[]
    for row in rows:
        l,t,r,b=row["rect"]
        if not (left<=l<r<=right and top<=t<b<=bottom):continue
        label=normalize(row.get("text","")).replace(" ","")
        if re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d|昨天|前天|星期[一二三四五六日天]|\d{1,2}[月/]\d{1,2}日?",label):
            if all(abs(t-y)>15 for y in stamps):stamps.append(t)
    return len(stamps)>=2 and bool(observe_search_placeholder(frame,box))

def _result_name(value,expected):
    value,expected=normalize(value),normalize(expected)
    if _title_matches(value,expected):return "full"
    # Only a search result may show a literal name followed by a visibly
    # truncated opening parenthesis. Never apply this rule to chat headers.
    if expected and "(" not in expected and ")" not in expected and re.fullmatch(re.escape(expected)+r"\s*\([^()\r\n]{1,80}",value):
        return "truncated"
    return None


def _contact_section(rows):
    if rows is None:return None
    sections=[r for r in rows if r["text"]=="联系人"]
    if len(sections)!=1:return None
    section=sections[0];sy=section["rect"][3]
    boundaries=[r for r in rows if r["text"] in SECTIONS-{"联系人"} and r["rect"][1]>sy]
    if not boundaries:return None
    return section,min(r["rect"][1] for r in boundaries)


def _same_contact_row(a,b):
    # A truncated alias can legitimately have different OCR right edges;
    # require the exact primary text separately and actual left/baseline
    # agreement, not identical suffix box width or a guessed row coordinate.
    if _same(a,b):return True
    if not _rect(a) or not _rect(b):return False
    ay=_center(a)[1];by=_center(b)[1]
    yover=max(0,min(a[3],b[3])-max(a[1],b[1]))
    return abs(a[0]-b[0])<=10 and abs(ay-by)<=7 and yover>=.6*min(a[3]-a[1],b[3]-b[1]) and _overlap(a,b)>=.35*min(_area(a),_area(b))


def _contact_hit(rows,expected,section,bottom):
    if rows is None:return None
    sy=section["rect"][3]
    hits=[r for r in rows if sy<r["rect"][1]<r["rect"][3]<bottom and _result_name(r["text"],expected)]
    return hits[0] if len(hits)==1 else None


def closest_contact(rows,expected,section,bottom):
    if not rows:return None
    wanted=normalize(expected).casefold()
    ranked=[]
    for row in rows:
        if not section["rect"][3]<row["rect"][1]<row["rect"][3]<bottom:continue
        name=normalize(row["text"]).casefold()
        if not name or name in SECTIONS:continue
        score=SequenceMatcher(None,wanted,name,autojunk=False).ratio()
        ranked.append((score,row))
    ranked.sort(key=lambda pair:pair[0],reverse=True)
    if not ranked or ranked[0][0]<.70 or (len(ranked)>1 and ranked[0][0]-ranked[1][0]<.12):
        return None
    return ranked[0][1]


def observe_closest_contact(frame,box,expected):
    if not _valid(frame,box) or not normalize(expected):return None
    # Rank only rows inside the actual contacts section, excluding search
    # echoes, chat history and online suggestions.
    reads=_dual(frame,_region(box,(75,84,450,530)))
    winners=[]
    for rows in reads:
        section=_contact_section(rows)
        if section is None:return None
        row=closest_contact(rows,expected,*section)
        if row is None:return None
        winners.append(row)
    a,b=winners
    if not _same_contact_row(a["rect"],b["rect"]):return None
    return dict(rect=a["rect"],names=tuple(dict.fromkeys([a["text"],b["text"]])))


def observe_contact(frame,box,expected):
    if not _valid(frame,box) or not normalize(expected):return None
    # Read section labels in their own short crop, then read the actual
    # result row in a narrower 3x/2x crop. A long list image shrinks tiny
    # contact labels and frequently loses the primary/parenthetical text.
    bounds=_region(box,(75,84,450,330));context=_dual(frame,bounds,((3,False),(2,True)))
    sections=[_contact_section(rows) for rows in context]
    if any(s is None for s in sections):return None
    (sa,ba),(sb,bb)=sections
    if not _same(sa["rect"],sb["rect"]) or abs(ba-bb)>15:return None
    # A single-result-height contact section only: larger/multiple rows
    # cannot be assumed unique just because OCR happens to miss one.
    if min(ba-sa["rect"][3],bb-sb["rect"][3])<18 or max(ba-sa["rect"][3],bb-sb["rect"][3])>170*(box[3]-box[1])/BASE[1]:return None
    tight=_region(box,(85,22,367,235));reads=_dual(frame,tight,((3,False),(2,True)))
    a=_contact_hit(reads[0],expected,sa,ba);b=_contact_hit(reads[1],expected,sb,bb)
    if not a or not b or not _same_contact_row(a["rect"],b["rect"]):return None
    # The context crop may recognize fewer letters but must never show a
    # second distinct matching contact within the same section.
    for rows,section,bottom,hit in ((context[0],sa,ba,a),(context[1],sb,bb,b)):
        for row in rows:
            if section["rect"][3]<row["rect"][1]<row["rect"][3]<bottom and _result_name(row["text"],expected) and not _same_contact_row(row["rect"],hit["rect"]):return None
    ka,kb=_result_name(a["text"],expected),_result_name(b["text"],expected)
    if ka==kb=="full":
        if a["text"]!=b["text"]:return None
        title=a["text"]
    elif ka==kb=="truncated":
        # Only exact primary + explicit unclosed alias, same visible row.
        # The actual full title is unknown until two post-click header reads.
        title=None
    else:return None
    return dict(text=a["text"],full_title=title,primary_name=normalize(expected),truncated_alias=title is None,
                rect=tuple(a["rect"]),section_rect=tuple(sa["rect"]),section_bottom=ba,ocr_verified=True)

def observe_header(frame,box,expected=None):
    if not _valid(frame,box):return None
    crop=_region(box,(423,4,1125,82))
    predicate=lambda r:_title_matches(r["text"],expected) if expected is not None else bool(r["text"])
    primary=_dual(frame,crop,((3,False),(2,True)))
    result=_unique_pair(primary,predicate)
    if not result and all(rows is not None for rows in primary):
        # At different magnifications WinRT may produce vertically shifted
        # rectangles for identical text. Demand two more independent actual
        # reads with agreeing text and geometry; do not relax recipient identity.
        hits=[[r for r in rows if predicate(r)] for rows in primary]
        if all(len(h)==1 for h in hits) and hits[0][0]["text"]==hits[1][0]["text"]:
            exact=hits[0][0]["text"]
            result=_unique_pair(_dual(frame,crop,((2,False),(1.5,True))),
                                 lambda r:r["text"]==exact and predicate(r))
    if result:result["full_title"]=result["text"]
    return result

def observe_send(frame,box):
    if not _valid(frame,box):return None
    l,t,r,b=box;scale=(b-t)/BASE[1]
    crop=(r-int((r-l)*.25),b-round(105*scale),r,b)
    reads=_dual(frame,crop,((3,False),(3,True)))
    # Capitalization of the application's fixed keyboard shortcut is not
    # part of recipient or message identity. Normalize only this label.
    normalized=[None if rows is None else [dict(row,text="发送(s)") if row["text"].casefold()=="发送(s)" else row for row in rows] for rows in reads]
    return _unique_pair(normalized,lambda row:row["text"]=="发送(s)")

def _uniform(frame,rect,tolerance=12):
    if not _rect(rect):return False
    channels=frame.crop(tuple(map(int,rect))).convert("RGB").getextrema()
    return all(hi-lo<=tolerance for lo,hi in channels)

def composer_region(frame,box,header,send):
    if not _valid(frame,box) or not header or not send or not header.get("ocr_verified") or not send.get("ocr_verified"):return None
    if not _rect(header.get("rect")) or not _rect(send.get("rect")):return None
    l,t,r,b=box;hx,hy=header["rect"][0],header["rect"][1];sx,sy=_center(send["rect"])
    if not (l+.25*(r-l)<hx<l+.63*(r-l) and t<=hy<t+.15*(b-t) and l+.72*(r-l)<sx<r and b-.18*(b-t)<sy<b):return None
    scale=(b-t)/BASE[1]
    area=(max(l,round(hx-30*scale)),round(b-170*scale),round(r-170*scale),round(b-45*scale))
    caret=(area[0],area[1],min(area[2],round(hx+70*scale)),round(b-70*scale))
    px,py=round(hx+20*scale),round(sy-60*scale)
    if not _rect(area) or not _rect(caret) or not (area[0]+5<px<area[2]-5 and area[1]+5<py<area[3]-5):return None
    blank=(px-5,py-5,px+6,py+6)
    return dict(rect=area,caret_rect=caret,point=(px,py),uniform_patch=_uniform(frame,blank),anchor_header=tuple(header["rect"]),anchor_send=tuple(send["rect"]))

def _composer_valid(frame,box,composer):
    if not _valid(frame,box) or not composer or not _rect(composer.get("rect")):return False
    l,t,r,b=box;a,c,d,e=composer["rect"]
    return l<=a<d<=r and t<=c<e<=b

def _caret_geometry(frame,region):
    gray=frame.crop(region).convert("L");w,h=gray.size
    if w<5 or h<15:return None
    bg=gray.histogram().index(max(gray.histogram()));pixels=gray.load()
    if bg<100:return None  # light theme observed; do not infer dark theme caret
    found=[]
    for x in range(1,w-1):
        start=None
        for y in range(h+1):
            dark=y<h and pixels[x,y]<bg-40
            if dark and start is None:start=y
            elif not dark and start is not None:
                if 15<=y-start<=40:found.append((x,start,y))
                start=None
    if not found:return None
    groups=[]
    for x,y,b in found:
        cluster=next((g for g in groups if abs(x-g[-1][0])<=1 and abs(y-g[-1][1])<=2 and abs(b-g[-1][2])<=2),None)
        if cluster is None:groups.append([(x,y,b)])
        else:cluster.append((x,y,b))
    groups=[g for g in groups if len(g)<=3]
    if len(groups)!=1:return None
    g=groups[0];l,t,r,b=region
    rect=(l+min(q[0] for q in g),t+min(q[1] for q in g),l+max(q[0] for q in g)+1,t+max(q[2] for q in g))
    # The mark must have uniform background beside it, not be a glyph stem.
    x0,y0,x1,y1=rect
    left=(max(l,x0-4),y0,max(l,x0-1),y1);right=(min(r,x1+1),y0,min(r,x1+4),y1)
    if not _uniform(frame,left,16) or not _uniform(frame,right,16):return None
    return rect

def _blank_pixels(frame,area,caret=None):
    gray=frame.crop(area).convert("L");hist=gray.histogram();bg=hist.index(max(hist))
    if bg<100:return False
    pix=gray.load();w,h=gray.size;changed=0
    for y in range(h):
        for x in range(w):
            if caret and caret[0]-area[0]-1<=x<=caret[2]-area[0]+1 and caret[1]-area[1]-1<=y<=caret[3]-area[1]+1:continue
            if abs(pix[x,y]-bg)>24:changed+=1
    # Tiny antialias noise is allowed; actual typed text is not.
    return changed<=max(5,round(w*h*.00015))

def observe_empty(frame,box,composer):
    if not _composer_valid(frame,box,composer):return None
    area=tuple(composer["rect"]);caret_region=composer.get("caret_rect")
    caret=_caret_geometry(frame,tuple(caret_region)) if _rect(caret_region) else None
    if not _blank_pixels(frame,area,caret):return None
    for rows in _dual(frame,area,((2,False),(2,True))):
        if rows is None:return None
        # A caret by itself may be OCR'd as a vertical line. Only tolerate an
        # actual geometry-overlapping vertical caret, never other text.
        for row in rows:
            if not caret or row["text"] not in ("|","丨","l","I",chr(92)) or _overlap(row["rect"],caret)<.2*min(_area(row["rect"]),_area(caret)):return None
    return dict(rect=area,empty=True,caret_rect=caret)

def observe_caret(frame,box,composer):
    if not _composer_valid(frame,box,composer) or not _rect(composer.get("caret_rect")):return None
    caret=_caret_geometry(frame,tuple(composer["caret_rect"]))
    if caret is None:return None
    empty=observe_empty(frame,box,composer)
    return dict(rect=caret,empty=True,composer_rect=tuple(composer["rect"])) if empty else None

def _draft_text(rows,expected):
    if not rows:return None
    ordered=sorted(rows,key=lambda r:(r["rect"][1],r["rect"][0]))
    lines=[r["text"] for r in ordered]
    if "\n" in expected:value="\n".join(lines)
    elif re.search(r"["+CJK+r"]",expected):value="".join(lines)
    else:value=" ".join(lines)
    return normalize(value),_union(ordered)


def read_draft_line(frame,box,composer):
    """Read a single visible line at its native scale and a second scale."""
    if not _composer_valid(frame,box,composer):return None
    area=tuple(composer["rect"])
    reads=_dual(frame,area,((1,False),(1.5,False)))
    if any(rows is None or len(rows)!=1 for rows in reads):return None
    hit=_unique_pair(reads,lambda row:bool(row["text"]))
    if not hit or re.search(r"[亻氵讠扌忄犭纟礻衤钅]["+CJK+r"]|[丨|\\]$",hit["text"]):return None
    return hit

def _draft_without_caret(frame,area,right):
    """Mask only a real, thin 30+px vertical caret in a copy of the frame.
    Never drop OCR characters or modify the actual edit buffer.
    """
    l,t,r,b=area
    region=(max(l,right-16),t,min(r,right+12),b)
    if not _rect(region):return None
    im=frame.crop(region).convert("L");pix=im.load();w,h=im.size;mode=im.histogram().index(max(im.histogram()));candidates=[]
    for x in range(2,w-3):
        start=None
        for y in range(h+1):
            dark=y<h and pix[x,y]<mode-55
            if dark and start is None:start=y
            elif not dark and start is not None:
                if 28<=y-start<=48:
                    # Actual caret is a long, isolated one-pixel line; not
                    # a slanted backslash, glyph or nearby button.
                    if all(pix[x+2,i]>mode-18 and pix[x+3,i]>mode-18 for i in range(start,y)):
                        candidates.append((x,start,y))
                start=None
    if len(candidates)!=1:return None
    x,y,z=candidates[0];ax=region[0]+x;ay=region[1]+y;az=region[1]+z
    if abs(ax-right)>8:return None
    copy=frame.copy()
    for row in range(ay,az):copy.putpixel((ax,row),frame.getpixel((ax+2,row)))
    return copy


def observe_draft(frame,box,composer,expected):
    if not _composer_valid(frame,box,composer) or not isinstance(expected,str) or not normalize(expected) or any(c in expected for c in "\r\n\t"):return None
    area=tuple(composer["rect"]);expected=normalize(expected)
    results=[_draft_text(rows,expected) for rows in _dual(frame,area,((3,False),(3,True)))]
    if any(x is None for x in results):return None
    a,b=results
    if a[0]==expected and b[0]==expected and _same(a[1],b[1]):return dict(text=a[0],rect=tuple(a[1]),ocr_verified=True)
    if expected.endswith((chr(92),"|","丨")):return None
    if not all(x[0].endswith((chr(92),"|","丨")) for x in (a,b)) or not _same(a[1],b[1]):return None
    masked=_draft_without_caret(frame,area,max(a[1][2],b[1][2]))
    if masked is None:return None
    clean=[_draft_text(rows,expected) for rows in _dual(masked,area,((3,False),(3,True)))]
    if any(x is None for x in clean):return None
    a,b=clean
    if a[0]!=expected or b[0]!=expected or not _same(a[1],b[1]):return None
    return dict(text=a[0],rect=tuple(a[1]),ocr_verified=True)

def _mode_color(image,rect):
    patch=image.crop(rect).convert("RGB")
    colors=Counter(patch.get_flattened_data() if hasattr(patch,"get_flattened_data") else patch.getdata())
    return colors.most_common(1)[0][0] if colors else None

def _color_distance(a,b):return max(abs(x-y) for x,y in zip(a,b))
def _bubble(frame,chat,row,background):
    l,t,r,b=chat;x0,y0,x1,y1=row["rect"]
    sample=(max(l,x0-8),max(t,y0-5),min(r,x1+8),min(b,y1+5))
    if not _rect(sample):return None
    color=_mode_color(frame,sample)
    if color is None:return None
    red,green,blue=color
    outgoing=green>=110 and green-red>=16 and green-blue>=12
    incoming=min(color)>=180 and max(color)-min(color)<=18 and _color_distance(color,background)>=7
    if not (outgoing or incoming):return None
    # Find bounded actual connected bubble color around the text. Exclude
    # broad backgrounds, center notifications and unrelated neighboring text.
    reach=(max(l,x0-130),max(t,y0-55),min(r,x1+130),min(b,y1+55))
    patch=frame.crop(reach).convert("RGB");w,h=patch.size;data=patch.load()
    starts=[]
    for yy in range(sample[1],sample[3],2):
        for xx in range(sample[0],sample[2],2):
            if _color_distance(data[xx-reach[0],yy-reach[1]],color)<=5:starts.append((xx-reach[0],yy-reach[1]))
    if not starts:return None
    start=min(starts,key=lambda p:abs(p[0]-(x0-reach[0]))+abs(p[1]-(y0-reach[1])))
    q=[start];seen={start};a=c=start[0];d=e=start[1]
    while q and len(seen)<min(150000,w*h):
        xx,yy=q.pop();a=min(a,xx);c=max(c,xx);d=min(d,yy);e=max(e,yy)
        for nx,ny in ((xx-1,yy),(xx+1,yy),(xx,yy-1),(xx,yy+1)):
            if 0<=nx<w and 0<=ny<h and (nx,ny) not in seen and _color_distance(data[nx,ny],color)<=5:seen.add((nx,ny));q.append((nx,ny))
    rect=(reach[0]+a,reach[1]+d,reach[0]+c+1,reach[1]+e+1)
    if a==0 or d==0 or c==w-1 or e==h-1:return None  # crop-clipped, not a complete bubble
    if not (_rect(rect) and rect[0]<=x0<x1<=rect[2] and rect[1]<=y0<y1<=rect[3] and 15<=rect[3]-rect[1]<=180 and rect[2]-rect[0]<(r-l)*.9):return None
    if len(seen)<.35*_area(rect):return None
    margin=max(100,.30*(r-l))
    if outgoing and r-rect[2]<=margin:return "outgoing",rect
    if incoming and rect[0]-l<=margin:return "incoming",rect
    return None

def chat_rows(frame,box,header,composer,max_rows=6):
    """Return verified visible recent bubbles, None if observation is uncertain.

    An empty list means a successfully read, actually blank conversation,
    not an OCR error or an unrecognized visible message.
    """
    if not _composer_valid(frame,box,composer) or not header or not header.get("ocr_verified") or not _rect(header.get("rect")):return None
    l,t,r,b=box;H=header["rect"];area=tuple(composer["rect"])
    chat=(max(l,H[0]-35),min(b,H[3]+20),r-12,area[1]-12)
    if not _rect(chat) or chat[2]-chat[0]<200 or chat[3]-chat[1]<100:return None
    background=_mode_color(frame,chat)
    if background is None:return None
    reads=_dual(frame,chat,((2,False),(2,True)))
    if len(reads)!=2 or any(x is None for x in reads):return None
    if not any(reads):return [] if _blank_pixels(frame,chat) else None
    reads=[rows[-40:] for rows in reads]
    paired=[];uncertain=[]
    for row in reads[0]:
        bubble=_bubble(frame,chat,row,background)
        if not bubble:continue
        match=[r for r in reads[1] if r["text"]==row["text"] and _same(r["rect"],row["rect"])]
        if len(match)!=1:uncertain.append(bubble[1]);continue
        paired.append((row,*bubble))
    # A bubble visible only in the other OCR read is also uncertain; don't
    # interpret its disappearance/reappearance as a new chat message.
    for row in reads[1]:
        if any(r["text"]==row["text"] and _same(r["rect"],row["rect"]) for r in reads[0]):continue
        bubble=_bubble(frame,chat,row,background)
        if bubble:uncertain.append(bubble[1])
    groups=[]
    for row,direction,rect in paired:
        same=next((g for g in groups if g["direction"]==direction and _same(g["rect"],rect)),None)
        if same:same["rows"].append(row)
        else:groups.append(dict(direction=direction,rect=rect,rows=[row]))
    # Only the newest bounded bubbles are relevant to an ongoing conversation.
    # Local three-times readback is separate from the broad conversation OCR;
    # if it disagrees, omit that bubble instead of guessing its content.
    max_rows=max(1,min(8,int(max_rows)))
    groups=sorted(groups,key=lambda g:(g["rect"][1],g["rect"][0]))[-max_rows:]
    if not groups:return None
    if uncertain and (len(groups)<max_rows or any(q[3]>=groups[0]["rect"][1] for q in uncertain)):return None
    def verify_group(g):
        rect=g["rect"];rows=sorted(g["rows"],key=lambda r:(r["rect"][1],r["rect"][0]))
        inside=lambda row:_overlap(row["rect"],rect)>=.8*_area(row["rect"])
        if any(len([x for x in read if inside(x)])!=len(rows) for read in reads):return None
        text=normalize("\n".join(x["text"] for x in rows))
        # Standalone Chinese radicals are a frequent OCR split-glyph failure.
        # Do not 'correct' them into a guessed character or reply to the guess.
        if not text or re.search(r"[亻氵讠扌忄犭纟礻衤钅]["+CJK+r"]",text):return None
        for local in _dual(frame,rect,((3,False),(3,True))):
            if local is None:return None
            lines=sorted((x for x in local if inside(x)),key=lambda r:(r["rect"][1],r["rect"][0]))
            if not lines or normalize("\n".join(x["text"] for x in lines))!=text:return None
        content=hashlib.sha256((g["direction"]+"\0"+text).encode()).hexdigest()
        signature=hashlib.sha256((content+"\0"+str(rect[0]-l)+","+str(rect[1]-t)+","+str(rect[2]-l)+","+str(rect[3]-t)).encode()).hexdigest()
        return dict(direction=g["direction"],text=text,rect=rect,signature=signature,content_key=content)
    with ThreadPoolExecutor(max_workers=2) as pool:out=list(pool.map(verify_group,groups))
    return None if any(x is None for x in out) else out


def conversation_area(frame,box,header,composer):
    if not all(hasattr(frame,k) for k in ("crop","width","height")):return None
    if not _composer_valid(frame,box,composer) or not header or not header.get("ocr_verified") or not _rect(header.get("rect")):return None
    l,t,r,b=box;h=header["rect"];a=composer["rect"]
    chat=(max(l,h[0]-35),min(b,h[3]+20),r-12,a[1]-12)
    return chat if _rect(chat) and chat[2]-chat[0]>=200 and chat[3]-chat[1]>=100 else None


def bubble_shapes(frame,box,header,composer,direction):
    """Observe actual connected message bubble pixels, without requiring OCR
    of unrelated history. Only bounded, filled, aligned native chat bubbles
    are candidates. An image fingerprint is scoped to its pixels, not location.
    This is geometry evidence only; localized text readback is still required.
    """
    if direction not in ("outgoing","incoming"):return None
    chat=conversation_area(frame,box,header,composer)
    if not chat:return None
    l,t,r,b=chat
    patch=frame.crop(chat).convert("RGB");w,h=patch.size
    bg=_mode_color(frame,chat)
    if not bg:return None
    pixels=patch.get_flattened_data() if hasattr(patch,"get_flattened_data") else patch.getdata()
    if direction=="outgoing":
        mask=bytearray(1 if g>=110 and g-r0>=16 and g-b0>=12 else 0 for r0,g,b0 in pixels)
    else:
        mask=bytearray(1 if min(c)>=180 and max(c)-min(c)<=18 and _color_distance(c,bg)>=7 else 0 for c in pixels)
    if sum(mask)>.72*w*h:return None
    out=[]
    for i in range(w*h):
        if not mask[i]:continue
        mask[i]=0;stack=[i];a=w;c=-1;d=h;e=-1;n=0
        while stack:
            ix=stack.pop();y,x=divmod(ix,w);n+=1
            a=min(a,x);c=max(c,x);d=min(d,y);e=max(e,y)
            for j in ((ix-1 if x else -1),(ix+1 if x<w-1 else -1),(ix-w if y else -1),(ix+w if y<h-1 else -1)):
                if j>=0 and mask[j]:
                    mask[j]=0;stack.append(j)
        ww=c-a+1;hh=e-d+1
        if a==0 or d==0 or c==w-1 or e==h-1:continue
        if not (20<=ww<=w*.88 and 16<=hh<=210 and ww*hh>=450 and n>=.50*ww*hh):continue
        margin=w-(c+1) if direction=="outgoing" else a
        # Avatar tiles and chat-edge strips are not message bodies.
        if not (18<=margin<=max(120,.32*w)):continue
        rect=(l+a,t+d,l+c+1,t+e+1)
        img=frame.crop(rect).convert("RGB")
        digest=hashlib.sha256(img.tobytes()).hexdigest()
        out.append(dict(direction=direction,rect=rect,pixel_key=digest,size=img.size))
    return sorted(out,key=lambda x:(x["rect"][3],x["rect"][0]))[-12:]


def new_bubble_shape(before,current):
    """An identical old bubble moving on the screen is not new. Require a
    new occurrence of the bottom-most message-shaped pixel fingerprint."""
    if before is None or current is None or not current:return None
    newest=current[-1]
    key=(newest["pixel_key"],newest["size"])
    old=sum((x["pixel_key"],x["size"])==key for x in before)
    now=sum((x["pixel_key"],x["size"])==key for x in current)
    return newest if now>old else None


def localized_bubble_text(frame,bubble):
    """Two independent local reads of a single actual bubble, not old history."""
    if not bubble or not _rect(bubble.get("rect")):return None
    rect=bubble["rect"]
    reads=_dual(frame,rect,((2,False),(3,False)))
    if any(not x for x in reads):return None
    def text(rows):
        rows=sorted(rows,key=lambda x:(x["rect"][1],x["rect"][0]))
        return normalize("\n".join(r["text"] for r in rows))
    a,b=map(text,reads)
    if not a or a!=b or re.search(r"[亻氵讠扌忄犭纟礻衤钅]["+CJK+r"]",a):return None
    return a
