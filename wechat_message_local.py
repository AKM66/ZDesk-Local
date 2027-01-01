"""Local WeChat message intent/clarification, no model guesses or sending.

The user's exact recipient and text stay in task-local memory. Preparing a
review is separate from sending. No clipboard writes, recipient searches or
GUI inputs are issued by this parser.
"""
from dataclasses import dataclass
import re,time
import task_local as tasks

TTL=300
_PREFIX=re.compile(r"^(?:请(?:你)?(?:帮我|替我)?|帮我|替我|麻烦你|麻烦|你帮我|你可以帮我|你能不能帮我|能不能帮我|我想让你)\s*")
_NEG=re.compile(r"^(?:不要|别|禁止|不许|怎么|如何|为什么|解释|介绍|只回答|仅回答)")
_CANCEL=re.compile(r"^(?:取消|停止|不用了|算了)(?:发送|发消息|消息|微信消息)?[。！! ]*$")
_BODY_PREFIX=re.compile(r"^(?:消息内容|正文|内容|就发|发送内容|发给他|发给她)\s*(?:[:：]\s*)?",re.S)
_VERB=r"(?:发送|发)(?=\s*(?:(?:一条|条|一个|个|一则|一句)?(?:消息|信息|文字)|(?:一句|一条)|[:：\x22\x27“‘「『]))"
_PATTERNS=(
    re.compile(r"^(?:打开|启动|进入)\s*(?:微信|wechat|weixin|vx)\s*(?:[，,、；;]\s*)?(?:然后|接着|并且|并|再)?\s*(?:给|向|找)\s*(.+?)\s*"+_VERB+r"(.*)$",re.I|re.S),
    re.compile(r"^(?:在|用)?\s*(?:微信|wechat|weixin|vx)\s*(?:里面|中|里|上)?\s*(?:给|向|找)\s*(.+?)\s*"+_VERB+r"(.*)$",re.I|re.S),
    re.compile(r"^(?:给|向)\s*(.+?)\s*(?:发送|发)\s*(?:条|一条|个|一个)?\s*(?:微信)(.*)$",re.I|re.S),
    re.compile(r"^(?:打开|启动|进入)\s*(?:微信|wechat|weixin|vx)\s*(?:[，,、；;]\s*)?(?:然后|接着|并且|并|再)?\s*(?:给|向)\s*(.+?)\s*发送\s*(.+)$",re.I|re.S),
    re.compile(r"^(?:在|用)?\s*(?:微信|wechat|weixin|vx)\s*(?:里面|中|里|上)?\s*(?:给|向)\s*(.+?)\s*(?:发送|说|告诉)\s*(.+)$",re.I|re.S),
    re.compile(r"^(?:跟|和)\s*(.+?)\s*(?:在|用)\s*(?:微信|wechat|weixin|vx)\s*(?:上|中|里)?\s*(?:说|发消息|发信息|聊天)\s*(.*)$",re.I|re.S),
)
_REVERSE=re.compile(r"^(?:(?:打开|启动|进入)\s*)?(?:在|用)?\s*(?:微信|wechat|weixin|vx)\s*(?:里面|中|里|上)?\s*(?:[，,、；;]\s*)?(?:然后|接着|并且|并|再)?\s*(?:发(?:送)?)(?:一条|条|个|一个)?(?:消息|信息|微信)\s*给\s*(.+?)(?:[，,；;：:]\s*(.+))?$",re.I|re.S)
_MISSING=re.compile(r"^(?:(?:打开|启动|进入)\s*)?(?:在|用)?\s*(?:微信|wechat|weixin|vx)\s*(?:里面|中|里|上)?\s*(?:[，,、；;]\s*)?(?:然后|接着|并且|并|再)?\s*(?:发(?:送)?)(?:一条|条|个|一个)?(?:消息|信息|微信)[。！! ]*$",re.I)

@dataclass(frozen=True)
class Request:
    recipient:str
    body:str|None
    launch:bool
    error:str=""
    generate:bool=False
    rounds:int=1
    wait_for_reply:bool=True
@dataclass(frozen=True)
class Pending:
    recipient:str
    expires:float

def _unquote(value):
    value=value.strip()
    if len(value)>=2 and (value[0],value[-1]) in (("“","”"),("‘","’"),('"','"'),("'","'"),("「","」"),("『","』")):
        return value[1:-1]
    return value

def _recipient(value):
    value=_unquote(value)
    if not 1<=len(value)<=80 or any(ord(c)<32 for c in value) or re.search(r"[，,；;|、\r\n]|(?:和|及|以及)(?:所有|大家|好友)|群发|所有人|所有好友|每个人|全部联系人|^大家$|^他$|^她$|^这个人$",value):
        return None
    return value

def _body(value):
    # Strip the command's message noun, not punctuation in the literal body.
    value=value.strip()
    # A leading delimiter outside quotes separates command and content.
    # Literal punctuation inside quotes is preserved.
    value=re.sub(r"^[，,；;]\s*","",value,count=1)
    value=re.sub(r"^(?:一条|条|一个|个|一则|一句)?(?:微信消息|消息|信息|文字)?", "", value,count=1).strip()
    value=re.sub(r"^[，,；;]\s*","",value,count=1)
    value=re.sub(r"^(?:内容(?:是|为)?|说)\s*", "", value,count=1).strip()
    value=re.sub(r"^[:：]\s*", "", value,count=1)
    if not value or re.fullmatch(r"[。！!？?\s]+",value):return None
    value=_unquote(value)
    return value if value.strip() else None

def _delegated_chat(text):
    return bool(re.fullmatch(r"(?:(?:随便|你自己|你看着|自由)\s*(?:发(?:消息)?|聊(?:几句|几条|两句|一会儿|一下)?)|(?:替我|帮我|和他|和她)\s*聊(?:几句|几条|两句|一会儿|一会|一下))(?:[，,、 ]*(?:替我|帮我|和他|和她)\s*聊(?:几句|几条|两句|一会儿|一会|一下))?(?:就行|即可)?[。！! ]*",str(text or "").strip()))
def _validate_body(body):
    if body is None:return ""
    if len(body)>1200 or any(ord(c)<32 and c not in "\n\r\t" for c in body):return "消息正文超出长度或包含不可用字符，请提供普通文本。"
    return ""

def communication_intent(text):
    """Recognize an explicit communication task even if parsing is incomplete.
    Never downgrade a send/chat request into a successful app-only launch."""
    raw=_PREFIX.sub("",str(text or "").strip(),count=1)
    if not raw or _NEG.search(raw) or re.search(r"^(?:你能不能|能不能|能否|是否|可以不可以)",raw):return False
    if re.search(r"(?:不要|别|禁止|不许)\s*(?:发(?:送)?|打开微信)",raw) or raw.endswith(("怎么操作","怎么发","如何发送")):return False
    return bool(re.search(r"(?:微信|wechat|weixin|vx).*?(?:给|向|跟|和|找).+?(?:发送|发(?:消息|信息|文字|[0-9一二两三四五六七八九十]+条)|随便发|自己发|说|告诉|聊)",raw,re.I)
                or re.search(r"(?:微信|wechat|weixin|vx).*?(?:发(?:送)?).{0,24}(?:消息|信息|文字)\s*给",raw,re.I)
                or re.search(r"^(?:给|向|跟|和).+?(?:微信|wechat|weixin|vx).*(?:发|说|聊)",raw,re.I))

def _send_count(value):
    if not value:return 1
    chinese={"一":1,"二":2,"两":2,"三":3,"四":4,"五":5,"六":6,"七":7,"八":8,"九":9,"十":10}
    if value in chinese:return chinese[value]
    if re.fullmatch(r"[0-9]{1,3}",value):return int(value)
    return None

def parse(text):
    raw=_PREFIX.sub("",str(text or "").strip(),count=1)
    if not raw or _NEG.search(raw) or re.search(r"(?:不要|别|禁止|不许)\s*(?:发(?:送)?|打开微信)",raw):return None
    # Questions about how it works are not instructions.
    if re.match(r"^(?:你能不能|能不能|能否|是否|可以不可以)",raw) or raw.endswith(("怎么操作","怎么发","如何发送")):return None
    # A counted "send" is not a conversation round that waits for a reply.
    # Capture the nickname before the delegation phrase and preserve the count.
    counted=re.fullmatch(r"(?:(?:打开|启动|进入)\s*)?(?:在|用)?\s*(?:微信|wechat|weixin|vx)\s*(?:里面|中|里|上)?\s*(?:[，,、；;]\s*)?(?:然后|接着|并且|并|再)?\s*(?:给|向|跟|和)\s*(.+?)\s*(?:[，,]\s*)?(?:随便|随机|自由|自行|你自己|你看着|帮我随便|替我随便)\s*(?:发|发送)\s*(?:([0-9一二两三四五六七八九十]+)\s*(?:条|句|则|个))?\s*(?:消息|信息|文字|问候)?(?:就行|即可)?[。！! ]*",raw,re.I)
    if counted:
        recipient=_recipient(counted[1]);count=_send_count(counted[2])
        if not recipient:return Request("",None,True,"请明确一个微信联系人昵称；不进行群发或同名猜测。")
        if count is None or not 1<=count<=3:return Request(recipient,None,True,"请明确本次发送 1 到 3 条消息；不会擅自减少或增加数量。")
        return Request(recipient,None,True,"",True,count,False)
    delegation=re.fullmatch(r"(?:(?:打开|启动|进入)\s*)?(?:在|用)?\s*(?:微信|wechat|weixin|vx)\s*(?:里面|中|里|上)?\s*(?:[，,、；;]\s*)?(?:然后|接着|并且|并|再)?\s*(?:给|跟|和|向)\s*(.+?)\s*(?:[，,]\s*)?(?:随便|你自己|替我|帮我|你看着|自动|自主|自由)\s*(?:聊(?:天)?|对话)(?:(?:([0-9一二两三四五六七八九十]+)\s*(?:轮|句|条|次))|几句|几条|几轮|一会儿|一会|一下)?(?:就行|即可)?[。！! ]*",raw,re.I)
    if delegation:
        recipient=_recipient(delegation[1]);count=_send_count(delegation[2]) if delegation[2] else 3
        if not recipient:return Request("",None,True,"请明确一个微信联系人昵称。")
        if count is None or not 1<=count<=3:return Request(recipient,None,True,"请指定 1 到 3 轮自动聊天；不会擅自延长对话。")
        return Request(recipient,None,True,"",True,count,True)
    if _MISSING.fullmatch(raw):
        return Request("",None,True,"请明确要发消息的微信联系人昵称和正文。")
    reverse=_REVERSE.fullmatch(raw)
    if reverse:
        recipient=_recipient(reverse[1]);body=_body(reverse[2] or "")
        if not recipient:return Request("",None,True,"请明确一个微信联系人昵称。")
        if body and _delegated_chat(body):return Request(recipient,None,True,"",True,3)
        return Request(recipient,body,True,_validate_body(body))
    for index,pattern in enumerate(_PATTERNS):
        m=pattern.fullmatch(raw)
        if not m:continue
        recipient=_recipient(m[1])
        if recipient is None:return Request("",None,index==0,"请明确一个微信联系人昵称；不进行群发或同名猜测。")
        body=_body(m[2])
        launch=index in (0,3)
        if body and _delegated_chat(body):return Request(recipient,None,launch,"",True,3)
        # Avoid treating a delegation suffix as part of an actual nickname.
        if re.search(r"(?:随便|随机|你自己|你看着|自行)$",recipient):
            return Request("",None,launch,"请明确联系人、发送数量和内容需求；不会仅打开微信就结束。")
        return Request(recipient,body,launch,_validate_body(body))
    if communication_intent(raw):
        return Request("",None,True,"已理解你要在微信发送或对话，但联系人、消息数量或正文尚未明确；请补充。")
    return None

def pending(request,now=time.monotonic):
    if not request.recipient or request.body is not None or request.error or request.generate:return None
    return Pending(request.recipient,now()+TTL)

def is_cancel(text):return bool(_CANCEL.fullmatch(str(text or "").strip()))

def reply(state,text,now=time.monotonic):
    """Return a fresh draft request, or None for an unrelated new command."""
    if not isinstance(state,Pending) or now()>state.expires:return None
    raw=str(text or "").strip()
    if not raw or is_cancel(raw):return None
    m=_BODY_PREFIX.match(raw)
    if m:
        body=_unquote(raw[m.end():].strip()) or None
    elif _delegated_chat(raw):
        return Request(state.recipient,None,False,"",True,3)
    elif parse(raw) is not None or tasks.route_intent(raw)=="action":
        return None
    else:
        # The last reply asked what to say; a plain response is treated as
        # draft text only. There is never a send action from this state.
        body=_unquote(raw)
    return Request(state.recipient,body,False,_validate_body(body))

def question(request,launch_receipt=""):
    prefix=launch_receipt+"。\n" if launch_receipt else ""
    return prefix+"准备给微信联系人「"+request.recipient+"」发什么内容？请直接回复正文，或输入“消息内容：你好”。尚未发送任何消息。"

def preview(request,launch_receipt="",reason=""):
    prefix=launch_receipt+"。\n" if launch_receipt else ""
    return (prefix+"微信消息发送预览（未发送）\n收件人："+request.recipient+"\n消息正文：\n"+str(request.body)+
            "\n"+(reason+"。" if reason else "")+"请在微信核对真实联系人和正文后发送；不会自动向任何人发送消息。")
