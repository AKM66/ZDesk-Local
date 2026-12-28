"""Local Windows screen evidence. No cloud calls, no screenshots written to disk."""
import base64
import ctypes
import io
import gzip
import json
import math
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from PIL import Image, ImageChops, ImageFilter, ImageGrab, ImageStat

USER = ctypes.windll.user32
USER.GetForegroundWindow.restype = ctypes.c_void_p
USER.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.wintypes.RECT)] if hasattr(ctypes, "wintypes") else None
from ctypes import wintypes
USER.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
USER.GetWindowRect.restype = wintypes.BOOL

MAX_TARGETS = 260
INTERACTIVE = {"Button", "MenuItem", "Edit", "ComboBox", "CheckBox", "RadioButton", "Hyperlink", "TabItem", "TreeItem", "ListItem", "DataItem", "SplitButton", "Slider", "Spinner", "ToggleButton"}

def png_b64(image):
    b = io.BytesIO()
    image.save(b, format="PNG", compress_level=1)
    return base64.b64encode(b.getvalue()).decode("ascii")

def grab_frame(hwnd):
    """Capture just once. Coordinates remain physical primary-monitor pixels."""
    image = ImageGrab.grab().convert("RGB")
    if image.width < 1 or image.height < 1:
        raise RuntimeError("截图为空")
    r = wintypes.RECT()
    if hwnd and USER.GetWindowRect(hwnd, ctypes.byref(r)):
        box = (max(0, r.left), max(0, r.top), min(image.width, r.right), min(image.height, r.bottom))
        if box[2] <= box[0] or box[3] <= box[1]:
            raise RuntimeError("目标窗口不在主屏范围，请移到主屏")
    else:
        box = (0, 0, image.width, image.height)
    return image, box

def helper_command():
    here = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    script = here / "screen_probe.ps1"
    if not script.exists() and getattr(sys, "frozen", False):
        script = Path(sys.executable).resolve().with_name("screen_probe.ps1")
    code = script.read_text(encoding="utf-8-sig")
    # Static trusted source only. Compress the embedded helper if its UTF-16
    # Base64 argument would approach Windows' 32767-character process limit.
    # Screenshot and control evidence are always JSON over stdin, never code.
    encoded=base64.b64encode(code.encode("utf-16-le")).decode("ascii")
    if len(encoded)>28000:
        compressed=base64.b64encode(gzip.compress(code.encode("utf-8"),mtime=0)).decode("ascii")
        bootstrap=("$m=[IO.MemoryStream]::new([Convert]::FromBase64String('"+compressed+"'));"
                   "$g=[IO.Compression.GZipStream]::new($m,[IO.Compression.CompressionMode]::Decompress);"
                   "$r=[IO.StreamReader]::new($g,[Text.UTF8Encoding]::new($false));"
                   "try{$code=$r.ReadToEnd()}finally{$r.Dispose();$g.Dispose();$m.Dispose()};"
                   "& ([ScriptBlock]::Create($code))")
        encoded=base64.b64encode(bootstrap.encode("utf-16-le")).decode("ascii")
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]

def probe(hwnd, cropped_image=None):
    payload = {"hwnd": int(hwnd or 0)}
    if cropped_image is not None:
        payload["image"] = png_b64(cropped_image)
    p = subprocess.run(helper_command(), input=json.dumps(payload), text=True,
                       encoding="utf-8", capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode:
        raise RuntimeError("Windows 本地识屏助手执行失败（退出码 %s）" % p.returncode)
    data = json.loads(p.stdout)
    if not isinstance(data, dict):
        raise RuntimeError("Windows 本地识屏结果非法")
    return data

class StaleControl(RuntimeError):pass

def invoke_native(hwnd,evidence):
    """Dispatch only a re-resolved, visible, same-window InvokePattern."""
    return _native_dispatch(hwnd,evidence,"invoke")


def invoke_scroll(hwnd,evidence,amount):
    """A real UIA ScrollPattern moves its own container, not mouse coordinates."""
    if type(amount) is not int or not 120<=abs(amount)<=600:
        raise ValueError("原生滚动需明确方向及 120～600 的步幅")
    if not can_scroll(evidence,amount):raise StaleControl("滚动容器无可靠状态或已达边界")
    return _native_dispatch(hwnd,evidence,"scroll",amount)


NATIVE_STATE_FIELDS={"toggle":"toggle_state","select":"selected","expand":"expand_state"}


def state_value(t,operation):
    """Known, actionable state from a real enabled UIA provider; no OCR/icon guessing."""
    if (t.get("source")!="uia" or t.get("clipped") or not t.get("runtime_id") or
        not t.get("process_id") or not t.get("native_role") or t.get("label_origin")!="name" or
        not t.get("text") or t.get("native_name")!=t.get("text")):return None
    value=t.get(NATIVE_STATE_FIELDS.get(operation,""))
    if operation=="toggle" and value in ("On","Off"):return value
    if operation=="select" and type(value) is bool:return value
    if operation=="expand" and value in ("Expanded","Collapsed"):return value
    return None


def valid_desired_state(operation,desired):
    return (operation=="toggle" and desired in ("On","Off") or
            operation=="select" and desired is True or
            operation=="expand" and desired in ("Expanded","Collapsed"))


def invoke_state(hwnd,evidence,operation,desired):
    """One idempotent semantic action; no mouse fallback or repeated toggles."""
    if not valid_desired_state(operation,desired):raise ValueError("未知原生控件目标状态")
    before=state_value(evidence,operation)
    if before is None:raise StaleControl("未确认原生控件状态，不能派发动作")
    if before==desired:raise StaleControl("状态已符合目标，请直接重新观察，不重复派发")
    return _native_dispatch(hwnd,evidence,operation,desired=desired)


def state_readback(before,after,operation,desired):
    """Require the exact same native provider/control and the requested state."""
    if state_value(before,operation) is None or not valid_desired_state(operation,desired):return None
    matches=[t for t in after if same_native_identity(before,t) and not t.get("clipped")]
    return matches[0] if len(matches)==1 and state_value(matches[0],operation)==desired else None


def _native_dispatch(hwnd,evidence,operation,amount=None,desired=None):
    """Revalidate before dispatch; never retry an uncertain native action."""
    if evidence.get("source")!="uia" or not evidence.get("runtime_id") or operation=="invoke" and not evidence.get("invokable"):
        raise ValueError("没有稳定的本地 UIA 调用目标")
    if evidence.get("clipped"):raise StaleControl("控件仅部分可见，需重新观察完整控件")
    want={"runtime_id":evidence["runtime_id"],"text":evidence["text"],"rect":list(evidence["rect"]),
          "native_name":evidence.get("native_name",evidence["text"]),
          "label_origin":evidence.get("label_origin","name")}
    for key in ("process_id","native_role","automation_id","class_name"):
        if key in evidence:want[key]=evidence[key]
    if operation=="scroll":
        want.update(operation="scroll",amount=amount,scroll_v_percent=evidence["scroll_v_percent"],
                    scroll_v_view=evidence.get("scroll_v_view"))
    if operation in NATIVE_STATE_FIELDS:
        want.update(operation=operation,expected_state=state_value(evidence,operation),desired_state=desired)
    payload={"hwnd":int(hwnd),"invoke":want}
    try:
        proc=subprocess.run(helper_command(),input=json.dumps(payload,ensure_ascii=False),text=True,encoding="utf-8",capture_output=True,timeout=8,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if proc.returncode:raise RuntimeError("UIA 调用结果不明确，未重试")
        result=json.loads(proc.stdout)
    except (subprocess.TimeoutExpired,ValueError) as exc:raise RuntimeError("UIA 调用结果不明确，可能已经发出，未重复执行") from exc
    if not result.get("ok"):
        detail=str(result.get("error","控件不可用"))[:180]
        if result.get("dispatched"):raise RuntimeError("UIA 调用可能已发出，未重复执行："+detail)
        raise StaleControl("稳定控件验证未通过："+detail)
    return True

def can_scroll(t,amount):
    """Only actual native scroll states, with a direction that can progress."""
    p=t.get("scroll_v_percent")
    return (type(amount) is int and 120<=abs(amount)<=600 and t.get("source")=="uia"
            and bool(t.get("runtime_id")) and not t.get("clipped") and t.get("scroll_vertical") is True
            and type(p) in (int,float) and math.isfinite(p) and 0<=p<=100
            and (p<99.7 if amount<0 else p>.3))


def same_native_identity(a,b):
    return (a.get("source")==b.get("source")=="uia" and bool(a.get("runtime_id"))
            and a.get("runtime_id")==b.get("runtime_id")
            and all(a.get(key)==b.get(key) for key in ("native_role","native_name","class_name","process_id","automation_id")))


def scroll_progress(before,after,amount):
    """Fresh, same-provider scroll movement in requested direction; never pixels alone."""
    if not can_scroll(before,amount):return False
    matches=[t for t in after if same_native_identity(before,t) and not t.get("clipped")]
    if len(matches)!=1:return False
    p=matches[0].get("scroll_v_percent")
    if type(p) not in (int,float) or not math.isfinite(p) or not 0<=p<=100:return False
    # Compare stable provider state, independent of animated page pixels.
    return p-before["scroll_v_percent"]>.15 if amount<0 else before["scroll_v_percent"]-p>.15


def canonical(s):
    return re.sub(r"[\s\u200b]+", "", str(s or "")).casefold().strip("“”‘’\"'")

def valid_rect(rect, bounds):
    try:
        if len(rect) != 4 or any(not math.isfinite(float(v)) for v in rect):
            return None
        a,b,c,d = map(int, rect)
        x0,y0,x1,y1 = bounds
        a,b,c,d = max(x0,a),max(y0,b),min(x1,c),min(y1,d)
        return (a,b,c,d) if c-a >= 3 and d-b >= 3 else None
    except (TypeError, ValueError, OverflowError):
        return None

def rect_close(a,b):
    ax,ay=(a[0]+a[2])/2,(a[1]+a[3])/2
    bx,by=(b[0]+b[2])/2,(b[1]+b[3])/2
    return abs(ax-bx) <= 12 and abs(ay-by) <= 12

def overlapping_rect(a,b,threshold=.65):
    """One compact observation can be an OCR fragment of a larger control."""
    try:
        l=max(a[0],b[0]);t=max(a[1],b[1]);r=min(a[2],b[2]);d=min(a[3],b[3])
        smaller=min((a[2]-a[0])*(a[3]-a[1]),(b[2]-b[0])*(b[3]-b[1]))
        return smaller>0 and max(0,r-l)*max(0,d-t)>=threshold*smaller
    except (IndexError,TypeError,ValueError):return False

def same_observed_control(a,b):
    """Prefer an actual UIA control over OCR of its label, not another location.

    Distinct native runtime IDs are distinct controls, even with identical
    geometry. Never collapse two controls using label or nearest-center alone.
    """
    if a.get("source")==b.get("source")=="uia":
        ra,rb=a.get("runtime_id"),b.get("runtime_id")
        if ra and rb and ra!=rb:return False
        for key in ("process_id","automation_id","native_role"):
            if a.get(key) and b.get(key) and a[key]!=b[key]:return False
        # Distinct provider elements with stable IDs must never be collapsed.
        if bool(ra)!=bool(rb) and a.get("automation_id")!=b.get("automation_id"):return False
        return rect_close(a["rect"],b["rect"]) and overlapping_rect(a["rect"],b["rect"])
    return overlapping_rect(a["rect"],b["rect"])

def control_groups(matches):
    """Cluster only mutually agreeing evidence. A broad OCR line cannot bridge two controls."""
    ordered=sorted(matches,key=lambda t:(t.get("source")=="uia",bool(t.get("invokable") and t.get("runtime_id")),t.get("role")=="region",t.get("role")=="phrase"),reverse=True)
    groups=[]
    for t in ordered:
        possible=[g for g in groups if all(same_observed_control(t,old) for old in g)]
        if len(possible)==1:possible[0].append(t)
        else:groups.append([t])
    return groups

def unique_observed_control(matches):
    groups=control_groups(matches)
    return groups[0][0] if len(groups)==1 else None

def merge_ocr_cjk(items):
    # WinRT can split each Chinese character into an independent word.
    # Merge adjacent CJK-only words on the same line while retaining originals.
    cjk = re.compile(r"^[\u3400-\u9fff]+$")
    # Keep only sane rectangles. The native OCR line identifier prevents
    # accidentally merging separate columns, even if they are very close.
    words = [x for x in items if x.get("role") == "word" and isinstance(x.get("rect"),list) and len(x["rect"])==4]
    words.sort(key=lambda x: (x["rect"][1]//18, x["rect"][0]))
    merged=[]
    for left in words:
        if not cjk.fullmatch(canonical(left["text"])):
            continue
        r=list(left["rect"]); text=left["text"]
        for _ in range(10):
            h=max(1,r[3]-r[1])
            nxt = [w for w in words if cjk.fullmatch(canonical(w["text"])) and
                   (left.get("line_id") is None or w.get("line_id")==left.get("line_id")) and
                   0 <= w["rect"][0]-r[2] <= h*0.65 and
                   abs((w["rect"][1]+w["rect"][3])/2-(r[1]+r[3])/2) <= h*0.45]
            if not nxt: break
            w=min(nxt,key=lambda a:a["rect"][0])
            text+=w["text"]; r=[r[0],min(r[1],w["rect"][1]),w["rect"][2],max(r[3],w["rect"][3])]
            merged.append({"source":"ocr","role":"phrase","text":text,"rect":r,"line_id":left.get("line_id")})
    return merged

def make_targets(data, box):
    all_items=[]
    uia=data.get("uia") or []
    ocr=data.get("ocr") or []
    # UIA is already absolute; OCR rectangles are relative to the crop.
    for source, items in (("uia",uia),("ocr",[x for x in ocr if x.get("role")=="region"]+merge_ocr_cjk(ocr)+ocr)):
        for obj in items[:(140 if source=="uia" else 220)]:
            label=str(obj.get("text","")).strip()[:100]
            role=str(obj.get("role",""))[:30]
            if not label and not (source=="uia" and (role in ("Edit","Document") or (role in INTERACTIVE or obj.get("scroll_vertical")) and obj.get("runtime_id"))):
                continue
            r=obj.get("rect")
            if source=="ocr" and isinstance(r,list) and len(r)==4:
                r=[r[0]+box[0],r[1]+box[1],r[2]+box[0],r[3]+box[1]]
            raw_rect=r;r=valid_rect(r,box)
            if not r: continue
            entry=dict(source=source,text=label,role=role,rect=r,focused=bool(obj.get("focused",False)),editable=bool(obj.get("editable",role=="Edit")))
            if source=="uia":
                runtime=obj.get("runtime_id")
                if isinstance(runtime,list) and 1<=len(runtime)<=32 and all(type(x)==int for x in runtime):
                    entry["runtime_id"]=runtime
                entry["invokable"]=bool(obj.get("invokable",False))
                entry["automation_id"]=str(obj.get("automation_id",""))[:80]
                origin=obj.get("label_origin","name")
                entry["label_origin"]=origin if origin in ("name","help","labeled_by","unlabeled") else "name"
                entry["native_name"]=str(obj.get("native_name",label))[:100].strip()
                if obj.get("native_role"):entry["native_role"]=str(obj["native_role"])[:40]
                if obj.get("class_name"):entry["class_name"]=str(obj["class_name"])[:80]
                if type(obj.get("process_id")) is int and obj["process_id"]>0:entry["process_id"]=obj["process_id"]
                if type(obj.get("selected")) is bool:entry["selected"]=obj["selected"]
                if obj.get("toggle_state") in ("On","Off","Indeterminate"):entry["toggle_state"]=obj["toggle_state"]
                if obj.get("scroll_vertical") is True:
                    p=obj.get("scroll_v_percent");view=obj.get("scroll_v_view")
                    if type(p) in (int,float) and math.isfinite(p) and 0<=p<=100:
                        entry["scroll_vertical"]=True;entry["scroll_v_percent"]=round(float(p),2)
                        if type(view) in (int,float) and math.isfinite(view) and 0<=view<=100:entry["scroll_v_view"]=round(float(view),2)
                if obj.get("expand_state") in ("Expanded","Collapsed","PartiallyExpanded","LeafNode"):entry["expand_state"]=obj["expand_state"]
                # Never use a clipped native control's center as an automatic hit.
                if raw_rect is not None and any(abs(float(a)-b)>2 for a,b in zip(raw_rect,r)):entry["clipped"]=True
                if entry["focused"] and entry["editable"]:
                    entry["value"]=str(obj.get("value",""))[:300]
                    entry["value_known"]=bool(obj.get("value_known",False))
            if source=="ocr" and type(obj.get("line_id")) is int:entry["line_id"]=obj["line_id"]
            if any(canonical(label)==canonical(t["text"]) and rect_close(entry["rect"],t["rect"]) and same_observed_control(entry,t) and t["source"]==source for t in all_items):
                continue
            all_items.append(entry)
            if len(all_items)>=MAX_TARGETS:break
        if len(all_items)>=MAX_TARGETS:break
    return [dict(t,id=("U" if t["source"]=="uia" else "O")+str(i+1)) for i,t in enumerate(all_items)]

def candidate_regions(image, limit=6, include_icons=False):
    """Find compact flat-color panels (common buttons/tabs) at low resolution.
    OCR is run on these regions at higher resolution, rather than attempting
    to infer text from colors or guessing coordinates.
    """
    small=image.copy()
    small.thumbnail((340,240),Image.Resampling.BILINEAR)
    small=small.quantize(colors=20)
    w,h=small.size; pixels=list(small.get_flattened_data() if hasattr(small,"get_flattened_data") else small.getdata()); visited=bytearray(w*h)
    scale_x=image.width/w;scale_y=image.height/h
    candidates=[]
    for i in range(w*h):
        if visited[i]:continue
        visited[i]=1; color=pixels[i]; stack=[i]
        left=right=i%w; top=bottom=i//w; count=0
        while stack:
            j=stack.pop();x=j%w;y=j//w;count+=1
            left=min(left,x);right=max(right,x);top=min(top,y);bottom=max(bottom,y)
            for k in (j-1 if x else -1,j+1 if x<w-1 else -1,j-w if y else -1,j+w if y<h-1 else -1):
                if k>=0 and not visited[k] and pixels[k]==color:
                    visited[k]=1;stack.append(k)
        rw=right-left+1;rh=bottom-top+1
        pw=rw*scale_x;ph=rh*scale_y
        fill=count/(rw*rh)
        panel=(24<=pw<=image.width*.75 and 16<=ph<=image.height*.4 and .75<=pw/ph<=15 and fill>=.45)
        glyph=(include_icons and 14<=pw<=min(125,image.width*.3) and 14<=ph<=min(125,image.height*.3)
               and .55<=pw/ph<=1.8 and .13<=fill<=.95)
        if not panel and not glyph:continue
        pad=max(4,round(ph*.17 if panel else ph*.3))
        r=(max(0,round(left*scale_x)-pad),max(0,round(top*scale_y)-pad),
           min(image.width,round((right+1)*scale_x)+pad),min(image.height,round((bottom+1)*scale_y)+pad))
        # Large panels often contain a whole form, not a button. Keep compact
        # candidates competitive so the limited list does not miss icons.
        score=(1.6 if glyph else 1.0)*math.sqrt(count)*(1.0+min(1.0,fill))/(1.0+(pw*ph)/(image.width*image.height*.06+1))
        candidates.append((score,r))
    candidates.sort(reverse=True)
    out=[]
    for _,r in candidates:
        if not any(rect_close(r,x) and overlapping_rect(r,x,.72) for x in out):out.append(r)
        if len(out)>=limit:break
    return out

def glyph_regions(image, limit=18):
    """Contrast components for line/transparent icons; geometry only, never labels.

    Detect edges on a higher-resolution image than the flat-panel scan. A
    small dilation joins adjacent anti-aliased strokes, not distant controls.
    Bounds are mapped to original physical pixels; candidates are preview-only.
    """
    small=image.convert("RGB")
    small.thumbnail((760,560),Image.Resampling.LANCZOS)
    if min(small.size)<5:return []
    w,h=small.size; sx=image.width/w;sy=image.height/h
    masks=[]
    for band in small.split():
        masks.append(ImageChops.difference(band.filter(ImageFilter.MaxFilter(3)),band.filter(ImageFilter.MinFilter(3))))
    edges=ImageChops.lighter(ImageChops.lighter(masks[0],masks[1]),masks[2])
    # Fixed minimum contrast suppresses JPEG noise and faint background texture.
    mask=bytearray(edges.point(lambda p: 1 if p>=35 else 0).filter(ImageFilter.MaxFilter(3)).tobytes())
    candidates=[]
    for i in range(w*h):
        if not mask[i]:continue
        mask[i]=0;stack=[i];l=r=i%w;t=b=i//w;n=0
        while stack:
            j=stack.pop();x=j%w;y=j//w;n+=1
            l=min(l,x);r=max(r,x);t=min(t,y);b=max(b,y)
            for k in (j-1 if x else -1,j+1 if x<w-1 else -1,j-w if y else -1,j+w if y<h-1 else -1):
                if k>=0 and mask[k]:mask[k]=0;stack.append(k)
        pw=(r-l+1)*sx;ph=(b-t+1)*sy
        if not (10<=pw<=min(120,image.width*.4) and 8<=ph<=min(120,image.height*.4) and .32<=pw/ph<=3.1):continue
        density=n/((r-l+1)*(b-t+1))
        if density<.11:continue
        # Penalize big solid patches and unbounded lines; favor well-formed compact shapes.
        score=math.sqrt(n)*min(pw,ph)/max(pw,ph)*(1.15 if density<=.85 else .85)
        pad=max(4,round(min(pw,ph)*.10))
        rect=(max(0,round(l*sx)-pad),max(0,round(t*sy)-pad),min(image.width,round((r+1)*sx)+pad),min(image.height,round((b+1)*sy)+pad))
        candidates.append((score,rect))
    # Spatial diversity: a dense toolbar must not consume every candidate.
    # Rank the strongest component of each 4x3 cell first; then fill remaining.
    cells={}
    for score,rect in sorted(candidates,reverse=True):
        cx=(rect[0]+rect[2])//2;cy=(rect[1]+rect[3])//2
        cell=(min(3,int(4*cx/image.width)),min(2,int(3*cy/image.height)))
        cells.setdefault(cell,[]).append((score,rect))
    out=[]
    depth=0
    while len(out)<limit:
        layer=sorted((items[depth] for items in cells.values() if len(items)>depth),reverse=True)
        if not layer:break
        for _,r in layer:
            if not any(overlapping_rect(r,old,.8) and rect_close(r,old) for old in out):out.append(r)
            if len(out)>=limit:break
        depth+=1
    return out


def ocr_tiles(size):
    """Overlapping viewport tiles expose tiny borderless/dense text without guessing a target."""
    w,h=size
    if w<480 or h<300:return []
    # 12% overlap keeps complete text near tile seams.
    dx,dy=round(w*.06),round(h*.06)
    return [(x0,y0,x1,y1) for y0,y1 in ((0,h//2+dy),(h//2-dy,h))
            for x0,x1 in ((0,w//2+dx),(w//2-dx,w))]


def region_ocr(crop):
    panels=candidate_regions(crop)
    # Free-form applications may have no flat buttons at all. Keep a bounded
    # set of overlapping high-resolution tiles, reserved beyond panel crops.
    tiles=ocr_tiles(crop.size) if crop.width>=1200 or len(panels)<3 else []
    # Eight crops at most; don't starve the other halves of the viewport.
    regions=[(r,False) for r in panels[:8-len(tiles)]]+[(r,True) for r in tiles]
    def read_region(pair):
        ordinal,(box,tile)=pair
        x0,y0,x1,y1=box
        patch=crop.crop(box)
        scale=max(1,min(2,2000/patch.width,1500/patch.height)) if tile else max(1,min(3,180/patch.height,2000/patch.width))
        if scale>1:patch=patch.resize((round(patch.width*scale),round(patch.height*scale)),Image.Resampling.LANCZOS)
        sx=patch.width/(x1-x0);sy=patch.height/(y1-y0)
        try:rows=probe(0,patch).get("ocr",[])
        except Exception:return []
        result=[]
        for item in rows:
            r=item.get("rect")
            if not isinstance(r,list) or len(r)!=4:continue
            if item.get("role")=="line":
                item=dict(item,role="region")
            r2=[round(r[0]/sx)+x0,round(r[1]/sy)+y0,round(r[2]/sx)+x0,round(r[3]/sy)+y0]
            if valid_rect(r2,box):
                # A cut word/line at an internal seam is not reliable text;
                # the overlapping neighboring tile can see the intact label.
                if tile and ((x0>0 and r2[0]<=x0+3) or (y0>0 and r2[1]<=y0+3) or
                             (x1<crop.width and r2[2]>=x1-3) or (y1<crop.height and r2[3]>=y1-3)):continue
                item=dict(item)
                if type(item.get("line_id")) is int:item["line_id"]=(ordinal+1)*10000+item["line_id"] # crop-local line IDs must not bridge crops
                result.append(dict(item,rect=r2))
        return result
    with ThreadPoolExecutor(max_workers=3) as pool:
        return [item for batch in pool.map(read_region,enumerate(regions)) for item in batch]

def inspect_frame(hwnd, image, box, only_uia=False, deep=False):
    st=time.perf_counter()
    try:
        crop=None if only_uia else image.crop(box)
        data=probe(hwnd,crop)
        if deep and crop is not None:
            data["ocr"]=region_ocr(crop)+list(data.get("ocr") or [])
        return make_targets(data,box), list(data.get("errors") or []), time.perf_counter()-st
    except Exception as e:
        return [],["本地识屏不可用："+str(e)],time.perf_counter()-st

def merge_targets(seed,extra):
    """Merge new observations with stable local IDs; deduplicate same-source geometry."""
    merged=[dict(t) for t in seed]
    for item in extra:
        duplicate=next((i for i,t in enumerate(merged) if t["source"]==item["source"] and canonical(t["text"])==canonical(item["text"]) and rect_close(t["rect"],item["rect"]) and same_observed_control(t,item)),None)
        if duplicate is None:merged.append(dict(item))
        elif item["source"]=="ocr" and item["role"]=="region" and merged[duplicate]["role"]=="line":
            # A localized region is better click evidence than a whole OCR line.
            merged[duplicate]=dict(item)
        if len(merged)>=MAX_TARGETS:break
    return [dict(t,id=("U" if t["source"]=="uia" else "O")+str(i+1)) for i,t in enumerate(merged)]

def augment_regions(image,box,seed):
    start=time.perf_counter()
    try:
        extra=make_targets({"ocr":region_ocr(image.crop(box))},box)
        return merge_targets(seed,extra),[],time.perf_counter()-start
    except Exception as exc:return seed,["局部 OCR 未完成："+str(exc)[:120]],time.perf_counter()-start

def inspect_for_action(hwnd,image,box,goal,history=(),step=None,cancelled=lambda:False):
    """Escalate UIA -> full OCR -> local crop OCR. Never repeat the full UIA scan."""
    timings={}
    targets,errors,seconds=inspect_frame(hwnd,image,box,only_uia=True)
    timings["控件"]=seconds
    result=({"action":"type","text":step["text"],"reason":"明确的文字输入"} if step and step["kind"]=="type" else exact_plan(goal,targets,history))
    source="Windows UIA"
    if result is not None or cancelled():return targets,errors,timings,result,source
    ocr,errs,seconds=inspect_frame(0,image,box,deep=False)
    timings["全窗OCR"]=seconds
    targets=merge_targets(targets,ocr);errors+=errs
    result=exact_plan(goal,targets,history)
    source="Windows UIA/OCR"
    if result is not None or cancelled():return targets,errors,timings,result,source
    # Small named controls may need crop enlargement. More complex workflows
    # can plan from the observed tree first and request regions only if needed.
    if single_control_goal(goal) or not targets:
        targets,errs,seconds=augment_regions(image,box,targets)
        timings["局部OCR"]=seconds;errors+=errs
        result=exact_plan(goal,targets,history)
    return targets,errors,timings,result,source

def exact_click(goal, targets, history=()):
    """A literal one-click goal can bypass the model only for one unique match."""
    m=re.fullmatch(r"(?:请\s*)?(?:点击|单击)\s*(?:按钮\s*)?(.+?)(?:\s*按钮)?[。！!]?\s*",goal.strip())
    if not m: return None
    label=canonical(m.group(1))
    if not label or len(label)>45 or any(c in label for c in ("，",",","；",";","然后","并且","再点击","并点击")):
        return None
    if history:
        return {"action":"done","reason":"单次点击已执行，请检查结果。","verified":False}
    matches=[t for t in targets if canonical(t["text"])==label and (t["source"]=="ocr" or t["role"] in INTERACTIVE)]
    if not matches:
        equivalents=ALIASES.get(label,())
        matches=[t for t in targets if canonical(t["text"]) in tuple(canonical(v) for v in equivalents) and (t["source"]=="ocr" or t["role"] in INTERACTIVE)]
    # Prefer UIA only when it refers to the same physical observation.
    # An independent second OCR match is ambiguous, not a reason to ignore it.
    chosen=unique_observed_control(matches)
    if not chosen or chosen["source"]=="ocr" and chosen["role"]=="line":return None
    return {"action":"click","target":chosen["id"],"reason":"本地识屏精确匹配："+chosen["text"]}


# Small bilingual equivalents used only for explicit, single-control commands.
ALIASES = {"保存":("save",), "取消":("cancel",), "帮助":("help",), "应用":("apply","apply changes"),
           "确定":("ok",), "重新连接":("重连","reconnect","retry connection"), "关闭":("close",), "下一步":("next",), "上一步":("back",), "搜索":("search",)}
def exact_input(goal, targets, history=()):
    m=re.fullmatch(r"(?:请\s*)?(?:在当前(?:编辑框|输入框)\s*)?输入\s*[“\"‘'](.{1,500})[”\"’'](?:[，,]?\s*(?:文字出现后)?停止)?[。]?",goal.strip(),re.S)
    if not m:return None
    if history:return {"action":"done","reason":"单次文字输入已执行，请核对实际结果。","verified":False}
    return {"action":"type","text":m.group(1),"reason":"用户明确要求输入指定文字"}

def exact_plan(goal, targets, history=()):
    return exact_click(goal,targets,history) or exact_input(goal,targets,history)


def single_control_goal(goal):
    g=canonical(goal)
    if any(x in g for x in ("然后","接着","再点击","并输入","输入","滚动","快捷键","then","type","scroll")):
        return False
    return any(x in g for x in ("点击","单击","打开","选择","保存","保留","应用","帮助","取消","关闭","open","click","choose","save","apply","help","cancel","keep"))

def _target_terms(label):
    l=canonical(label)
    if not l:return set()
    terms={l}
    for chinese, english in ALIASES.items():
        if l==canonical(chinese) or l in tuple(canonical(v) for v in english):
            terms.add(canonical(chinese)); terms.update(canonical(v) for v in english)
    return terms

def goal_excludes_target(goal,label):
    g=canonical(goal)
    return any(re.search(r"(?:不要|别|不许|禁止|勿|不点击|不选|donot|don't|not|never)(?:(?:点击|单击|选择|按下|打开|进入|click|choose|select|open))?"+re.escape(term),g) for term in _target_terms(label))

def goal_supports_target(goal, label):
    # Only automatically trust text planner button clicks with positive textual evidence.
    # Negated or semantically inferred targets require a preview.
    g=canonical(goal);terms=_target_terms(label)
    if goal_excludes_target(goal,label):return False
    return any(term and term in g for term in terms)

def select_targets(goal,targets,limit=32):
    g=canonical(goal)
    def rank(t):
        label=canonical(t.get("text",""))
        match=bool(label and any(x in g for x in _target_terms(label))) or bool(g and g in label)
        native=t.get("source")=="uia" and t.get("role") in INTERACTIVE
        return (int(match),int(t.get("focused",False)),int(native and bool(t.get("invokable") and t.get("runtime_id"))),
                int(native or bool(t.get("scroll_vertical"))),int(not t.get("clipped")),int(t.get("role") in ("region","phrase","line")),int(bool(label)))
    # Same exact label and physical control may be reported by UIA and OCR.
    # Group aliases with agreeing geometry, but retain genuinely distinct
    # locations so the planner cannot confuse a duplicate label with uniqueness.
    groups={}
    for t in targets:
        label=canonical(t.get("text",""))
        groups.setdefault(min(_target_terms(label)) if label else "#"+str(t["id"]),[]).append(t)
    ranked=[]
    for items in groups.values():
        for group in control_groups(items):
            ranked.append(max(group,key=rank))
    return sorted(ranked,key=rank,reverse=True)[:limit]


def target_payload(goal,targets):
    items=select_targets(goal,targets)
    # Coordinates are evidence for disambiguation, not model-generated action coordinates.
    result=[]
    for t in items:
        x0,y0,x1,y1=t["rect"]
        item={"id":t["id"],"role":t["role"],"label":t["text"][:64],"source":t["source"],
              "center":[(x0+x1)//2,(y0+y1)//2]}
        if t["focused"]:item["focused"]=True
        if t.get("value"):item["value"]=t["value"][:100]
        if t.get("automation_id"):item["automation_id"]=t["automation_id"][:40]
        if t.get("scroll_vertical"):item.update(scroll_vertical=True,scroll_v_percent=t["scroll_v_percent"])
        result.append(item)
    return result

def chat_evidence(targets, limit=45):
    major={"region","line","Button","MenuItem","Edit","TabItem","Text","Document","Hyperlink","ComboBox","CheckBox"}
    ordered=sorted(targets,key=lambda x:(x.get("role") in major, len(x.get("text",""))),reverse=True)
    labels=[];seen=set()
    for item in ordered:
        value=item.get("text","").strip()
        # Preserve Latin words; remove spacing introduced between CJK glyphs.
        value=re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff：，。！？])","",value)
        value=re.sub(r"(?<=[：，。！？])\s+(?=[\u3400-\u9fff])","",value)
        norm=canonical(value)
        if not norm or norm in seen:continue
        if item.get("role") not in major and (len(norm)==1 or any(norm in x for x in seen)):continue
        seen.add(norm);labels.append(value[:100])
        if len(labels)>=limit:break
    return labels

def evidence_answer(question, targets):
    """Answer explicit visible field/button questions without generative guessing.
    This is read-only: a matching visible button is never clicked here.
    """
    labels=chat_evidence(targets)
    clauses=[x.strip() for x in re.split(r"[？?。；;]",question) if x.strip()]
    answers=[]
    for clause in clauses:
        q=canonical(clause)
        if q in ("简短回答","请简短回答","直接回答","请直接回答"):continue
        if not q:continue
        found=[]
        if any(x in q for x in ("是什么","多少","怎么样","如何","什么状态")):
            for text in labels:
                m=re.fullmatch(r"([^:：]{1,35})[:：]\s*(.{1,80})",text)
                if m and canonical(m.group(1)) in q:
                    found.append(m.group(1)+"："+m.group(2))
            if len(set(found))==1:
                answers.append(found[0]);continue
        if any(x in q for x in ("哪个按钮","哪一个按钮","点哪里","点击哪里","哪个控件")):
            options={}
            for t in targets:
                if t.get("role") not in ("Button","MenuItem","Hyperlink","TabItem","region"):continue
                text=t.get("text","");norm=canonical(text)
                if len(norm)>1 and norm in q:
                    options.setdefault(norm,[]).append(t)
            if len(options)==1:
                label,items=next(iter(options.items()))
                locations=[]
                for item in items:
                    if not any(rect_close(item["rect"],x) for x in locations):locations.append(item["rect"])
                if len(locations)==1:
                    answers.append("可选择屏幕上的“"+label+"”按钮。");continue
        # Unknown clause: use the model rather than invent a deterministic answer.
        return None
    return "\n".join(answers) if answers else None

def focused_edit(targets):
    return unique_observed_control([t for t in targets if t["source"]=="uia" and t.get("editable",t["role"]=="Edit") and t["focused"]]) is not None


def focused_empty_edit(targets):
    """Confirmed blank field, not simply a provider that does not expose ValuePattern."""
    fields=[t for t in targets if t.get("source")=="uia" and t.get("editable") and t.get("focused")]
    return bool(fields and unique_observed_control(fields) and all(t.get("value_known") and not t.get("value","").strip() for t in fields))

def vision_image(image, box, limit=896):
    crop=image.crop(box)
    crop.thumbnail((limit,limit),Image.Resampling.LANCZOS)
    return png_b64(crop),crop.size

def resolve_action(result, targets, box, vision=False):
    if not isinstance(result,dict):
        raise ValueError("模型没有返回 JSON 对象")
    action=dict(result)
    # Internal flags are derived from observed native data, never model input.
    action.pop("native_scroll",None)
    kind=action.get("action")
    if kind in ("click","scroll","move","double_click","right_click","drag"):
        found=next((t for t in targets if t["id"]==action.get("target")),None)
        if found:
            if found["source"]=="uia" and found["role"] not in INTERACTIVE and kind in ("click","double_click","right_click","drag"):
                raise ValueError("目标不是可点击控件")
            r=found["rect"]
            action["x"],action["y"]=(r[0]+r[2])//2,(r[1]+r[3])//2
            action["evidence"] = found
            native_scroll=kind=="scroll" and can_scroll(found,action.get("amount"))
            if native_scroll:action["native_scroll"]=True
            if found.get("source")=="region" or found.get("label_origin") in ("unlabeled","labeled_by") and not native_scroll or found.get("clipped"):
                action["manual_only"]=True
            if kind=="scroll" and found.get("scroll_vertical") and not native_scroll:
                raise ValueError("原生滚动方向无确认进展或已到边界")
            if kind=="scroll" and not native_scroll:action["manual_only"]=True
            if kind in ("click","double_click","right_click","drag") and found.get("text"):
                same_label=[t for t in targets if canonical(t.get("text","")) in _target_terms(found["text"]) and (t["source"]=="ocr" or t["role"] in INTERACTIVE)]
                if len(control_groups(same_label))!=1:action["manual_only"]=True
            if kind=="drag":
                dest=next((t for t in targets if t["id"]==action.get("destination")),None)
                if not dest:raise ValueError("拖拽必须选择真实的起点和终点目标")
                r2=dest["rect"]
                action["to_x"],action["to_y"]=(r2[0]+r2[2])//2,(r2[1]+r2[3])//2
                action["destination_evidence"]=dest
        elif vision:
            if kind=="drag":raise ValueError("没有可靠拖拽起点及终点，不执行")
            x,y=action.get("x"),action.get("y")
            if type(x) is not int or type(y) is not int or not (0<=x<=1000 and 0<=y<=1000):
                raise ValueError("视觉模型未返回明确的 0～1000 整数坐标，拒绝猜测")
            x0,y0,x1,y1=box
            action["x"]=x0+min(x1-x0-1,round(x*(x1-x0-1)/1000))
            action["y"]=y0+min(y1-y0-1,round(y*(y1-y0-1)/1000))
            action["manual_only"]=True
            action["unverified_coordinates"]=True
        else:
            raise ValueError("模型未选择有效控件 ID，拒绝猜测像素坐标")
    elif kind=="type":
        if not isinstance(action.get("text"),str):raise ValueError("输入文字格式错误")
        if not focused_edit(targets):
            action["manual_only"]=True
    elif kind in ("key","key_tap","key_hold"):
        if not isinstance(action.get("keys"),list):raise ValueError("按键格式错误")
        if vision:action["manual_only"]=True
    elif kind not in ("done","error","vision"):
        raise ValueError("不支持的模型动作")
    return action

def screen_still_matches(old, new, action):
    if old.size!=new.size:return False
    if action.get("action")=="native_state":
        return valid_desired_state(action.get("state_op"),action.get("desired_state")) and state_value(action.get("evidence",{}),action.get("state_op")) is not None
    if action.get("native_scroll") and action.get("action")=="scroll":
        return can_scroll(action.get("evidence",{}),action.get("amount"))
    if action.get("action") not in ("click","scroll","move","double_click","right_click","drag"):return True
    x,y=action["x"],action["y"]
    r=action.get("evidence",{}).get("rect")
    if r:
        box=(max(0,r[0]),max(0,r[1]),min(old.width,r[2]),min(old.height,r[3]))
    else:
        box=(max(0,x-30),max(0,y-30),min(old.width,x+30),min(old.height,y+30))
    if box[2]<=box[0] or box[3]<=box[1]:return False
    diff=ImageChops.difference(old.crop(box).convert("RGB"),new.crop(box).convert("RGB"))
    def changed_region(d):
        if sum(ImageStat.Stat(d).mean)/3>14:return True
        # A tiny high-contrast changed glyph should stop a stale click even
        # when its mean over a large button is low. Ignore individual pixels.
        if d.width<16 or d.height<16:return False
        for i in range(4):
            for j in range(4):
                patch=d.crop((i*d.width//4,j*d.height//4,(i+1)*d.width//4,(j+1)*d.height//4))
                if sum(ImageStat.Stat(patch).mean)/3>28:return True
        return False
    changed=changed_region(diff)
    if changed:return False
    def stable_context(evidence,bounds):
        if evidence.get("source")!="region" and evidence.get("label_origin") not in ("unlabeled","labeled_by"):return True
        # An anonymous icon can retain identical pixels while its row or menu
        # changes meaning. Require its immediate surroundings to remain stable.
        l,t,r,b=bounds
        pad=max(26,min(64,max(r-l,b-t)))
        context=(max(0,l-pad),max(0,t-pad),min(old.width,r+pad),min(old.height,b+pad))
        delta=ImageChops.difference(old.crop(context).convert("RGB"),new.crop(context).convert("RGB"))
        return not changed_region(delta)
    if not stable_context(action.get("evidence",{}),box):return False
    if action.get("action")=="drag":
        dest=action.get("destination_evidence",{}).get("rect")
        if not dest:return False
        r=(max(0,dest[0]),max(0,dest[1]),min(old.width,dest[2]),min(old.height,dest[3]))
        if r[2]<=r[0] or r[3]<=r[1]:return False
        delta=ImageChops.difference(old.crop(r).convert("RGB"),new.crop(r).convert("RGB"))
        return not changed_region(delta) and stable_context(action.get("destination_evidence",{}),r)
    return True
