"""Explicit local application commands; no arbitrary keyboard scripts or remote debug ports."""
import ctypes as c
from ctypes import wintypes as w
import os,re,shutil,subprocess,time,uuid,json,stat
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

# A cross-application handoff must carry actual launch and window evidence.
# These adapters never infer success from Popen, a process name, or a model.
def _visible_windows():
    hits=[]
    U.IsWindowVisible.argtypes=[w.HWND];U.IsWindowVisible.restype=w.BOOL
    U.GetWindowTextW.argtypes=[w.HWND,w.LPWSTR,c.c_int];U.GetWindowTextW.restype=c.c_int
    callback_type=c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    @callback_type
    def collect(hwnd,param):
        if U.IsWindowVisible(hwnd):hits.append(hwnd)
        return True
    U.EnumWindows(collect,0)
    return hits

def _title(hwnd):
    title=c.create_unicode_buffer(512);U.GetWindowTextW(hwnd,title,len(title))
    return title.value.strip()

def _pid(hwnd):
    pid=w.DWORD();U.GetWindowThreadProcessId(hwnd,c.byref(pid))
    return int(pid.value)

def _normalized(value):return os.path.normcase(os.path.normpath(str(value)))

def _window_evidence(kind,target,hwnd,exe,message):
    return {"verified":True,"kind":kind,"target":str(target),"hwnd":int(hwnd),"pid":_pid(hwnd),"exe":str(exe),"message":message}

def _unverified(kind,target,message):
    return {"verified":False,"kind":kind,"target":str(target),"message":message}

def _file_identity(path):
    p=Path(path)
    if not p.is_absolute() or p.resolve(strict=True)!=p or not p.is_file() or p.is_symlink():
        raise ValueError("目标不是普通本机绝对文件路径")
    st=p.stat()
    if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:
        raise ValueError("目标为链接或非普通文件")
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)

def _document_title_matches(title,path):
    title=str(title).strip().casefold()
    p=Path(path)
    prefixes={p.name.casefold(),p.stem.casefold()}
    return any(title==x or any(title.startswith(x+sep) for sep in (" - "," – "," — "," | "," - WPS"," [")) for x in prefixes if x)

def _editor_windows(path,exe):
    # Only disclose matches for this exact requested basename and executable.
    result=[]
    for h in _visible_windows():
        if _document_title_matches(_title(h),path) and _normalized(window_executable_path(h))==_normalized(exe):
            result.append(h)
    return result

def _wait_until(probe,cancelled,seconds=12,progress=lambda _:None):
    deadline=time.monotonic()+seconds
    while not cancelled():
        result=probe()
        if result:return result
        if time.monotonic()>=deadline:return None
        time.sleep(.28)
    return None

def _ps_json(code,env,cancelled=lambda:False,timeout=6):
    if cancelled():return None
    result=subprocess.run(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-Command",code],
                          env=dict(os.environ,**env),capture_output=True,encoding="utf-8",errors="replace",
                          timeout=timeout,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if cancelled() or result.returncode!=0:return None
    try:return json.loads(result.stdout)
    except (ValueError,TypeError):return None

def _explorer_folder_hwnd(folder,cancelled=lambda:False,selected_file=None):
    # Shell.Application reports the actual folder path. Never return unrelated
    # Explorer windows or Locations: only the explicit request is compared.
    code="""
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    $wanted=[IO.Path]::GetFullPath($env:ZDESK_SHOW_FOLDER).TrimEnd([IO.Path]::DirectorySeparatorChar)
    $ids=@()
    $wantedFile=[string]$env:ZDESK_SHOW_FILE
    $shell=New-Object -ComObject Shell.Application
    foreach($win in @($shell.Windows())){
      try{
        if([IO.Path]::GetFileName([string]$win.FullName) -ine 'explorer.exe'){continue}
        $actual=[IO.Path]::GetFullPath([string]$win.Document.Folder.Self.Path).TrimEnd([IO.Path]::DirectorySeparatorChar)
        if([String]::Equals($actual,$wanted,[StringComparison]::OrdinalIgnoreCase)){
          if($wantedFile){
            $items=$win.Document.SelectedItems()
            if([int]$items.Count -ne 1){continue}
            if(-not [String]::Equals([string]$items.Item(0).Path,$wantedFile,[StringComparison]::OrdinalIgnoreCase)){continue}
          }
          $ids+= [long]$win.HWND
        }
      }catch{}
    }
    ConvertTo-Json -InputObject @($ids | Select-Object -Unique) -Compress
    """
    try:ids=_ps_json(code,{"ZDESK_SHOW_FOLDER":str(folder),"ZDESK_SHOW_FILE":str(selected_file or "")},cancelled)
    except (OSError,subprocess.TimeoutExpired):return None
    if not isinstance(ids,list):return None
    actual=[h for h in ids if type(h) is int and h>0 and U.IsWindowVisible(h) and _normalized(window_executable_path(h))==_normalized(Path(os.environ["SystemRoot"])/"explorer.exe")]
    return actual[0] if len(actual)==1 else None

def _explorer_select_exact(hwnd,path,cancelled):
    # Recovery: do one exact Shell selection only after the requested folder
    # is independently visible. No synthetic keyboard, no guessing coordinates.
    code="""
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    $wanted=[IO.Path]::GetFullPath($env:ZDESK_SHOW_FILE)
    $dir=[IO.Path]::GetDirectoryName($wanted)
    $name=[IO.Path]::GetFileName($wanted)
    $shell=New-Object -ComObject Shell.Application
    $targets=@()
    foreach($win in @($shell.Windows())){
      try{
        if([long]$win.HWND -ne [long]$env:ZDESK_SHOW_HWND){continue}
        if([IO.Path]::GetFileName([string]$win.FullName) -ine 'explorer.exe'){continue}
        if([string]$win.Document.Folder.Self.Path -ine $dir){continue}
        $targets+=,$win
      }catch{}
    }
    if($targets.Count -ne 1){ConvertTo-Json -InputObject $false -Compress;return}
    try{
      $view=$targets[0].Document
      $item=$view.Folder.ParseName($name)
      if($null -eq $item -or [string]$item.Path -ine $wanted){ConvertTo-Json -InputObject $false -Compress;return}
      # SVSI_SELECT | DESELECTOTHERS | ENSUREVISIBLE | FOCUSED. Selection
      # changes only the Explorer view, not files or other apps.
      $view.SelectItem($item,29)
      ConvertTo-Json -InputObject $true -Compress
    }catch{ConvertTo-Json -InputObject $false -Compress}
    """
    if cancelled():return False
    try:return _ps_json(code,{"ZDESK_SHOW_HWND":str(hwnd),"ZDESK_SHOW_FILE":str(path)},cancelled) is True
    except (OSError,subprocess.TimeoutExpired):return False

def _browser_executable():
    import app_catalog
    choices=[]
    for folder in (os.environ.get("ProgramFiles(x86)"),os.environ.get("ProgramFiles"),os.environ.get("ProgramW6432")):
        if folder:
            choices.extend(((Path(folder)/"Microsoft"/"Edge"/"Application"/"msedge.exe","Microsoft Corporation"),
                            (Path(folder)/"Google"/"Chrome"/"Application"/"chrome.exe","Google LLC")))
    seen=set()
    for path,publisher in choices:
        try:
            full=path.resolve(strict=True)
            key=_normalized(full)
            if key in seen:continue
            seen.add(key)
            if full.is_file() and app_catalog.validate_signed(full,publisher):return full
        except (OSError,ValueError):pass
    return None

def _browser_profile_pid(hwnd,profile,cancelled):
    pid=_pid(hwnd)
    if not pid:return False
    # The isolated browser's path is explicitly set by ZDesk; the queried
    # command line is never logged or returned, just exact profile match.
    code="""
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    $pidValue=[int]$env:ZDESK_SHOW_PID
    $p=Get-CimInstance Win32_Process -Filter "ProcessId=$pidValue" -ErrorAction SilentlyContinue
    $needle='--user-data-dir='+$env:ZDESK_SHOW_PROFILE
    $cmd=[string]$p.CommandLine
    $ok=$cmd.IndexOf($needle,[StringComparison]::OrdinalIgnoreCase) -ge 0
    ConvertTo-Json -InputObject $ok -Compress
    """
    try:return _ps_json(code,{"ZDESK_SHOW_PID":str(pid),"ZDESK_SHOW_PROFILE":str(profile)},cancelled) is True
    except (OSError,subprocess.TimeoutExpired):return False

def _browser_address(hwnd,cancelled):
    # Read only the unique browser-chrome address edit, never page edits or
    # password fields. Document descendants are pruned before scanning.
    code="""
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $root=[Windows.Automation.AutomationElement]::FromHandle([IntPtr][long]$env:ZDESK_SHOW_HWND)
    $walk=[Windows.Automation.TreeWalker]::ControlViewWalker
    $q=New-Object 'System.Collections.Generic.Queue[Windows.Automation.AutomationElement]'
    $q.Enqueue($root);$values=@();$seen=0
    while($q.Count -gt 0 -and $seen -lt 350){
      $item=$q.Dequeue();$seen++
      try{
        $c=$item.Current
        if($c.ControlType -eq [Windows.Automation.ControlType]::Document){continue}
        if($c.ControlType -eq [Windows.Automation.ControlType]::Edit -and -not $c.IsPassword -and -not $c.IsOffscreen){
          $id=[string]$c.AutomationId;$name=[string]$c.Name
          if($id -match '^(addressEditBox|omnibox|urlbar)$' -or $name -match '^(Address and search bar|Address bar|地址和搜索栏|地址栏)$'){
            $vp=$null
            if($item.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern,[ref]$vp)){
              $value=[string]$vp.Current.Value
              if($value.Length -le 2000){$values+=$value}
            }
          }
        }
        $child=$walk.GetFirstChild($item)
        while($child -ne $null -and $q.Count -lt 350){$q.Enqueue($child);$child=$walk.GetNextSibling($child)}
      }catch{}
    }
    ConvertTo-Json -InputObject @($values) -Compress
    """
    try:values=_ps_json(code,{"ZDESK_SHOW_HWND":str(int(hwnd))},cancelled)
    except (OSError,subprocess.TimeoutExpired):return None
    return values[0] if isinstance(values,list) and len(values)==1 and isinstance(values[0],str) else None

def show_verified(kind,target,cancelled=lambda:False,progress=lambda _:None):
    """Actual, bounded display adapter for verified cross-app workflow outputs.
    No global keyboard, no focus stealing, no reads of unrelated app content."""
    import app_catalog
    import file_permissions as permissions
    if kind not in ("wps","word","vscode","explorer","browser"):
        raise ValueError("没有允许的跨应用展示工具")
    if cancelled():return _unverified(kind,target,"操作已停止")
    if kind=="browser":
        import public_web
        url=public_web.clean_url(str(target))
        exe=_browser_executable()
        if not exe:return _unverified(kind,target,"未找到已验证签名的 Edge/Chrome，不启动未知浏览器")
        folder=permissions.state_root()/"browser-sessions"
        permissions.require_internal(folder)
        if folder.resolve()!=folder or folder.is_symlink():raise ValueError("浏览器内部数据目录已重定向")
        folder.mkdir(parents=True,exist_ok=True)
        profile=folder/uuid.uuid4().hex
        permissions.require_internal(profile)
        profile.mkdir(exist_ok=False)
        before=set(_visible_windows())
        if cancelled():return _unverified(kind,target,"已停止，未启动浏览器")
        subprocess.Popen([str(exe),"--user-data-dir="+str(profile),"--no-first-run","--no-default-browser-check","--disable-sync","--disable-extensions","--incognito","--new-window",url],
                         shell=False,cwd=str(exe.parent))
        progress("已启动隔离浏览器；等待实际地址回读")
        def probe():
            for hwnd in _visible_windows():
                if hwnd in before or _normalized(window_executable_path(hwnd))!=_normalized(exe):continue
                if not _browser_profile_pid(hwnd,profile,cancelled):continue
                value=_browser_address(hwnd,cancelled)
                if same_url(value,url):return hwnd
            return None
        hwnd=_wait_until(probe,cancelled,14)
        if hwnd:return dict(_window_evidence(kind,target,hwnd,exe,"隔离浏览器实际地址回读符合公开来源 URL；不代表网页视觉内容全部加载。"),profile=str(profile))
        return dict(_unverified(kind,target,"已请求隔离浏览器打开公开来源，但实际地址未回读；未假报网页打开成功。"),profile=str(profile))
    path=Path(target)
    identity=_file_identity(path)
    if kind=="explorer":
        parent=path.parent
        if cancelled():return _unverified(kind,target,"已停止，未请求打开资源管理器")
        # /select is literal user-verified path, not shell execution.
        exe=Path(os.environ["SystemRoot"])/"explorer.exe"
        subprocess.Popen([str(exe),"/select,"+str(path)],shell=False)
        progress("资源管理器展示文件；等待实际目录核验")
        hwnd=_wait_until(lambda:_explorer_folder_hwnd(parent,cancelled,path),cancelled,5)
        if not hwnd and not cancelled():
            folder_hwnd=_wait_until(lambda:_explorer_folder_hwnd(parent,cancelled),cancelled,5)
            if folder_hwnd and not cancelled() and _file_identity(path)==identity:
                progress("目录已核验但选择尚未确认；在同一真实 Shell 视图定位一次")
                _explorer_select_exact(folder_hwnd,path,cancelled)
                hwnd=_wait_until(lambda:_explorer_folder_hwnd(parent,cancelled,path),cancelled,6)
        if hwnd and _file_identity(path)==identity:
            return _window_evidence(kind,target,hwnd,exe,"已通过 Windows Shell 核验资源管理器实际目录与选中的完整文件路径。")
        return _unverified(kind,target,"已请求资源管理器定位文件，但未同时核验实际目录与选中文件。")
    if kind=="vscode":
        exe=find_code()
        if not exe or not app_catalog.validate_signed(exe,"Microsoft Corporation"):
            return _unverified(kind,target,"未找到唯一可信签名的 VS Code")
    else:
        exe=app_catalog.document_app(kind)
        if not exe:return _unverified(kind,target,"未找到唯一可信签名的编辑器")
    before=set(_editor_windows(path,exe))
    if before:
        # Existing identical title cannot prove which physical file was open.
        return _unverified(kind,target,"编辑器已有同名可见窗口，无法区分文件实际路径；没有重复开启。")
    if cancelled():return _unverified(kind,target,"已停止，未请求打开编辑器")
    if kind=="vscode":
        subprocess.Popen([str(exe),"--new-window",str(path)],shell=False,cwd=str(exe.parent))
    else:
        subprocess.Popen([str(exe),str(path)],shell=False,cwd=str(exe.parent))
    progress("已请求签名编辑器打开确切路径；等待新匹配窗口")
    def probe():
        windows=_editor_windows(path,exe)
        return windows[0] if len(windows)==1 else None
    hwnd=_wait_until(probe,cancelled,14)
    if hwnd and _file_identity(path)==identity:
        return _window_evidence(kind,target,hwnd,exe,"向已验证签名编辑器传入该文件确切路径，并观察到唯一新匹配文档名的可见窗口；文件指纹未变化。")
    return _unverified(kind,target,"已发出编辑器打开请求，但未取得唯一新匹配窗口或文件已变化；未确认。")

def verified_app_match(name,request,hwnd,expected_path=""):
    if not hwnd or not U.IsWindowVisible(hwnd):return False
    exe=window_executable_path(hwnd)
    if not exe:return False
    title=_title(hwnd)
    if not title:return False
    if expected_path:
        return _normalized(exe)==_normalized(expected_path)
    app=(request.get("app") or name).casefold()
    path=Path(exe);base=path.name.casefold();parts=[x.casefold() for x in path.parts]
    system=Path(os.environ["SystemRoot"])
    if app in ("计算器","calculator"):
        import calculator_local
        return calculator_local.window_matches(hwnd)
    if app in ("记事本","notepad"):
        return base=="notepad.exe" and (path.parent==system/"System32" or "windowsapps" in parts and any(x.startswith("microsoft.windowsnotepad_") for x in parts)) and tasks.title_matches("记事本",title)
    if app=="文件资源管理器":
        return path==system/"explorer.exe"
    # Shell:AppsFolder entries have no trustworthy resolved executable path.
    # Do not accept a same-name title displayed by an unrelated process.
    aliases=tasks.APP_ALIASES.get(tasks.normalize_app(name),())
    return bool(aliases and tasks.normalize_app(path.stem) in aliases and any(tasks.normalize_app(a) in tasks.normalize_app(title) for a in aliases))

def find_verified_app(name,request,expected_path=""):
    matches=[h for h in _visible_windows() if verified_app_match(name,request,h,expected_path)]
    return matches[0] if len(matches)==1 else None
