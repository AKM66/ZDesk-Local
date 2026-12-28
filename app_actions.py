"""Explicit local application commands; no arbitrary keyboard scripts or remote debug ports."""
import ctypes as c
from ctypes import wintypes as w
import os,re,shutil,subprocess
from urllib.parse import urlsplit
from pathlib import Path
import task_local as tasks
import agent_core

U=c.windll.user32
K=c.windll.kernel32
U.GetWindowThreadProcessId.argtypes=[w.HWND,c.POINTER(w.DWORD)]
U.GetWindowThreadProcessId.restype=w.DWORD
U.GetAncestor.argtypes=[w.HWND,w.UINT]
U.GetAncestor.restype=w.HWND
K.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD]
K.OpenProcess.restype=w.HANDLE
K.QueryFullProcessImageNameW.argtypes=[w.HANDLE,w.DWORD,w.LPWSTR,c.POINTER(w.DWORD)]
K.QueryFullProcessImageNameW.restype=w.BOOL
K.CloseHandle.argtypes=[w.HANDLE]
K.CloseHandle.restype=w.BOOL
BROWSERS={"msedge.exe","chrome.exe","firefox.exe","brave.exe","opera.exe","vivaldi.exe"}
BROWSER_KEYS={
    "new_tab":["ctrl","t"],"next_tab":["ctrl","tab"],"previous_tab":["ctrl","shift","tab"],
    "back":["alt","left"],"forward":["alt","right"],"refresh":["ctrl","r"],
    "page_down":["pagedown"],"page_up":["pageup"],
}

def browser_request(goal):
    g=tasks.command_text(goal)
    if tasks.read_only_question(g):return None
    exact={
        "打开浏览器新标签页":"new_tab","打开新标签页":"new_tab","新建浏览器标签页":"new_tab","在浏览器打开新标签页":"new_tab",
        "切换到下一个浏览器标签页":"next_tab","切换到下一个标签页":"next_tab",
        "切换到上一个浏览器标签页":"previous_tab","切换到上一个标签页":"previous_tab",
        "浏览器返回上一页":"back","返回上一页":"back","浏览器前进一页":"forward","前进一页":"forward",
        "刷新当前网页":"refresh","刷新网页":"refresh","刷新当前页面":"refresh",
        "网页向下滚动":"page_down","向下滚动网页":"page_down","网页向上滚动":"page_up","向上滚动网页":"page_up",
    }
    if g in exact:return {"kind":"browser","command":exact[g],"label":g}
    m=re.fullmatch(r'(?:在)?(?:当前网页|当前页面|网页|浏览器)(?:中)?(?:内)?(?:查找|寻找|搜索页面文字)\s*[“"](.{1,180})[”"]',g)
    if m:return {"kind":"browser","command":"find","text":m[1],"label":"在网页查找 "+m[1]}
    m=re.fullmatch(r'(?:在)?(?:当前浏览器)?(?:当前)?标签页(?:中)?打开\s*(.{1,1800})',g)
    if m:
        url=tasks.safe_web_url(m[1])
        if url:return {"kind":"browser","command":"navigate","url":url,"label":"在当前标签页打开 "+url}
    return None

def window_executable_path(hwnd):
    pid=w.DWORD()
    if not hwnd:return ""
    U.GetWindowThreadProcessId(hwnd,c.byref(pid))
    handle=K.OpenProcess(0x1000,False,pid.value)
    if not handle:return ""
    try:
        buf=c.create_unicode_buffer(32768);length=w.DWORD(len(buf))
        return buf.value if K.QueryFullProcessImageNameW(handle,0,buf,c.byref(length)) else ""
    finally:K.CloseHandle(handle)

def window_executable(hwnd):
    path=window_executable_path(hwnd)
    return Path(path).name.casefold() if path else ""

def document_window(path,exe_path):
    """Find a visible window that actually names the newly created document.
    Never focuses windows or reveals titles unrelated to this file.
    """
    expected=os.path.normcase(os.path.normpath(str(exe_path)))
    file=Path(path)
    hits=[]
    U.IsWindowVisible.argtypes=[w.HWND];U.IsWindowVisible.restype=w.BOOL
    U.GetWindowTextW.argtypes=[w.HWND,w.LPWSTR,c.c_int];U.GetWindowTextW.restype=c.c_int
    callback_type=c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    @callback_type
    def check(hwnd,param):
        if not U.IsWindowVisible(hwnd):return True
        title=c.create_unicode_buffer(1024)
        U.GetWindowTextW(hwnd,title,len(title))
        if file.name.casefold() not in title.value.casefold() and (file.stem.casefold()+" - ") not in title.value.casefold():return True
        real=window_executable_path(hwnd)
        if real and os.path.normcase(os.path.normpath(real))==expected:hits.append((hwnd,title.value))
        return True
    U.EnumWindows(check,0)
    return hits[0] if len(hits)==1 else None

def is_browser(hwnd):
    return window_executable(hwnd) in BROWSERS

def same_browser_window(expected,actual):
    """Allow a browser-owned find popup, never another tab/window solely by PID."""
    if not expected or not actual or not is_browser(expected) or not is_browser(actual):return False
    if expected==actual:return True
    a=U.GetAncestor(expected,3);b=U.GetAncestor(actual,3)
    return bool(a and b and a==b)

def browser_fields(targets,command):
    """Only the explicitly requested, focused browser chrome control."""
    result=[]
    for target in targets:
        if target.get("source")!="uia" or not target.get("editable") or not target.get("focused"):continue
        label=(str(target.get("text",""))+" "+str(target.get("automation_id",""))).casefold()
        if command=="find" and any(x in label for x in ("查找","find","搜索页面","search in page")):result.append(target)
        if command=="navigate" and any(x in label for x in ("地址","address","omnibox","urlbar","url bar")):result.append(target)
    return result

def browser_input_matches(targets,command):return len(browser_fields(targets,command))==1

def browser_field_value(targets,command):
    fields=browser_fields(targets,command)
    if len(fields)!=1 or not fields[0].get("value_known"):return None
    return fields[0].get("value","")

def same_url(actual,expected):
    if not isinstance(actual,str) or not isinstance(expected,str):return False
    try:
        wanted=urlsplit(expected)
        if wanted.scheme not in ("https","http") or not wanted.hostname:return False
        seen=urlsplit(actual if "://" in actual else wanted.scheme+"://"+actual)
        if seen.username or seen.password:return False
        return (seen.scheme,seen.hostname,seen.port,seen.path or "/",seen.query,seen.fragment)==(wanted.scheme,wanted.hostname,wanted.port,wanted.path or "/",wanted.query,wanted.fragment)
    except (ValueError,TypeError):return False

def browser_tabs(targets):
    return tuple(sorted({tuple(t["runtime_id"]) for t in targets if t.get("source")=="uia" and t.get("role")=="TabItem" and t.get("runtime_id") and all(type(n) is int for n in t["runtime_id"])}))

def code_request(goal):
    g=tasks.command_text(goal)
    if tasks.read_only_question(g):return None
    m=re.fullmatch(r'(?:在|用)?\s*(?:vs\s*code|visual\s*studio\s*code)\s*(?:中)?\s*(?:打开|编辑)\s*(?:文件夹|目录|文件)?\s*(.+)',g,re.I)
    if not m:return None
    path=agent_core.local_path(m[1])
    if path:return {"kind":"open_code","path":path,"label":"VS Code 中打开 "+path}
    return None

def find_code():
    actual=shutil.which("code")
    candidates=[]
    if actual:candidates.append(Path(actual).parent.parent/"Code.exe")
    for base in (os.environ.get("LOCALAPPDATA"),os.environ.get("ProgramFiles"),os.environ.get("ProgramW6432")):
        if base:
            candidates.extend((Path(base)/"Programs"/"Microsoft VS Code"/"Code.exe",Path(base)/"Microsoft VS Code"/"Code.exe"))
    return next((p for p in candidates if p.is_file() and p.name.casefold()=="code.exe"),None)

def open_code(request,cancelled=lambda:False):
    raw=agent_core.local_path(request["path"])
    if not raw:raise ValueError("VS Code 需要明确的本机绝对路径")
    p=Path(raw)
    if not p.exists():raise ValueError("目标不存在")
    if p.is_file() and p.suffix.casefold() not in {".txt",".md",".py",".c",".h",".cpp",".hpp",".js",".ts",".json",".html",".css",".xml",".yaml",".yml",".ini",".csv",".log",".sh",".ps1",".bat",".cmake",".pro",".ui",".qrc",".java",".rs",".go"}:
        raise ValueError("仅支持代码或文本文件、已有目录")
    exe=find_code()
    if not exe:raise RuntimeError("未找到本机 VS Code 主程序")
    if cancelled():return ""
    subprocess.Popen([str(exe),"--reuse-window",str(p)],shell=False)
    return "已请求 VS Code 打开："+str(p)+"（未运行代码或扩展命令）"
