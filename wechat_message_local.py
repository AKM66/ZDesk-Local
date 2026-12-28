"""Local WeChat message intent/clarification, no model guesses or sending.

The user's exact recipient and text stay in task-local memory. Preparing a
review is separate from sending. No clipboard writes, recipient searches or
GUI inputs are issued by this parser.
"""
from dataclasses import dataclass
import re,time
import task_local as tasks

TTL=300
_PREFIX=re.compile(r"^(?:请(?:你)?(?:帮我|替我)?|帮我|替我|麻烦你|麻烦)\s*")
_NEG=re.compile(r"^(?:不要|别|禁止|不许|怎么|如何|为什么|解释|介绍|只回答|仅回答)")
_CANCEL=re.compile(r"^(?:取消|停止|不用了|算了)(?:发送|发消息|消息|微信消息)?[。！! ]*$")
_BODY_PREFIX=re.compile(r"^(?:消息内容|正文|内容|就发|发送内容|发给他|发给她)\s*(?:[:：]\s*)?",re.S)
_VERB=r"(?:发送|发)(?=\s*(?:(?:一条|条|一个|个|一则|一句)?(?:消息|信息|文字)|(?:一句|一条)|[:：\x22\x27“‘「『]))"
_PATTERNS=(
    re.compile(r"^(?:打开|启动|进入)\s*(?:微信|wechat|weixin)\s*(?:[，,、；;]\s*)?(?:然后|接着|并且|并|再)?\s*(?:给|向|找)\s*(.+?)\s*"+_VERB+r"(.*)$",re.I|re.S),
    re.compile(r"^(?:在|用)?\s*(?:微信|wechat|weixin)\s*(?:中|里)?\s*(?:给|向|找)\s*(.+?)\s*"+_VERB+r"(.*)$",re.I|re.S),
    re.compile(r"^(?:给|向)\s*(.+?)\s*(?:发送|发)\s*(?:条|一条|个|一个)?\s*(?:微信)(.*)$",re.I|re.S),
)
@dataclass(frozen=True)
class Request:
    recipient:str
    body:str|None
    launch:bool
    error:str=""
    generate:bool=False
    rounds:int=1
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
    value=re.sub(r"^(?:一条|条|一个|个|一则|一句)?(?:微信消息|消息|信息|文字)?", "", value,count=1).strip()
    value=re.sub(r"^(?:内容(?:是|为)?|说)\s*", "", value,count=1).strip()
    value=re.sub(r"^[:：]\s*", "", value,count=1)
    if not value or re.fullmatch(r"[。！!？?\s]+",value):return None
    value=_unquote(value)
    return value if value.strip() else None

def _delegated_chat(text):
    return bool(re.fullmatch(r"(?:(?:随便|你自己|你看着|自由)\s*(?:发(?:消息)?|聊)|(?:替我|帮我|和他|和她)\s*聊(?:几句|几条|一会儿|一会|一下))(?:[，,、 ]*(?:替我|帮我|和他|和她)\s*聊(?:几句|几条|一会儿|一会|一下))?[。！! ]*",str(text or "").strip()))
def _validate_body(body):
    if body is None:return ""
    if len(body)>1200 or any(ord(c)<32 and c not in "\n\r\t" for c in body):return "消息正文超出长度或包含不可用字符，请提供普通文本。"
    return ""

def parse(text):
    raw=_PREFIX.sub("",str(text or "").strip(),count=1)
    if not raw or _NEG.search(raw) or re.search(r"(?:不要|别|禁止|不许)\s*(?:发(?:送)?|打开微信)",raw):return None
    # Questions about how it works are not instructions.
    if re.match(r"^(?:你能不能|能不能|能否|是否|可以不可以)",raw) or raw.endswith(("怎么操作","怎么发","如何发送")):return None
    for index,pattern in enumerate(_PATTERNS):
        m=pattern.fullmatch(raw)
        if not m:continue
        recipient=_recipient(m[1])
        if recipient is None:return Request("",None,index==0,"请明确一个微信联系人昵称；不进行群发或同名猜测。")
        body=_body(m[2])
        return Request(recipient,body,index==0,_validate_body(body))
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
