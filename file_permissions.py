"""Fail-closed path-scoped file authorization for ZDesk.
User document writes require one-task, exact-path approval. Application state
lives in the non-system installation directory; no automatic C: app data.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import os,re,sys,time
from pathlib import Path

INSTALL=Path(sys.executable).resolve().parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parent
STATE=INSTALL/".zdesk-state"
OUTPUT=INSTALL/"ZDesk-outputs"
_active=ContextVar("zdesk_file_grant",default=None)
_strict=False

class FilePermissionError(PermissionError):pass

@dataclass(frozen=True)
class Intent:
    requested:str
    resolved:str
    operation:str="create"
    create_parent:bool=False

@dataclass
class Grant:
    intents:tuple
    valid:object
    expires:float
    revoked:bool=False
    def allows(self,intent):
        return not self.revoked and self.valid() and time.monotonic()<self.expires and any(x==intent for x in self.intents)
    def revoke(self):self.revoked=True

def enable_runtime():
    global _strict
    _strict=True
    # Source launches that bypass the launcher still use a project-local temp
    # directory. Packaged one-file builds must be started via start-agent.cmd
    # so extraction occurs in the already redirected non-C temp directory.
    if on_c_drive(INSTALL):raise FilePermissionError("ZDesk 不自动在 C 盘安装目录写入；请将程序放在其他本地磁盘。")
    temp=STATE/"tmp"
    for folder in (temp,STATE/"logs"):
        require_internal(folder)
        folder.mkdir(parents=True,exist_ok=True)
    for key in ("TEMP","TMP","TMPDIR","OLLAMA_TMPDIR"):os.environ[key]=str(temp)
    import tempfile
    tempfile.tempdir=str(temp)

def state_root():return STATE
def default_output_root():return OUTPUT

def _canonical(path):
    p=Path(path)
    # Reject drive-relative, UNC, device, alternate-stream and traversal paths.
    if not p.is_absolute() or p.drive.startswith(("\\","//")) or ".." in p.parts:
        raise FilePermissionError("权限校验拒绝非本地绝对路径或路径穿越。")
    if any(":" in bit for bit in p.parts[1:]):raise FilePermissionError("权限校验拒绝备用数据流或设备路径。")
    try:resolved=p.resolve(strict=False)
    except (OSError,ValueError,RuntimeError) as exc:raise FilePermissionError("无法解析实际磁盘路径，未写入。") from exc
    if not resolved.is_absolute() or resolved.drive.startswith(("\\","//")):
        raise FilePermissionError("无法确认本地实际路径。")
    return p,resolved

def _key(path):return os.path.normcase(os.path.normpath(str(path)))
def on_c_drive(path):
    a,b=_canonical(path)
    return a.drive.casefold()=="c:" or b.drive.casefold()=="c:"

def intent(path,operation="create",create_parent=False):
    if operation not in ("create","modify","delete"):raise FilePermissionError("未知文件操作。")
    a,b=_canonical(path)
    return Intent(str(a),str(b),operation,bool(create_parent))

def grant_after_confirmation(intents,valid=lambda:True,seconds=900):
    # Called only from the actual confirmation UI, never from model output.
    checked=tuple(intents)
    if not checked or any(not isinstance(x,Intent) for x in checked):raise FilePermissionError("没有有效的文件授权范围。")
    return Grant(checked,valid,time.monotonic()+min(900,max(1,seconds)))

@contextmanager
def using(grant):
    token=_active.set(grant)
    try:yield
    finally:_active.reset(token)

@contextmanager
def strict_tests():
    global _strict
    original=_strict;_strict=True
    try:yield
    finally:_strict=original

def require(path,operation="create",create_parent=False):
    current=intent(path,operation,create_parent)
    # Actual app enables strict checking for every user-file output.
    # Even standalone tooling must never write C: without exact permission.
    if not _strict and not on_c_drive(path):return current
    g=_active.get()
    if not g:
        raise FilePermissionError("未获得本次文件写入确认："+current.resolved)
    # A parent-directory grant may also authorize the subsequent exact file
    # write, but not additional files, directories or a different resolved path.
    if not (g.allows(current) or not create_parent and g.allows(Intent(current.requested,current.resolved,current.operation,True))):
        raise FilePermissionError("实际路径或操作未获确认、已改变、取消或授权过期："+current.resolved)
    return current

def require_internal(path):
    a,b=_canonical(path)
    if on_c_drive(path):raise FilePermissionError("禁止静默写入 C 盘应用状态："+str(b))
    if _strict:
        base=INSTALL.resolve(strict=False)
        if not b.is_relative_to(base) or not a.is_relative_to(INSTALL):raise FilePermissionError("应用状态路径不在安装目录内。")
    return b

def describe(intents):
    chunks=[]
    verbs={"create":"新建","modify":"修改","delete":"删除"}
    for x in intents:
        text=verbs[x.operation]+"文件：\n"+x.requested
        if _key(x.requested)!=_key(x.resolved):text+="\n实际位置："+x.resolved
        if on_c_drive(x.requested):text+="\n注意：位于 C 盘！"
        if x.create_parent:text+="\n必要时创建该文件的上级输出目录。"
        chunks.append(text)
    return "\n\n".join(chunks)+"\n\n仅授权本次所列路径，未经再次确认不会写入其他文件。是否允许？"

FILE_MUTATION=re.compile(r"另存为|保存|导出|下载|删除|清空|重命名|覆盖|粘贴文件|移动文件|复制文件|新建文件|新建文件夹|写入|安装|save(?: as)?|export|download|delete|erase|overwrite|rename|move file|copy file|paste file|new file|create file|write file|install",re.I)
EDITORS={"wps.exe","winword.exe","excel.exe","et.exe","notepad.exe","code.exe","powerpnt.exe","wpp.exe"}
SAFE_EDITOR_KEYS={"esc","escape","left","right","up","down","pageup","pagedown","home","end","tab"}

def gui_write_risk(action,goal,title,exe):
    labels=" ".join(str(d.get("text","")) for d in (action.get("evidence",{}),action.get("destination_evidence",{})))
    if FILE_MUTATION.search(" ".join([str(goal),str(title),labels])):
        return True
    kind=action.get("action")
    keys=[str(x).lower() for x in action.get("keys",[])]
    if kind=="drag" and (exe.casefold() in EDITORS|{"explorer.exe"} or re.search(r"文件|文件夹|目录|文档|路径|file|folder|document|path",str(goal)+" "+labels,re.I)):return True
    if kind in ("key","key_hold","key_tap"):
        if any(x in ("delete","backspace","insert") for x in keys):return True
        if any(x in ("ctrl","shift") for x in keys) and any(x in ("s","v","x","n","p","w","delete","insert") for x in keys):return True
    if exe.casefold() in EDITORS:
        # Unknown editor buffers may autosave to C:. Only native file tools
        # can authorize a known exact destination and verify its readback.
        if kind in ("type","key_hold"):return True
        if kind in ("key","key_tap") and not all(x in SAFE_EDITOR_KEYS or x in ("ctrl","shift","f","a","c") for x in keys):return True
    return False
