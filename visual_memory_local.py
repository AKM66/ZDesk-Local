"""Bounded local verified visual navigation hints; no raw UI/user data.

Only a successfully completed, explicitly verified session can contribute a
contiguous prefix of low-risk navigation. Each hint requires current unique
control evidence and exact salted before/after state matches. Cache entries
do not confer permissions or prove that a current task completed.
"""
import hashlib,hmac,json,math,os,re,secrets,tempfile,threading,time
from pathlib import Path
import file_permissions as permissions
import memory_local

FILE=permissions.state_root()/"visual_skills.json"
SCHEMA=2
CONTRACT="verified-navigation-v1"
LIMIT=24
MAX_STEPS=18
MAX_BYTES=128000
LIFETIME=14*86400
_LOCK=threading.RLock()
_DIGEST=re.compile(r"[0-9a-f]{64}")
# Deliberately narrower than the visual action policy. No start/finish,
# continue/next, generic entry, confirmation or claim controls.
_SAFE={
    "返回","主页","菜单","查看","详情","练习","训练","每日","日常","任务","模式",
    "训练模式","练习模式","每日任务","日常任务",
    "back","home","menu","view","details","practice","training","daily","task","mode",
    "training mode","practice mode","daily task","daily tasks",
}
_RISK=re.compile(r"密码|验证码|登录|登陆|授权|权限|许可|付款|充值|消费|购买|订单|交易|结算|兑换|转账|提现|删除|清除|覆盖|提交|发送|发布|上传|共享|安装|脚本|命令行|终端|关闭|退出|账号|账户|绑定|验证|password|sign.?in|log.?in|captcha|allow|permission|admin|payment|purchase|checkout|buy|sell|trade|transfer|delete|remove|erase|overwrite|submit|send|publish|upload|share|install|terminal|script|command|quit|exit|account|redeem|confirm|accept|agree",re.I)
_NEGATIVE=re.compile(r"^(?:不要|别|禁止|不许|只回答|仅回答|怎么|如何|为什么|do not\b|don.t\b|never\b|how\b|why\b)",re.I)

def _goal(goal):
    if not isinstance(goal,str) or not 1<=len(goal)<=1000:return None
    goal=goal.strip()
    goal=re.sub(r"^(?:请帮我|请你|帮我)\s*|^请(?=查看|打开|进入|检查|完成|执行|操作|读取)|^please\s+","",goal,flags=re.I).strip()
    goal=goal.rstrip("。！!").strip()
    if not goal or _NEGATIVE.search(goal) or _RISK.search(goal) or memory_local.SENSITIVE.search(goal):return None
    return goal

def safe_label(label,nav_label=None):
    if not isinstance(label,str) or len(label)>75:return ""
    label=nav_label(label) if callable(nav_label) else label.strip()
    if not isinstance(label,str):return ""
    label=label.strip().casefold()
    return label if label in _SAFE and not _RISK.search(label) else ""

def _hash(salt,tag,value):
    return hmac.new(bytes.fromhex(salt),json.dumps([tag,value],ensure_ascii=False,separators=(",",":")).encode(),hashlib.sha256).hexdigest()

def _key(app,goal,salt):
    goal=_goal(goal)
    if not isinstance(app,str) or not 1<=len(app)<=260 or not goal:return None
    return _hash(salt,"goal",[app.casefold(),goal])

def _checked(path):
    path=Path(path)
    actual=permissions.require_internal(path)
    root=permissions.state_root().resolve()
    if path.is_symlink() or actual!=path.absolute() or not actual.is_relative_to(root):raise ValueError("视觉经验缓存必须位于未重定向的应用状态目录")
    return path

def _empty():
    return {"schema":SCHEMA,"contract":CONTRACT,"salt":secrets.token_hex(16),"records":[]}

def _valid_hash(value):
    return isinstance(value,str) and bool(_DIGEST.fullmatch(value))

def _load(path,clock):
    try:
        path=_checked(path)
        with path.open("rb") as f:raw=f.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:return _empty()
        obj=json.loads(raw)
        if not isinstance(obj,dict) or set(obj)!={"schema","contract","salt","records"} or obj["schema"]!=SCHEMA or obj["contract"]!=CONTRACT:return _empty()
        if not isinstance(obj["salt"],str) or not re.fullmatch("[0-9a-f]{32}",obj["salt"]) or not isinstance(obj["records"],list):return _empty()
        records=[];now=clock()
        for row in obj["records"][-LIMIT:]:
            if not isinstance(row,dict) or set(row)!={"key","at","hints"} or not _valid_hash(row["key"]):continue
            at=row["at"];hints=row["hints"]
            if type(at) not in (float,int) or not math.isfinite(at) or not -60<=now-at<=LIFETIME:continue
            if not isinstance(hints,list) or not 1<=len(hints)<=MAX_STEPS:continue
            if any(not isinstance(h,dict) or set(h)!={"state","after_state","label"} or not _valid_hash(h["state"]) or not _valid_hash(h["after_state"]) or h["state"]==h["after_state"] or safe_label(h["label"])!=h["label"] for h in hints):continue
            if any(a["after_state"]!=b["state"] for a,b in zip(hints,hints[1:])):continue
            if len({h["state"] for h in hints})!=len(hints):continue
            records.append(row)
        return {"schema":SCHEMA,"contract":CONTRACT,"salt":obj["salt"],"records":records}
    except (OSError,ValueError,RuntimeError,TypeError,OverflowError):return _empty()

def _save(path,obj):
    path=_checked(path);path.parent.mkdir(parents=True,exist_ok=True)
    payload=json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode()
    if len(payload)>MAX_BYTES:raise ValueError("视觉经验记录超限")
    temp=None
    try:
        with tempfile.NamedTemporaryFile("wb",dir=path.parent,prefix=".visual-memory-",suffix=".tmp",delete=False) as f:
            temp=Path(f.name);_checked(temp)
            f.write(payload);f.flush();os.fsync(f.fileno())
        _checked(path)
        os.replace(temp,path)
    finally:
        if temp is not None:
            try:_checked(temp).unlink(missing_ok=True)
            except (OSError,ValueError,RuntimeError):pass

def load(app,goal,path=FILE,*,nav_label=None,clock=time.time):
    with _LOCK:
        obj=_load(path,clock);key=_key(app,goal,obj["salt"])
        if key is None:return []
        for row in reversed(obj["records"]):
            if hmac.compare_digest(row["key"],key):
                return [dict(h,_salt=obj["salt"]) for h in row["hints"] if safe_label(h["label"],nav_label)==h["label"]]
    return []

def _matches(hint,state,field):
    if not isinstance(hint,dict) or not _valid_hash(state) or not _valid_hash(hint.get(field)):return False
    salt=hint.get("_salt")
    if not isinstance(salt,str) or not re.fullmatch("[0-9a-f]{32}",salt):return False
    return hmac.compare_digest(hint[field],_hash(salt,"state",state))

def matches_state(hint,state):return _matches(hint,state,"state")
def matches_after(hint,state):return _matches(hint,state,"after_state")

def remember(app,goal,trace,path=FILE,*,verified=False,nav_label=None,clock=time.time):
    if verified is not True or not isinstance(trace,(tuple,list)) or not 1<=len(trace)<=MAX_STEPS:return False
    try:
        with _LOCK:
            obj=_load(path,clock);salt=obj["salt"];key=_key(app,goal,salt)
            if key is None:return False
            hints=[];seen=set();previous=None
            for step in trace:
                if not isinstance(step,dict) or step.get("action")!="click" or step.get("navigation_changed") is not True:break
                before,after=step.get("state"),step.get("after_state")
                label=safe_label(step.get("label",""),nav_label)
                if not label or not _valid_hash(before) or not _valid_hash(after) or before==after:break
                if (previous is not None and before!=previous) or before in seen or after in seen:break
                hints.append({"state":_hash(salt,"state",before),"after_state":_hash(salt,"state",after),"label":label})
                seen.add(before);previous=after
            if not hints:return False
            rows=[row for row in obj["records"] if not hmac.compare_digest(row["key"],key)]
            rows.append({"key":key,"at":clock(),"hints":hints});obj["records"]=rows[-LIMIT:]
            _save(path,obj)
            return True
    except (OSError,ValueError,TypeError,RuntimeError,OverflowError):return False

def invalidate(app,goal,path=FILE,*,clock=time.time):
    try:
        with _LOCK:
            obj=_load(path,clock);key=_key(app,goal,obj["salt"])
            if key is None:return False
            rows=[row for row in obj["records"] if not hmac.compare_digest(row["key"],key)]
            if len(rows)==len(obj["records"]):return False
            obj["records"]=rows;_save(path,obj);return True
    except (OSError,ValueError,TypeError,RuntimeError,OverflowError):return False

def count(path=FILE,*,clock=time.time):
    with _LOCK:return len(_load(path,clock)["records"])

def clear(path=FILE):
    with _LOCK:_checked(path).unlink(missing_ok=True)
