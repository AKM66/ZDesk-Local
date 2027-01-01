"""Verified WeChat search -> draft -> confirmation -> send -> fresh reply loop.

Only the Desktop backend may dispatch physical inputs. Every click points to
an observed current rectangle. No retry after possibly-dispatched input.
Only newly observed incoming chat bubbles can trigger a next draft.
"""
from dataclasses import dataclass
from difflib import SequenceMatcher
import time
from PIL import ImageChops,ImageStat
import wechat_ui_local as ui
from desktop_control_local import ControlBlocked,Reobserve,PossiblyDispatched

@dataclass(frozen=True)
class Result:
    outcome:str
    message:str
    sent:int=0

def _checked(name,expected):
    return ui.normalize(name)==ui.normalize(expected)

def _header(obs,recipient,full=None):
    h=ui.observe_header(obs.frame,obs.box,recipient)
    if not h:return None
    label=h.get("full_title") or h.get("text")
    if full is not None and not _checked(label,full):return None
    return h

def _label(h):return h.get("full_title") or h.get("text")

def _fresh(desktop,reader,attempts=6,interval=.2,label="控件"):
    for i in range(attempts):
        if desktop.stop():raise ControlBlocked("任务已停止")
        obs=desktop.observe();value=reader(obs)
        if value:return obs,value
        if i+1<attempts:time.sleep(interval)
    raise ControlBlocked("当前真实画面未取得一致的"+label+"证据")

def _step(desktop,reader,dispatch,attempts=3,label="控件"):
    """Reobserve only before a known undispatched action. Never replay unknown."""
    for _ in range(attempts):
        obs,value=_fresh(desktop,reader,label=label)
        try:dispatch(obs,value);return value
        except Reobserve:continue
    raise ControlBlocked("真人接管或控件连续变化，未执行此步骤")

def open_contact(desktop,recipient,progress):
    progress("正在读取微信当前真实窗口及聊天标题")
    first=desktop.observe();header=_header(first,recipient)
    if header:
        _,second=_fresh(desktop,lambda o:_header(o,recipient,_label(header)),label="聊天标题")
        return _label(second)
    open_item=getattr(desktop,"open_named_item",None)
    if open_item and open_item(recipient):
        try:
            _,verified=_fresh(desktop,lambda o:_header(o,recipient),attempts=3,label="列表导航后的聊天标题")
            _,second=_fresh(desktop,lambda o:_header(o,recipient,_label(verified)),label="聊天标题")
            return _label(second)
        except ControlBlocked:
            if desktop.stop():raise
            progress("列表入口未证明进入目标会话，重新观察并使用搜索")
            first=desktop.observe()
    progress("识别微信真实搜索框")
    # A pre-existing exact query is permitted; an unrelated active field is
    # not overwritten (so Ctrl+A never guesses the focused widget).
    query=ui.observe_query(first.frame,first.box,recipient)
    if not query:
        placeholder=_step(desktop,lambda o:ui.observe_search_placeholder(o.frame,o.box),lambda o,v:desktop.click(o,v["rect"],"搜索框"),label="搜索框")
        progress("已点击搜索，核验真实空搜索输入区")
        _step(desktop,lambda o:ui.observe_search_active(o.frame,o.box,placeholder),lambda o,v:desktop.type(o,recipient),label="已聚焦的空搜索框")
        _fresh(desktop,lambda o:ui.observe_query(o.frame,o.box,recipient),attempts=5,interval=.35,label="搜索文字")
    progress("从真实联系人区域查找唯一匹配昵称")
    candidate=None
    if not open_item or not open_item(recipient):
        def find(o):
            if not ui.observe_query(o.frame,o.box,recipient):return None
            return ui.observe_contact(o.frame,o.box,recipient) or ui.observe_closest_contact(o.frame,o.box,recipient)
        candidate=_step(desktop,find,lambda o,v:desktop.click(o,v["rect"],"联系人"),label="唯一或明显最接近的联系人")
    if candidate and candidate.get("names"):
        def resolved(o):
            header=ui.observe_header(o.frame,o.box)
            return header if header and _label(header) in candidate["names"] else None
        _,first=_fresh(desktop,resolved,label="候选联系人实际聊天标题")
        _,second=_fresh(desktop,lambda o:_header(o,_label(first),_label(first)),label="实际聊天全名")
        return _label(second)
    _,header1=_fresh(desktop,lambda o:_header(o,recipient),attempts=6,interval=.35,label="聊天标题")
    full=_label(header1)
    _,header2=_fresh(desktop,lambda o:_header(o,recipient,full),label="聊天标题")
    if not _checked(_label(header2),full):raise ControlBlocked("聊天标题不一致，未输入正文")
    progress("已进入并独立回读正确聊天的真实标题")
    return full

def _composer(obs,recipient,full):
    header=_header(obs,recipient,full)
    if not header:return None
    send=ui.observe_send(obs.frame,obs.box)
    if not send:return None
    comp=ui.composer_region(obs.frame,obs.box,header,send)
    return (header,send,comp) if comp else None

def _empty_composer(obs,recipient,full):
    parts=_composer(obs,recipient,full)
    if not parts:return None
    header,send,comp=parts
    if comp.get("uniform_patch") and ui.observe_empty(obs.frame,obs.box,comp):return parts
    return None

def _draft_composer(obs,recipient,full,body):
    parts=_composer(obs,recipient,full)
    if not parts:return None
    if ui.observe_draft(obs.frame,obs.box,parts[2],body):return parts
    if hasattr(obs.frame,"crop"):
        line=ui.read_draft_line(obs.frame,obs.box,parts[2])
        if line and line["text"]==ui.normalize(body):return parts
    return None


def _split_glyph_candidate(expected,observed):
    """OCR can split one real CJK glyph into two radicals. This is NOT a
    text correction or proof: it only permits two independent vision reads."""
    if (not isinstance(expected,str) or not isinstance(observed,str) or
            not 2<=len(expected)<=160 or len(observed)!=len(expected)+1 or
            not all("\u3400"<=ch<="\u9fff" for ch in expected+observed)):
        return False
    changes=[op for op in SequenceMatcher(None,expected,observed,autojunk=False).get_opcodes() if op[0]!="equal"]
    return len(changes)==1 and changes[0][0]=="replace" and changes[0][2]-changes[0][1]==1 and changes[0][4]-changes[0][3]==2


def visual_draft_receipt(desktop,obs,parts,recipient,full,body):
    transcribe=getattr(desktop,"transcribe",None)
    if not transcribe or not parts or not hasattr(obs.frame,"crop"):return None
    rect=parts[2]["rect"]
    rows=ui._read(obs.frame,rect,1.25,False)
    expected=ui.normalize(body)
    result=ui._draft_text(rows,expected)
    if not result:return None
    split=SequenceMatcher(None,result[0],expected,autojunk=False).ratio()<.82
    if split:
        if not _split_glyph_candidate(expected,result[0]):return None
        reads=ui._dual(obs.frame,rect,((1.25,False),(2,False)))
        if any(items is None or len(items)!=1 for items in reads):return None
        corroborated=ui._unique_pair(reads,lambda row:ui.normalize(row["text"])==result[0])
        if not corroborated:return None
    image=obs.frame.crop(rect)
    # The transcriber receives only pixels. It never sees the desired body,
    # recipient, OCR guess, previous turns or an instruction to confirm a match.
    if ui.normalize(transcribe(image))!=expected:return None
    fresh=desktop.observe()
    checked=_composer(fresh,recipient,full)
    if not checked or checked[2]["rect"]!=rect or not _visual_unchanged(fresh.frame.crop(rect),image):return None
    if split:
        # A second independent, differently scaled fresh crop must reproduce
        # the exact user-authorized text. Never silently map OCR radicals.
        second=fresh.frame.crop(rect)
        if ui.normalize(transcribe(second.resize((second.width*2,second.height*2))))!=expected:return None
        again=desktop.observe();final=_composer(again,recipient,full)
        if not final or final[2]["rect"]!=rect or not _visual_unchanged(again.frame.crop(rect),image):return None
    return {"verified":True,"rect":rect,"image":image}

def _same_editor_context(before,after,parts):
    # The title and button were each independently OCR-verified on the
    # click frame. Fast blink sampling rechecks their actual pixels and
    # the same exact HWND, version, geometry before trusting that anchor.
    if not hasattr(before.frame,"crop") or not hasattr(after.frame,"crop"):return False
    if before.box!=after.box or before.frame.size!=after.frame.size:return False
    for name in ("hwnd","version","identity"):
        if getattr(before,name,None)!=getattr(after,name,None):return False
    for part in parts[:2]:
        rect=tuple(part["rect"])
        if max(ImageStat.Stat(ImageChops.difference(before.frame.crop(rect),after.frame.crop(rect))).mean)>2:return False
    return True

def _fast_caret(desktop,anchor,parts):
    if not hasattr(anchor.frame,"crop"):return None
    for _ in range(16):
        if desktop.stop():raise ControlBlocked("任务已停止")
        obs=desktop.observe()
        if not _same_editor_context(anchor,obs,parts):return None
        # Cheap local pixel sampling finds the *on* phase of the blinking
        # caret. Only then run the full blank-field/OCR proof.
        if ui._caret_geometry(obs.frame,parts[2]["caret_rect"]) and ui.observe_caret(obs.frame,obs.box,parts[2]):
            return obs
        time.sleep(.055)
    return None

def append_draft(desktop,recipient,full,body,progress):
    def read(o):
        parts=_composer(o,recipient,full)
        line=ui.read_draft_line(o.frame,o.box,parts[2]) if parts else None
        return (parts,line) if line else None
    _,(_,first)=_fresh(desktop,read,label="已有草稿全文")
    obs,(parts,line)=_fresh(desktop,read,label="已有草稿独立回读")
    if line["text"]!=first["text"]:raise ControlBlocked("已有草稿读回不一致")
    rect=tuple(parts[2]["rect"]);original=obs.frame.crop(rect)
    if line["text"]==ui.normalize(body) or line["text"].endswith(" "+ui.normalize(body)):
        return {"verified":True,"rect":rect,"image":original,"effective_body":line["text"]}
    l,t,r,b=line["rect"]
    if r+12>=rect[2]:raise ControlBlocked("草稿行尾不完整，无法定位追加位置")
    y=(t+b)//2
    desktop.click(obs,(r+3,y-4,r+11,y+4),"草稿行尾")
    def at_end(o):
        if not _same_editor_context(obs,o,parts) or not _visual_unchanged(o.frame.crop(rect),original):return None
        caret=ui._caret_geometry(o.frame,(max(rect[0],r-5),max(rect[1],t-15),min(rect[2],r+12),min(rect[3],b+16)))
        return caret if caret and caret[1]<=y<caret[3] else None
    focused,_=_fresh(desktop,at_end,attempts=12,interval=.08,label="已有草稿末尾的输入光标")
    desktop.type(focused," "+body)
    combined=line["text"]+" "+body
    reader=lambda o:_draft_composer(o,recipient,full,combined)
    _fresh(desktop,reader,label="追加后的完整正文")
    end,parts=_fresh(desktop,reader,label="追加后的独立回读")
    progress("已保留原草稿并核验追加结果")
    rect=parts[2]["rect"]
    return {"verified":True,"rect":rect,"image":end.frame.crop(rect),"effective_body":combined}


def prepare_draft(desktop,recipient,full,body,progress,allow_append=True):
    if not isinstance(body,str) or not body.strip() or len(body)>1200 or any(c in body for c in "\r\n\t"):
        raise ControlBlocked("只允许明确的非空单行正文，不猜测或拆分发送")
    existing=desktop.observe()
    if _draft_composer(existing,recipient,full,body):
        obs,parts=_fresh(desktop,lambda o:_draft_composer(o,recipient,full,body),label="已有的相同草稿")
        rect=parts[2]["rect"]
        progress("已独立读回相同草稿，直接复用")
        return {"verified":True,"rect":rect,"image":obs.frame.crop(rect) if hasattr(obs.frame,"crop") else None}
    parts=_composer(existing,recipient,full)
    if parts and hasattr(existing.frame,"crop") and not ui.observe_empty(existing.frame,existing.box,parts[2]):
        receipt=visual_draft_receipt(desktop,existing,parts,recipient,full,body)
        if receipt:return receipt
        if not allow_append:
            raise ControlBlocked("当前已有不同的草稿，已保留原内容；不会追加并直接发送")
        return append_draft(desktop,recipient,full,body,progress)
    anchor=[]
    def click_editor(o,parts):
        x,y=parts[2]["point"];desktop.click(o,(x-5,y-5,x+6,y+6),"空编辑区")
        anchor[:] = [o,parts]
    progress("识别已确认会话中的真实空编辑区")
    _step(desktop,lambda o:_empty_composer(o,recipient,full),click_editor,label="可安全输入的空编辑区")
    progress("核对当前编辑区为空，并快速采样闪烁光标")
    def caret(o):
        parts=_composer(o,recipient,full)
        if parts and ui.observe_caret(o.frame,o.box,parts[2]):return parts
        return None
    focused=_fast_caret(desktop,*anchor) if anchor else None
    sent=False
    if focused:
        try:desktop.type(focused,body);sent=True
        except Reobserve:pass # No input dispatched, require fresh proof.
    if not sent:_step(desktop,caret,lambda o,v:desktop.type(o,body),label="已聚焦编辑区光标")
    # Multiple fresh captures allow a blinking caret to disappear. Never
    # trim any punctuation that might be part of the actual text.
    try:
        _fresh(desktop,lambda o:_draft_composer(o,recipient,full,body),attempts=4,interval=.18)
        obs,parts=_fresh(desktop,lambda o:_draft_composer(o,recipient,full,body),attempts=4,interval=.18)
        receipt={"verified":True,"rect":parts[2]["rect"],"image":obs.frame.crop(parts[2]["rect"]) if hasattr(obs.frame,"crop") else None}
        progress("正文已在真实微信编辑区输入并两次回读，尚未发送")
        return receipt
    except ControlBlocked:
        if desktop.stop():raise
        # OCR can misread a real Chinese glyph. Never silently substitute
        # characters: present the actual fresh edit-area pixels for explicit
        # human verification; if the pixels change afterward do not send.
        def visible(o):
            p=_composer(o,recipient,full)
            return p if p and hasattr(o.frame,"crop") and not ui.observe_empty(o.frame,o.box,p[2]) else None
        obs,parts=_fresh(desktop,visible,attempts=3,label="实际草稿截图")
        receipt=visual_draft_receipt(desktop,obs,parts,recipient,full,body)
        if receipt:return receipt
        rect=parts[2]["rect"]
        progress("已在正确会话输入草稿，OCR文字未完全一致；需你核对实际截图后确认")
        return {"verified":False,"rect":rect,"image":obs.frame.crop(rect)}

def _visual_unchanged(actual,previous):
    if actual is None or previous is None or actual.size!=previous.size:return False
    a,b,c=ImageChops.difference(actual.convert("RGB"),previous.convert("RGB")).split()
    diff=ImageChops.lighter(ImageChops.lighter(a,b),c)
    box=diff.point(lambda x:255 if x>14 else 0).getbbox()
    if box is None:return True
    l,t,r,b=box
    # Only a single isolated blinking vertical caret is allowed to differ.
    return 1<=r-l<=2 and 15<=b-t<=45 and sum(v>14 for v in diff.getdata())<100

def _rows(obs,recipient,full):
    parts=_composer(obs,recipient,full)
    if not parts:return None
    header,send,comp=parts
    return ui.chat_rows(obs.frame,obs.box,header,comp)

def _key(row):
    return row.get("content_key") or row.get("signature") or (row.get("direction"),ui.normalize(row.get("text","")))

def _new_row(rows,before,direction,body=None):
    keys={_key(x) for x in before if x.get("direction")==direction}
    candidates=[x for x in rows if x.get("direction")==direction and _key(x) not in keys and x.get("text") and (body is None or _checked(x["text"],body))]
    if not candidates:return None
    return sorted(candidates,key=lambda x:x["rect"][3])[-1]

def direct_send_allowed(request,full,body,receipt):
    """The explicit command is the authorization, not a second confirmation.
    Never send under a fuzzy recipient, uncertain draft, merged pre-existing
    text or expanded count. The user-authorized generation is scoped to this
    exact recipient and current message; final dispatch still re-observes.
    """
    if (not request.recipient or getattr(request,"error","") or
            not ui._title_matches(full,request.recipient) or
            receipt.get("verified") is not True or
            receipt.get("planned_body")!=body or
            receipt.get("effective_body",body)!=body or
            not isinstance(body,str) or not body.strip() or len(body)>1200 or
            any(c in body for c in "\r\n\t")):
        return False
    if not isinstance(request.rounds,int) or not 1<=request.rounds<=3:return False
    if request.generate:
        return request.body is None and len(body)<=160
    return request.body==body


def _visual_message_text(desktop,obs,bubble):
    text=ui.localized_bubble_text(obs.frame,bubble)
    if text:return text
    transcribe=getattr(desktop,"transcribe",None)
    if not transcribe:return None
    # Never provide expected message content to the visual transcriber.
    # A second independent frame must reproduce the same exact output.
    raw=ui._read(obs.frame,bubble["rect"],2,False)
    if not raw:return None
    value=transcribe(obs.frame.crop(bubble["rect"]))
    return ui.normalize(value) if isinstance(value,str) and value.strip() else None


def send_once(desktop,recipient,full,body,receipt,approve,progress):
    # Confirm exact current routed recipient and literal draft before send.
    if not approve(full,body,receipt):return False,[],False
    progress("收到本次明确发送确认，重新核验实际聊天及草稿")
    before={}
    def ready(o):
        exact=_draft_composer(o,recipient,full,body) if receipt.get("verified") else None
        parts=exact or _composer(o,recipient,full)
        if not parts:return None
        header,send,comp=parts
        if not exact:
            if tuple(comp["rect"])!=tuple(receipt["rect"]) or not _visual_unchanged(o.frame.crop(comp["rect"]),receipt.get("image")):return None
        # Separate the new outgoing message's proof from the OCR quality of
        # old conversation text. Preserve actual bubble fingerprints before
        # the click; use strict whole-history rows only as a fallback.
        outgoing=ui.bubble_shapes(o.frame,o.box,header,comp,"outgoing")
        incoming=ui.bubble_shapes(o.frame,o.box,header,comp,"incoming")
        rows=ui.chat_rows(o.frame,o.box,header,comp) if outgoing is None or incoming is None else None
        return parts,{"outgoing":outgoing,"incoming":incoming,"rows":rows,"identity":getattr(o,"identity",None)}
    def dispatch(o,value):
        nonlocal before
        parts,before=value
        desktop.click(o,parts[1]["rect"],"发送按钮")
    # Any PossiblyDispatched exception escapes; never re-send.
    _step(desktop,ready,dispatch,label="确认后的原收件人、草稿和发送按钮")
    progress("已派发一次发送点击，核验真实消息气泡")
    if not before:return True,{},False
    def verify(o):
        parts=_composer(o,recipient,full)
        if not parts or getattr(o,"identity",None)!=before.get("identity") or not ui.observe_empty(o.frame,o.box,parts[2]):return None
        current=ui.bubble_shapes(o.frame,o.box,parts[0],parts[2],"outgoing")
        candidate=ui.new_bubble_shape(before.get("outgoing"),current)
        if candidate:
            text=_visual_message_text(desktop,o,candidate)
            if text and _checked(text,body):
                return ("pixels",candidate["pixel_key"],candidate["size"],ui.normalize(text))
        if before.get("rows") is not None:
            rows=ui.chat_rows(o.frame,o.box,parts[0],parts[2])
            match=_new_row(rows,before["rows"],"outgoing",body) if rows is not None else None
            if match:return ("ocr",_key(match),ui.normalize(match["text"]))
        return None
    try:
        _,a=_fresh(desktop,verify,attempts=6,interval=.4)
        _,b=_fresh(desktop,verify,attempts=4,interval=.3)
        verified=a==b
        if verified:progress("已两次核验新右侧消息气泡及实际正文")
        return True,before,verified
    except ControlBlocked:return True,before,False

def wait_reply(desktop,recipient,full,before,progress,timeout=90,clock=time.monotonic,sleep=time.sleep):
    deadline=clock()+timeout;first=None
    progress("等待对方真实新回复；没有回复不自行编造")
    while clock()<deadline and not desktop.stop():
        obs=desktop.observe()
        hit=None
        if isinstance(before,dict):
            parts=_composer(obs,recipient,full)
            if parts and getattr(obs,"identity",None)==before.get("identity"):
                shapes=ui.bubble_shapes(obs.frame,obs.box,parts[0],parts[2],"incoming")
                candidate=ui.new_bubble_shape(before.get("incoming"),shapes)
                if candidate:
                    text=_visual_message_text(desktop,obs,candidate)
                    if text:hit={"content_key":candidate["pixel_key"],"text":text}
                if hit is None and before.get("rows") is not None:
                    rows=_rows(obs,recipient,full)
                    if rows is not None:hit=_new_row(rows,before["rows"],"incoming")
        else:
            rows=_rows(obs,recipient,full)
            if rows is not None:hit=_new_row(rows,before,"incoming")
        if hit and first and _key(hit)==_key(first) and _checked(hit["text"],first["text"]):return hit["text"]
        first=hit
        sleep(1.5)
    return None

def run(desktop,request,generate,approve,progress):
    sent=0
    try:
        if not request.recipient or not isinstance(request.rounds,int) or not 1<=request.rounds<=3:
            return Result("blocked","联系人或消息数量不明确，不执行发送")
        full=open_contact(desktop,request.recipient,progress)
        if not ui._title_matches(full,request.recipient):
            return Result("blocked","当前打开的会话与指定联系人不一致，未输入草稿或发送")
        if request.body is None and not getattr(request,"generate",False):
            return Result("awaiting_input","已打开并核验微信聊天「"+full+"」。请回复要发的正文；尚未发送任何消息。")
        rounds=max(1,min(3,int(getattr(request,"rounds",1))))
        body=request.body;incoming=None;previous=None
        for i in range(rounds):
            if desktop.stop():return Result("cancelled","任务停止，未再派发消息。",sent)
            if body is None:
                progress("使用本地模型拟写一条自然简短消息")
                body=generate(incoming,previous)
                if not isinstance(body,str) or not body.strip():
                    return Result("blocked","本地模型未生成可靠正文，未发送下一条。",sent)
            planned_body=body
            receipt=prepare_draft(desktop,full,full,planned_body,progress,allow_append=False)
            receipt["planned_body"]=planned_body
            body=receipt.get("effective_body",planned_body)
            clicked,baseline,verified=send_once(desktop,full,full,body,receipt,approve,progress)
            if not clicked:
                reason=receipt.get("not_sent_reason") or "未获得发送授权"
                return Result("draft_ready","已保留当前草稿，未发送："+str(reason)+"。已核验发送 %d 条。"%sent,sent)
            if not verified:
                return Result("unverified","已派发一次发送点击，但未可靠读回新的同正文右侧气泡；不会重复，不继续自动聊。此前已核验 %d 条。"%sent,sent)
            sent+=1;previous=body;body=None
            if i+1>=rounds:return Result("verified","真实微信已核验发送 %d 条消息。"%sent,sent)
            if getattr(request,"wait_for_reply",True):
                incoming=wait_reply(desktop,full,full,baseline,progress)
                if incoming is None:return Result("verified","已核验发送 %d 条；等待期没有读到可独立核实的新回复，停止继续发送。"%sent,sent)
            else:
                # Independent counted messages: do not wait for or fabricate
                # a reply. Each subsequent draft and send needs its own proof.
                incoming=None
                progress("已核验第 %d/%d 条，继续准备下一条独立消息"%(sent,rounds))
        return Result("verified","已核验发送 %d 条。"%sent,sent)
    except PossiblyDispatched as exc:return Result("unverified",str(exc)+"；没有重复派发。已核验发送 %d 条。"%sent,sent)
    except ControlBlocked as exc:return Result("cancelled" if desktop.stop() else "blocked",str(exc)+"；已核验发送 %d 条。"%sent,sent)
