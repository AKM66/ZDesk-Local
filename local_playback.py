"""Locate a user-owned audio file and verify playback via Windows media sessions."""
import json
import ctypes
import os
from pathlib import Path
import subprocess
import time

EXTENSIONS={".mp3",".flac",".wav",".m4a",".ogg",".wma",".aac",".ape"}


def library_roots(music_folder):
    roots=[Path(music_folder)]
    for drive in range(26):
        base=Path(chr(65+drive)+":/")
        if ctypes.windll.kernel32.GetDriveTypeW(str(base)) not in (2,3):continue
        for folder in ("KuGouDownload","酷狗download"):
            candidate=base/folder
            if candidate.is_dir():roots.append(candidate)
    return roots


def matches(title,roots,cancelled):
    wanted=title.strip().casefold()
    found=set()
    for root in roots:
        if not root.is_dir():continue
        for directory,children,files in os.walk(root):
            if cancelled():return []
            children[:]=[name for name in children if not (Path(directory)/name).is_junction() and not (Path(directory)/name).is_symlink()]
            for name in files:
                path=Path(directory)/name
                if path.suffix.lower() not in EXTENSIONS:continue
                stem=path.stem.casefold()
                if wanted in (stem,stem.rsplit(" - ",1)[-1]) and not path.is_symlink():
                    found.add(path.resolve())
    return sorted(found)


def playing(title,identifiers):
    env=dict(os.environ,ZDESK_MEDIA_IDS=json.dumps(sorted(identifiers)))
    proc=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-File",str(Path(__file__).with_name("media_session_local.ps1"))],
                        capture_output=True,encoding="utf-8",errors="replace",timeout=6,env=env,creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode:return False
    try:rows=json.loads(proc.stdout)
    except ValueError:return False
    return isinstance(rows,list) and sum(1 for row in rows if row.get("playing") and str(row.get("title","")).casefold()==title.casefold())==1


def verify(title,identifiers,cancelled,*,attempts=6):
    streak=0
    for _ in range(max(0,min(attempts,6))):
        if cancelled():return False
        try:observed=playing(title,identifiers)
        except (OSError,subprocess.TimeoutExpired):observed=False
        streak=streak+1 if observed else 0
        if cancelled():return False
        if streak==2:return True
        time.sleep(.4)
    return False


# These are UI metadata helpers, not music acquisition functions. No audio,
# track URLs, stream endpoints, credentials or copyrighted content are read.
def single_tab(rows):
    import screen_local as screen
    def center(r):return (r["rect"][1]+r["rect"][3])/2
    labels={"综合","全部","视频","歌单","专辑","歌词","歌手","用户","直播","听书"}
    peers=[r for r in rows if screen.canonical(r.get("text")) in labels and screen.trustworthy_observation(r)]
    choices=[]
    for row in rows:
        if screen.canonical(row.get("text"))!="单曲" or not screen.trustworthy_observation(row):continue
        tol=max(8,row["rect"][3]-row["rect"][1])
        same=[q for q in peers if abs(center(row)-center(q))<=tol]
        if len({screen.canonical(q["text"]) for q in same})>=3:choices.append(row)
    tab=screen.unique_observed_control(choices)
    if not tab:return None
    tol=max(8,tab["rect"][3]-tab["rect"][1]);same=[q for q in peers if abs(center(tab)-center(q))<=tol]
    left=min(q["rect"][0] for q in same+[tab])
    if not any(screen.canonical(q["text"]) in ("综合","全部") and q["rect"][0]<tab["rect"][0] for q in same):
        # The dim overview label can disappear from OCR. Infer only an index
        # crop from regular spacing of at least three visible category labels;
        # never use the inferred coordinate for a click.
        from statistics import median
        xs=sorted(set(q["rect"][0] for q in same+[tab]))
        gaps=[b-a for a,b in zip(xs,xs[1:]) if b-a>tol*2]
        if len(gaps)>=3:
            pitch=median(gaps)
            if sum(abs(g-pitch)<=tol for g in gaps)>=3:left=round(tab["rect"][0]-pitch)
    return tab,left



def search_query_visible(scene,title,tab):
    import screen_local as screen
    from PIL import ImageOps
    query=screen.canonical(title);forms={query,"q"+query,"o"+query}
    if any(screen.trustworthy_observation(r) and r["rect"][3]<tab["rect"][1] and (screen.canonical(r.get("value"))==query or screen.canonical(r.get("text")) in forms) for r in scene.rows):return True
    # A selected query may vanish from whole-window OCR; the actual
    # search contour and complete value remain locally verifiable.
    field=catalogue_search_box(scene)
    if field and catalogue_query_exact(scene.raw.frame,field,title):return True
    # The whole-screen OCR target cap can omit the search field when a
    # dense result list is present. Read the small real header area twice.
    left,top,right,bottom=scene.raw.box;h=max(12,tab["rect"][3]-tab["rect"][1]);area=(max(left,tab["rect"][0]-h*3),top,min(right,tab["rect"][2]+h*10),tab["rect"][1]-h//4)
    if area[2]<=area[0] or area[3]<=area[1]:return False
    raw=scene.raw.frame.crop(area).convert("RGB");gray=ImageOps.autocontrast(raw.convert("L")).convert("RGB")
    reads=screen.probe_batch([raw.resize((raw.width*2,raw.height*2)),gray.resize((gray.width*3,gray.height*3))])
    return len(reads)==2 and all(any(screen.canonical(r.get("text")) in forms for r in data.get("ocr",[])) for data in reads)


def single_result(scene,title,ordinal):
    """Locate an explicitly numbered visible row from two local OCR scales."""
    import re,screen_local as screen
    from PIL import ImageOps
    if not isinstance(ordinal,int) or not 1<=ordinal<=99:return None
    nav=single_tab(scene.rows)
    if not nav:return None
    tab,left=nav;query=screen.canonical(title)
    # A real search field reading the query or matching OCR above the tab.
    query_ok=search_query_visible(scene,title,tab)
    if not query_ok:return None
    # Require actual controls characteristic of the single-track result page,
    # not the overview or a search suggestion popup.
    labels={screen.canonical(r.get("text")) for r in scene.rows if screen.trustworthy_observation(r) and r["rect"][1]>tab["rect"][3]}
    if not ("播放全部" in labels and any(x.endswith("下载全部") or x.endswith("批量操作") for x in labels)):return None
    candidates=[r for r in scene.rows if screen.trustworthy_observation(r) and r.get("role") not in ("word",)
                and r["rect"][1]>tab["rect"][3] and screen.canonical(r.get("text")).startswith(query)
                and (r["rect"][0]>left) and r["rect"][3]<scene.raw.box[3]-25]
    if not candidates:return None
    # Actual title column aligned to the left edge of the search category area.
    x=min(r["rect"][0] for r in candidates)
    height=max(12,min(40,tab["rect"][3]-tab["rect"][1]))
    candidates=[r for r in candidates if abs(r["rect"][0]-x)<=height]
    right=left+max(16,round((x-left)*.28))
    bounds=scene.raw.box
    controls=[r for r in scene.rows if screen.canonical(r.get("text"))=="播放全部" and r["rect"][1]>tab["rect"][3]]
    button=screen.unique_observed_control(controls)
    if not button:return None
    # Start at the observed result header, not the first OCR-recognized title:
    # faint pink first/second titles may be missed by whole-window OCR.
    top=max(bounds[1],button["rect"][3]+height*4)
    bottom=min(bounds[3]-height*2,top+max(315,height*15))
    crop=(max(bounds[0],left-1),top,min(bounds[2],right),bottom)
    if not crop[0]<crop[2] or not crop[1]<crop[3] or crop[2]-crop[0]>200:return None
    img=ImageOps.autocontrast(scene.raw.frame.crop(crop).convert("L")).convert("RGB")
    scales=(3,4)
    readings=screen.probe_batch([img.resize((img.width*k,img.height*k)) for k in scales])
    centers=[]
    for info,k in zip(readings,scales):
        values=[r for r in info.get("ocr",[]) if re.fullmatch(r"[0-9]{1,2}",str(r.get("text",""))) and int(r["text"])==ordinal]
        if len(values)!=1:return None
        rr=values[0]["rect"];centers.append(crop[1]+(rr[1]+rr[3])/(2*k))
    if abs(centers[0]-centers[1])>height:return None
    cy=sum(centers)/len(centers)
    matches=[r for r in candidates if abs((r["rect"][1]+r["rect"][3])/2-cy)<=height*1.8]
    # OCR may give a complete title and a shorter phrase for the same row.
    # Require one physical group, prefer the longer observed title.
    groups=screen.control_groups(matches)
    if len(groups)==1:return max(groups[0],key=lambda r:len(screen.canonical(r["text"])))
    if groups:return None
    # Independent local title crop around the verified ordinal. This is still
    # based on observed row geometry, not a hard-coded absolute coordinate.
    area=(max(bounds[0],x-height//2),max(bounds[1],round(cy-height*1.7)),
          min(bounds[2],x+height*16),min(bounds[3],round(cy+height*.35)))
    if area[0]>=area[2] or area[1]>=area[3]:return None
    raw=scene.raw.frame.crop(area).convert("RGB")
    piece=ImageOps.autocontrast(raw.convert("L")).convert("RGB")
    variants=[(raw,2),(raw,3),(piece,3),(piece,4)]
    reads=screen.probe_batch([im.resize((im.width*k,im.height*k)) for im,k in variants])
    title_rows=[]
    for info,(_,k) in zip(reads,variants):
        items=info.get("ocr",[]); found=[]
        for rr in items:
            label=screen.canonical(rr.get("text"))
            if not label.startswith(query):continue
            label=re.sub(r"top\d+\d*名.*$","",label,flags=re.I).strip()
            if not label:continue
            rect=rr["rect"]
            # Keep a separately recognized adjacent parenthetical version
            # only if its real OCR box shares this same title baseline.
            if label==query:
                extras=[q for q in items if re.fullmatch(r"[（(][^()（）]{1,30}[）)]",str(q.get("text",""))) and
                        abs((q["rect"][1]+q["rect"][3]-rect[1]-rect[3])/2)<=height*k/2 and 0<=q["rect"][0]-rect[2]<=height*k]
                if len(extras)==1:
                    extra=extras[0];label+=screen.canonical(extra["text"]);rect=(rect[0],min(rect[1],extra["rect"][1]),extra["rect"][2],max(rect[3],extra["rect"][3]))
            box=tuple(round(area[i%2]+v/k) for i,v in enumerate(rect))
            if box[0]<area[0] or box[2]>area[2] or box[1]<area[1] or box[3]>area[3]:continue
            found.append((label,box))
        if not found:continue
        best=max(found,key=lambda v:len(v[0]));title_rows.append(best)
    agrees=[r for r in title_rows if sum(q[0]==r[0] and screen.overlapping_rect(r[1],q[1]) for q in title_rows)>=2]
    if not agrees or len({r[0] for r in agrees})!=1:return None
    # Prefer the narrowest agreeing title box; an OCR line may also include
    # a rank badge, which must not become the double-click location.
    chosen=min(agrees,key=lambda r:(r[1][2]-r[1][0])*(r[1][3]-r[1][1]))
    return {"text":chosen[0],"source":"ocr","role":"phrase","rect":chosen[1],"ordinal":ordinal}


def dispatch_verified_library_row(controller,scene,row,*,authorized_library=False):
    """Generic single-click of a verified row in a user-authorized library.

    No downloading, streaming API, URLs or audio content; use the player's
    own interface. Caller must provide actual source authorization and the
    result of fresh, unique row verification. Never call on a search preview.
    """
    import screen_local as screen
    if not authorized_library or not row or not screen.trustworthy_observation(row):return False
    if not controller.guard(scene.raw):return False
    controller.click(scene.raw,row["rect"],"已核验的媒体列表项",double=False)
    return True

def catalogue_search_box(scene):
    """Locate a custom-rendered search editor from the *current* header.
    Require a magnifier OCR token and a real enclosing field contour; never
    click a bare result title, nearby navigation icon or fixed screen point.
    """
    import re
    import screen_local as screen
    from statistics import median
    x0,y0,x1,y1=scene.raw.box
    im=scene.raw.frame.convert("RGB")
    def color(x,y):
        a=im.getpixel((x,y));return sum(a)/3
    def horizontal(x,y):
        return median(color(x+i,y+j) for i in (-2,-1,0,1,2) for j in (-1,0,1))
    def vertical(x,y):
        return median(color(x+i,y+j) for i in (-4,-2,0,2,4) for j in (-1,0,1))
    def edge(start,stop,step,fn):
        for n in range(start,stop,step):
            d=fn(n+3)-fn(n-3)
            if abs(d)>=4.0:return n,d
        return None
    def field_for(gl,t,b,r,value):
        h=b-t
        if not (12<=h<=55 and x0+(x1-x0)*.17<gl<x0+(x1-x0)*.67 and y0+8<t<y0+(y1-y0)*.15):return None
        gy=t-max(3,h//3)
        if not y0+5<=gy<y1-5:return None
        le=edge(gl,max(x0+6,gl-2*h),-1,lambda n:horizontal(n,gy))
        ri=edge(gl+3*h,min(x1-6,gl+29*h),1,lambda n:horizontal(n,gy))
        if not le or not ri or le[1]*ri[1]>=0:return None
        left,right=le[0],ri[0]
        if not 5*h<=right-left<=29*h or r>right+h//3:return None
        mid=(left+right)//2
        te=edge(t,max(y0+5,t-2*h),-1,lambda n:vertical(mid,n))
        be=edge(b,min(y1-5,b+2*h),1,lambda n:vertical(mid,n))
        if not te or not be or te[1]*be[1]>=0:return None
        top,bottom=te[0],be[0]
        if not 1.25*h<=bottom-top<=3*h:return None
        text_left=gl+max(h+3,int(h*1.3));text_right=right-max(5,int(h*1.65))
        if text_right-text_left<2*h:return None
        return dict(rect=(left,top,right,bottom),editor=(text_left,top+3,text_right,bottom-3),
                    click=(text_left,t,min(text_left+2*h,text_right),b),value=value)
    candidates=[]
    def add(candidate):
        if candidate and not any(screen.rect_close(candidate["rect"],q["rect"]) for q in candidates):candidates.append(candidate)
    for row in scene.rows:
        if row.get("source")!="ocr" or row.get("role")=="word" or not screen.trustworthy_observation(row):continue
        raw=str(row.get("text","")).strip()
        m=re.fullmatch(r"[qQoO0]\s*(.{1,100})",raw)
        if not m:continue
        l,t,r,b=map(int,row["rect"]);h=b-t
        glyphs=[q for q in scene.rows if q.get("source")=="ocr" and q.get("role")=="word" and str(q.get("text","")).strip().casefold() in ("q","o","0") and abs(q["rect"][0]-l)<=max(1,h//2) and abs(q["rect"][1]-t)<=max(1,h//2)]
        gl=min((int(q["rect"][0]) for q in glyphs),default=l)
        add(field_for(gl,t,b,r,m[1].strip()))
    if candidates:return candidates[0] if len(candidates)==1 else None
    # A highlighted search term can make the whole OCR line disappear. Find
    # the actual high-contrast ring and handle in the live header, then prove
    # it sits inside a distinct input contour. No absolute coordinates.
    from math import cos,sin,pi
    area=(x0+int((x1-x0)*.17),y0+8,x0+int((x1-x0)*.67),y0+int((y1-y0)*.15))
    crop=im.crop(area).convert("L");cw,ch=crop.size
    pixels=crop.load()
    bg=median(pixels[x,y] for x in range(0,cw,12) for y in range(0,ch,12))
    for sign in (1,-1):
        mask={(x,y) for y in range(ch) for x in range(cw) if sign*(pixels[x,y]-bg)>68}
        remaining=set(mask)
        while remaining:
            seed=remaining.pop();part={seed};queue=[seed]
            while queue:
                x,y=queue.pop()
                for nx,ny in ((x-1,y),(x+1,y),(x,y-1),(x,y+1),(x-1,y-1),(x+1,y+1),(x-1,y+1),(x+1,y-1)):
                    if (nx,ny) in remaining:
                        remaining.remove((nx,ny));part.add((nx,ny));queue.append((nx,ny))
            if not 25<=len(part)<=900:continue
            l=min(x for x,y in part);r=max(x for x,y in part)+1;t=min(y for x,y in part);b=max(y for x,y in part)+1
            width=r-l;height=b-t
            if not 13<=width<=44 or not .78<=height/width<=1.25:continue
            # Magnifier ring leaves a large hollow center, unlike solid text.
            cx=l+width*.45;cy=t+height*.45;rad=min(width,height)*.42
            if any((round(cx)+dx,round(cy)+dy) in mask for dx in (-1,0,1) for dy in (-1,0,1)):continue
            def near(x,y):return any((round(x)+dx,round(y)+dy) in part for dx in (-1,0,1) for dy in (-1,0,1))
            score=sum(near(cx+rad*cos(a*pi/8),cy+rad*sin(a*pi/8)) for a in range(16))
            if score<12 or not near(r-2,b-2):continue
            gl=area[0]+l;gt=area[1]+t;gb=area[1]+b
            add(field_for(gl,gt,gb,area[0]+r,None))
    return candidates[0] if len(candidates)==1 else None


def catalogue_search_box_recheck(scene):
    """Header-only OCR when dense rows hide the search editor from global OCR."""
    import screen_local as screen
    from PIL import ImageOps
    from types import SimpleNamespace
    direct=catalogue_search_box(scene)
    if direct:return direct
    x0,y0,x1,y1=scene.raw.box;w=x1-x0;h=y1-y0
    area=(x0+int(w*.15),y0+3,x0+int(w*.72),y0+max(70,int(h*.15)))
    image=scene.raw.frame.crop(area).convert("RGB")
    gray=ImageOps.autocontrast(image.convert("L")).convert("RGB")
    batches=screen.probe_batch([image.resize((image.width*2,image.height*2)),gray.resize((gray.width*3,gray.height*3))])
    hits=[]
    for scale,batch in zip((2,3),batches):
        rows=[]
        for row in batch.get("ocr",[]):
            r=row.get("rect",())
            if len(r)!=4:continue
            rows.append(dict(row,rect=(area[0]+round(r[0]/scale),area[1]+round(r[1]/scale),area[0]+round(r[2]/scale),area[1]+round(r[3]/scale))))
        hit=catalogue_search_box(SimpleNamespace(raw=scene.raw,rows=rows))
        if hit:hits.append(hit)
    if len(hits)==2 and screen.rect_close(hits[0]["rect"],hits[1]["rect"]) and screen.canonical(hits[0]["value"])==screen.canonical(hits[1]["value"]):return hits[0]
    return None


def catalogue_query_exact(frame,field,title):
    """Two independent local crop reads; substring echoes are insufficient."""
    import screen_local as screen
    from PIL import ImageOps
    area=field["editor"]
    image=frame.crop(area).convert("RGB")
    # The expanded editor is hundreds of pixels of empty background.
    # Crop the complete contrasting text run, not a whole wide toolbar.
    from statistics import median
    from PIL import Image
    lum=image.convert("L");px=lum.load();w,h=lum.size
    bg=median(px[x,y] for x in range(0,w,5) for y in range(0,h,5))
    occupied=[x for x in range(w) if sum(abs(px[x,y]-bg)>48 for y in range(2,max(3,h-2)))>=2]
    if occupied:
        left=max(0,min(occupied)-6);right=min(w,max(occupied)+7)
        if right-left>=5:
            image=image.crop((left,0,right,h))
    gray=ImageOps.autocontrast(image.convert("L")).convert("RGB")
    # Chinese glyphs on the blue selection highlight are nearly white,
    # whereas the highlight is chromatic. A min-channel mask separates
    # them even when WinRT misses white-on-light-blue text.
    from PIL import ImageChops
    rr,gg,bb=image.split()
    mask=ImageChops.darker(ImageChops.darker(rr,gg),bb).point(lambda n:0 if n>185 else 255).convert("RGB")
    # Pad the tightly bounded value so OCR doesn't interpret glyphs as clipped.
    image=ImageOps.expand(image,border=5,fill=image.getpixel((0,0)))
    gray=ImageOps.expand(gray,border=5,fill=gray.getpixel((0,0)))
    mask=ImageOps.expand(mask,border=5,fill="white")
    reads=screen.probe_batch([image.resize((image.width*2,image.height*2)),gray.resize((gray.width*3,gray.height*3)),
        mask.resize((mask.width*2,mask.height*2)),mask.resize((round(mask.width*1.8),round(mask.height*1.8)))])
    q=screen.canonical(title)
    def exact(batch):
        words=[r for r in batch.get("ocr",[]) if r.get("role")=="word"]
        if words:
            # A recognized fragment of a longer field is not the whole query.
            words.sort(key=lambda r:(r.get("line_id",0),r.get("rect",(0,0,0,0))[0]))
            return screen.canonical("".join(r.get("text","") for r in words))==q
        lines=[screen.canonical(r.get("text","")) for r in batch.get("ocr",[]) if r.get("text")]
        return lines==[q]
    return bool(q and len(reads)==4 and sum(exact(batch) for batch in reads)>=2)


def search_caret(before,after,field):
    from PIL import ImageChops
    a=before.crop(field["editor"]).convert("L")
    z=after.crop(field["editor"]).convert("L")
    rect=ImageChops.difference(a,z).point(lambda n:255 if n>35 else 0).getbbox()
    return bool(rect and 1<=rect[2]-rect[0]<=3 and 8<=rect[3]-rect[1]<=a.height-2)
