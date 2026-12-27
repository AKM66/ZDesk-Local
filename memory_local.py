"""Bounded, local conversation continuity; no screen captures, voice audio or file contents."""
import file_permissions as permissions
import json, os, re
from pathlib import Path
ROOT=permissions.state_root()
FILE=ROOT / "conversation.json"
NOTES=ROOT / "preferences.json"
SENSITIVE=re.compile(r"密码|口令|验证码|密钥|身份证|银行卡|password|api[_ -]?key|access[_ -]?token|secret",re.I)

def _load_raw(path=FILE):
    try:
        data=json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data,list):return []
        return [m for m in data if isinstance(m,dict) and m.get("role") in ("user","assistant") and isinstance(m.get("content"),str)][-40:]
    except (ValueError,OSError,TypeError):return []

def load(path=FILE):
    data=_load_raw(path)
    # Persisted turns came only from ordinary chat. If an older version
    # misrouted an action/state query into chat, do not feed its unsupported
    # answer back into the model or present it as genuine task history.
    import visual_agent
    import task_local
    clean=[]
    prev=None
    for m in data:
        if m["role"]=="assistant" and prev is not None and (
            visual_agent.request(prev) is not None or task_local.route_intent(prev)=="action"):
            clean.append({"role":"assistant","content":"【已纠正的旧版回复】此消息来自普通文字模型，没有实际启动、控制或读取目标窗口。原来的任务状态没有真实证据，不应当作数据。"})
        else:clean.append(m)
        prev=m["content"] if m["role"]=="user" else None
    return clean

def store_turn(user, answer, path=FILE):
    if not user or not answer or SENSITIVE.search(user+" "+answer):return
    path=Path(path)
    data=_load_raw(path)+[{"role":"user","content":user[:2000]},{"role":"assistant","content":answer[:5000]}]
    permissions.require_internal(path);permissions.require_internal(path.with_suffix(".tmp"))
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(data[-40:],ensure_ascii=False),encoding="utf-8")
    temp.replace(path)

def clear(path=FILE):
    path=Path(path)
    permissions.require_internal(path)
    if path.exists():path.unlink()

def preferences(path=NOTES):
    try:
        data=json.loads(Path(path).read_text(encoding="utf-8"))
        return [x[:250] for x in data if isinstance(x,str)][-24:] if isinstance(data,list) else []
    except (OSError,ValueError):return []

def remember(message,path=NOTES):
    match=re.fullmatch(r"(?:请)?记住[：:，, ]*(.{1,250})",message.strip(),re.S)
    if not match:return None
    note=match[1].strip()
    if SENSITIVE.search(note):return "这类敏感信息不会写入长期记忆。"
    data=preferences(path)
    if note not in data:data.append(note)
    path=Path(path);permissions.require_internal(path);permissions.require_internal(path.with_suffix(".tmp"));path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(".tmp");temp.write_text(json.dumps(data[-24:],ensure_ascii=False),encoding="utf-8");temp.replace(path)
    return "已保存到本地偏好："+note

def clear_preferences(path=NOTES):
    clear(path)
