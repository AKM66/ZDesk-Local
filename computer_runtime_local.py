"""Windows adapter for the application-independent desktop agent.

All application identities come from a fresh local inventory. No shell commands
or executable arguments provided by a model are executed. Only verified
foreground applications and freshly observed controls receive input.
"""
import ctypes as c
from ctypes import wintypes as w
import os,re,subprocess,json,time,winreg
from urllib.parse import urlsplit,parse_qs,unquote
from pathlib import Path
import app_actions,screen_local as screen,desktop_control_local as desktop
from PIL import ImageChops,ImageStat
import visual_agent
import shell_navigation_local as shell_navigation
import input_controls,file_permissions as permissions
import computer_use_local as engine
import task_local as tasks
from mission_local import AI_CONTROL

U=c.windll.user32;K=c.windll.kernel32
K.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];K.OpenProcess.restype=w.HANDLE
K.CloseHandle.argtypes=[w.HANDLE];K.CloseHandle.restype=w.BOOL
K.GetApplicationUserModelId.argtypes=[w.HANDLE,c.POINTER(w.UINT),w.LPWSTR];K.GetApplicationUserModelId.restype=w.LONG
U.GetWindow.argtypes=[w.HWND,w.UINT];U.GetWindow.restype=w.HWND
U.GetForegroundWindow.restype=w.HWND

def shortcut_paths():
    # Only the actual Start menu .lnk metadata. Do not open shortcuts, invoke
    # their arguments or enumerate unrelated user documents.
    script=r"""
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$roots=@([Environment]::GetFolderPath('StartMenu'),[Environment]::GetFolderPath('CommonStartMenu'))
$sh=New-Object -ComObject WScript.Shell
$list=@(foreach($root in $roots){if($root -and (Test-Path -LiteralPath $root)){Get-ChildItem -LiteralPath $root -Filter *.lnk -File -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
try{$link=$sh.CreateShortcut($_.FullName); if($link.TargetPath){[pscustomobject]@{Name=$_.BaseName;Path=$link.TargetPath;HasArgs=[bool]$link.Arguments}}}catch{}
}}})
ConvertTo-Json -InputObject $list -Compress
"""
    try:
        p=subprocess.run(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-Command",script],capture_output=True,encoding="utf-8",errors="replace",timeout=8,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        rows=json.loads(p.stdout) if p.returncode==0 and p.stdout else []
        return rows if isinstance(rows,list) else []
    except (OSError,ValueError,subprocess.TimeoutExpired):return []

def _real_exe(value):
    try:
        p=Path(os.path.expandvars(str(value)).strip().strip('"'))
        return str(p.resolve(strict=True)) if p.is_absolute() and p.suffix.casefold()==".exe" and p.is_file() else ""
    except (ValueError,OSError):return ""

def registered_app_path(appid):
    # Classic StartApps entries may be application IDs instead of paths.
    # Use the installed App Paths registry entry, never an inferred command.
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}(?:\.exe)?",appid,re.I):return ""
    exe=appid if appid.lower().endswith(".exe") else appid+".exe"
    paths=set()
    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        for view in (0,winreg.KEY_WOW64_32KEY,winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive,r"Software\Microsoft\Windows\CurrentVersion\App Paths"+chr(92)+exe,0,winreg.KEY_READ|view) as key:
                    value,kind=winreg.QueryValueEx(key,None)
                    path=_real_exe(value) if kind in (winreg.REG_SZ,winreg.REG_EXPAND_SZ) else ""
                    if path and Path(path).name.casefold()==exe.casefold():paths.add(path)
            except OSError:pass
    return next(iter(paths)) if len(paths)==1 else ""

def default_browser_path():
    """Read the actual user-selected HTTPS protocol handler; never change it."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as key:
            progid=winreg.QueryValueEx(key,"ProgId")[0]
        if not isinstance(progid,str) or not re.fullmatch(r"[A-Za-z0-9_.{}!-]{1,180}",progid):return ""
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,progid+r"\shell\open\command") as key:
            command=winreg.QueryValueEx(key,None)[0]
        m=re.match(r'^\s*"([^"]+\.exe)"(?:\s|$)',str(command),re.I)
        if not m:m=re.match(r"^\s*([^\s]+\.exe)(?:\s|$)",str(command),re.I)
        return _real_exe(m[1]) if m else ""
    except (OSError,ValueError):return ""

def executable_path(item,links):
    appid=item["AppID"];p=Path(appid)
    if p.is_absolute() and p.suffix.casefold()==".exe" and p.is_file():return str(p.resolve())
    paths=set()
    for link in links:
        if engine.norm(link.get("Name",""))!=engine.norm(item["Name"]):continue
        try:
            path=Path(link["Path"])
            if path.is_absolute() and path.suffix.casefold()==".exe" and path.is_file():
                # Arguments are never executed. For shortcuts with arguments,
                # bind only if the actual executable stem agrees with AppID.
                if not link.get("HasArgs") or engine.norm(path.stem)==engine.norm(appid):paths.add(str(path.resolve()))
        except (ValueError,OSError,KeyError):pass
    registered=registered_app_path(appid)
    if registered:paths.add(registered)
    return next(iter(paths)) if len(paths)==1 else ""

def _aumid(pid):
    handle=K.OpenProcess(0x1000,False,pid)
    if not handle:return ""
    try:
        size=w.UINT(0);K.GetApplicationUserModelId(handle,c.byref(size),None)
        if not 1<size.value<=512:return ""
        buf=c.create_unicode_buffer(size.value)
        return buf.value if K.GetApplicationUserModelId(handle,c.byref(size),buf)==0 else ""
    except (OSError,ValueError):return ""
    finally:K.CloseHandle(handle)

def window_appids(hwnd):
    ids={_aumid(desktop.pid(hwnd))}
    # UWP can expose an ApplicationFrameHost parent; only inspect its real
    # child processes, not arbitrary windows or title substrings.
    if app_actions.window_executable(hwnd)=="applicationframehost.exe":
        @c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
        def collect(child,param):
            ids.add(_aumid(desktop.pid(child)));return True
        U.EnumChildWindows(hwnd,collect,0)
    ids.discard("");return ids

def _safe_item(item,path):
    appid=item["AppID"]
    forbidden={"cmd.exe","powershell.exe","pwsh.exe","regedit.exe","wt.exe","wscript.exe","cscript.exe","mshta.exe","rundll32.exe","taskschd.msc"}
    if engine.risk(item["Name"]) or tasks._BLOCK_APP.fullmatch(item["Name"]):return False
    if path:return Path(path).name.casefold() not in forbidden and Path(path).stem.casefold()!="python"
    return bool(re.fullmatch(r"[A-Za-z0-9_.!{}\\-]{1,350}",appid) and not re.search(r"\.(?:cmd|bat|ps1|vbs|js|reg|msi|chm|msc|url)$",appid,re.I) and not tasks._BLOCK_APP.fullmatch(appid))

def match(hwnd,item,path):
    if not hwnd or not U.IsWindowVisible(hwnd) or not app_actions._title(hwnd):return False
    exe=app_actions.window_executable_path(hwnd)
    if not exe:return False
    if path and os.path.normcase(os.path.normpath(exe))==os.path.normcase(os.path.normpath(path)):return True
    # For package entries, proof is the real AUMID rather than a title.
    return item["AppID"].casefold() in {x.casefold() for x in window_appids(hwnd)}

class Backend:
    def __init__(self,goal,monitor,pointer,cancelled,progress,type_text,inventory,model,initial_hwnd,approve_visual=None):
        self.goal=goal;self.cancelled=cancelled;self.monitor=monitor;self.pointer=pointer
        self.progress=progress;self.inventory=inventory;self.model=model;self.initial_hwnd=initial_hwnd
        self.d=desktop.Desktop(monitor,pointer,cancelled,progress,type_text)
        self.target_item=None;self.target_path="";self.last_scene=None;self.approve_visual=approve_visual;self.known_windows={}
        self.search_anchor=None
    def stop(self):return self.d.stop()
    def wait(self,seconds):
        until=time.monotonic()+seconds
        while not self.stop() and time.monotonic()<until:time.sleep(.06)
    def recover_window(self,item,path,seconds=6):
        """A real GUI may replace its startup/splash HWND. Rebind only the
        same exact installation identity and never re-launch on uncertain input."""
        end=time.monotonic()+seconds
        while time.monotonic()<end and not self.stop():
            self.d.idle(timeout=90)
            candidates=[h for h in app_actions._visible_windows() if match(h,item,path)]
            fg=U.GetForegroundWindow()
            target=fg if fg in candidates else candidates[0] if len(candidates)==1 else None
            if target:
                self.d.bind(target,(item["Name"],Path(app_actions.window_executable_path(target)).stem))
                self.known_windows[target]=self.d.identity
                return True
            time.sleep(.25)
        return False
    def open(self,name,url=None):
        self.progress("从 Windows 实际安装清单理解软件："+name)
        lease=self.d.idle(timeout=90)
        candidates=self.inventory()
        if engine.norm(name) in ("浏览器","默认浏览器","browser","defaultbrowser"):
            path=default_browser_path()
            if not path:raise desktop.ControlBlocked("Windows 未配置可核验的默认浏览器")
            names={entry.get("Name") for entry in shortcut_paths()
                   if not entry.get("HasArgs") and entry.get("Name") and
                   os.path.normcase(_real_exe(entry.get("Path")))==os.path.normcase(path)}
            display=next(iter(names)) if len(names)==1 else "Windows 默认浏览器 ("+Path(path).stem+")"
            item={"Name":display,"AppID":path}
        else:
            import app_catalog
            item=app_catalog.resolve(name,candidates) or engine.app_choices(name,candidates,lambda p,s:self.model(p,s,None))
            if not item:raise desktop.ControlBlocked("未唯一匹配已安装软件："+name+"；请提供开始菜单中的完整名称。")
            path=executable_path(item,shortcut_paths())
        if not _safe_item(item,path):raise desktop.ControlBlocked("不允许启动该条目或其身份无法确认")
        if url:
            url=tasks.safe_web_url(url)
            actual_default=default_browser_path()
            if not url or not path or (Path(path).name.casefold() not in app_actions.BROWSERS and os.path.normcase(path)!=os.path.normcase(actual_default)):
                raise desktop.ControlBlocked("目标不是已核验浏览器或网址无效")
        lease=self.d.idle(timeout=90)
        if self.stop() or not self.monitor.guard(lease.version):raise desktop.Reobserve("真人操作，未启动软件")
        self.progress("已匹配真实安装项："+item["Name"])
        candidates=[h for h in app_actions._visible_windows() if match(h,item,path)]
        current=U.GetForegroundWindow()
        hwnd=current if current in candidates else next(iter(candidates),None)
        guard=lambda:not self.stop() and self.monitor.guard(lease.version)
        shell_navigation.task_view(hwnd,guard,self.progress)
        if not guard():
            lease=self.d.idle(timeout=90)
        candidates=[h for h in app_actions._visible_windows() if match(h,item,path)]
        current=U.GetForegroundWindow()
        hwnd=current if current in candidates else hwnd if hwnd in candidates else next(iter(candidates),None)
        browser=bool(path and (Path(path).name.casefold() in app_actions.BROWSERS or os.path.normcase(path)==os.path.normcase(default_browser_path())))
        if hwnd:self.progress("复用现有窗口："+app_actions._title(hwnd))
        if not hwnd:
            if not self.monitor.guard(lease.version):raise desktop.Reobserve("真人操作，未启动软件")
            searched=False
            if not url:
                guard=lambda:not self.stop() and self.monitor.guard(lease.version)
                searched=shell_navigation.start_search(item["Name"],guard,self.d.type_text,self.progress)
                if not guard():raise desktop.Reobserve("真人操作使启动观察失效")
            if not searched:
                if path:subprocess.Popen([path],shell=False,cwd=str(Path(path).parent))
                else:
                    exe=str(Path(os.environ["SystemRoot"])/"explorer.exe")
                    subprocess.Popen([exe,"shell:AppsFolder\\"+item["AppID"]],shell=False)
            end=time.monotonic()+30
            while time.monotonic()<end and not self.stop():
                if not self.monitor.guard(lease.version):lease=self.d.idle(timeout=90)
                candidates=[h for h in app_actions._visible_windows() if match(h,item,path)]
                current=U.GetForegroundWindow()
                hwnd=current if current in candidates else next(iter(candidates),None)
                if hwnd:break
                time.sleep(.25)
        if not hwnd:raise desktop.ControlBlocked("已发出启动请求，但未确认应用的真实窗口："+item["Name"])
        self.d.bind(hwnd,(name,item["Name"],Path(app_actions.window_executable_path(hwnd)).stem))
        self.target_item=item;self.target_path=path;self.last_scene=None;self.known_windows={hwnd:self.d.identity}
        # The same launched target is retained if the physical user
        # intervenes. Do not restart or send input to a different window.
        for _ in range(6):
            try:
                self.d.activate(wait_timeout=90)
                self.progress("已确认真实前台："+item["Name"])
                break
            except desktop.Reobserve:
                self.progress("真人接管，暂停后重新核验同一软件")
                self.d.idle(timeout=90)
            except desktop.ControlBlocked:
                if self.d.valid() or not self.recover_window(item,path):raise
                self.progress("应用窗口已重建，使用同一安装身份重新绑定")
        else:raise desktop.ControlBlocked("多次人工操作后仍无法恢复已识别的目标窗口")
        if url:
            hwnd=self.d.hwnd
            lease=self.d.idle(timeout=90)
            guard=lambda:self.d.lease_guard(lease.version,hwnd)
            def fields():
                frame,box=screen.grab_frame(hwnd)
                return screen.inspect_frame(hwnd,frame,box,only_uia=True)[0]
            def tabs(rows):
                return {tuple(r["runtime_id"]) for r in rows if r.get("role")=="TabItem" and r.get("runtime_id")}
            previous=tabs(fields())
            previous_title=app_actions._title(hwnd)
            input_controls.perform_browser_key("new_tab",guard)
            for _ in range(5):
                self.wait(.2)
                if not guard():raise desktop.Reobserve("新标签页前台发生变化")
                rows=fields()
                empty_address=app_actions.browser_field_value(rows,"navigate")==""
                title=app_actions._title(hwnd)
                if empty_address and (tabs(rows)-previous or title!=previous_title and re.match(r"新建标签页|新标签页|New Tab",title,re.I)):break
            else:raise desktop.ControlBlocked("未确认新标签页及空白地址栏，原页面未输入网址")
            self.progress("已确认新标签页和空白地址栏，输入目标网址")
            self.d.type_text(url,guard)
            self.wait(.25)
            if not guard() or not app_actions.same_url(app_actions.browser_field_value(fields(),"navigate"),url):
                raise desktop.ControlBlocked("新标签页地址栏输入尚未核验")
            input_controls.perform_browser_key("submit_address",guard)
        if not browser:
            import desktop_navigation
            # Outside the activation retry loop: a possibly dispatched login
            # click must NEVER be retried after a replacement HWND.
            def refresh_default():
                if not self.recover_window(item,path,seconds=2):
                    raise desktop.ControlBlocked("默认进入后未找到同一应用窗口")
            desktop_navigation.enter_default_account(self.d,refresh_default,self.progress)
    @staticmethod
    def _address_matches(actual,expected):
        if app_actions.same_url(actual,expected):return True
        # A homepage may redirect to a route on the same official host.
        # Do not accept another hostname or arbitrary search results.
        try:
            p=urlsplit(expected);q=urlsplit(actual if "://" in actual else p.scheme+"://"+actual)
            return bool(p.path in ("","/") and not p.query and p.hostname and q.hostname==p.hostname and not q.username and not q.password)
        except (ValueError,TypeError):return False
    def settings_page(self,page,desired):
        import system_basics_local as basics
        if page not in basics.PAGES:return engine.Result("blocked","未知设置页面")
        route,marker=basics.PAGES[page]
        lease=self.d.idle(timeout=90)
        if self.stop() or not self.monitor.guard(lease.version):return engine.Result("cancelled","已停止")
        os.startfile("ms-settings:"+route)
        expected=Path(os.environ["SystemRoot"])/"ImmersiveControlPanel"/"SystemSettings.exe"
        for _ in range(24):
            hwnd=U.GetForegroundWindow()
            appid="windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel"
            path=app_actions.window_executable_path(hwnd) if hwnd else ""
            if hwnd and (os.path.normcase(path)==os.path.normcase(str(expected)) or
                         Path(path).name.lower()=="applicationframehost.exe" and appid in {x.casefold() for x in window_appids(hwnd)}):
                self.d.bind(hwnd,("设置","Windows 设置"))
                self.target_item={"Name":"Windows 设置","AppID":appid}
                self.target_path=str(expected)
                break
            if self.stop():return engine.Result("cancelled","已停止")
            self.wait(.25)
        else:
            item={"Name":"Windows 设置","AppID":appid}
            windows=[h for h in app_actions._visible_windows() if match(h,item,str(expected))]
            if len(windows)!=1:return engine.Result("unverified","未找到可唯一核验的设置窗口")
            self.d.bind(windows[0],("设置","Windows 设置"))
            self.target_item=item;self.target_path=str(expected)
            shell_navigation.task_view(windows[0],lambda:self.d.lease_guard(lease.version),self.progress)
            self.d.activate()
        streak=0;sent=False;previous_label=None
        for _ in range(6):
            scene=self.observe()
            if self.stop():return engine.Result("cancelled","已停止")
            matches=[r for r in scene.rows if r.get("source")=="uia" and engine._safe_row(r) and
                     re.search(marker,engine._label(r))]
            if not matches:streak=0;self.wait(.3);continue
            if desired is not None:
                row=screen.unique_observed_control([r for r in matches if "夜间" in engine._label(r)
                    and screen.state_value(r,"toggle") in ("On","Off")])
                if not row:streak=0;continue
                if screen.state_value(row,"toggle")!=desired:
                    streak=0
                    if not sent:
                        self.apply(scene,{"action":"native_state","evidence":row,"state_op":"toggle","desired_state":desired})
                        sent=True
                    continue
            labels={engine._label(r) for r in matches}
            label=previous_label if previous_label in labels else engine._label(matches[0])
            streak=streak+1 if label==previous_label else 1
            previous_label=label
            if streak==2:return engine.Result("verified","已连续两次核验"+page+"设置："+(label if desired is None else "夜间模式 "+desired))
        return engine.Result("unverified","没有回读到目标设置状态")
    def replace_catalogue_search(self,scene,title,field):
        """Click a live search editor, prove focus, replace, read back and submit once."""
        import local_playback as media
        if not title.strip() or len(title)>100 or any(c in title for c in "\r\n\t"):return "blocked"
        fresh=self.observe()
        hit=media.catalogue_search_box_recheck(fresh)
        if not hit or fresh.identity!=scene.identity or not screen.rect_close(hit["rect"],field["rect"]) or not self.d.guard(scene.raw) or not self.d.guard(fresh.raw):
            return "retry"
        # When the skin has a filled custom editor, it has no UIA value;
        # prove focus from real blinking caret before sending Ctrl+A.
        try:self.d.click(fresh.raw,hit["click"],"定位歌曲搜索输入框")
        except desktop.Reobserve:return "retry"
        except desktop.PossiblyDispatched:return "blocked"
        obs=self.d.observe()
        if obs.identity!=fresh.identity or obs.version!=fresh.raw.version or obs.box!=fresh.raw.box or not self.d.guard(obs):return "blocked"
        base=obs.frame
        focused=False
        for _ in range(8):
            self.wait(.14)
            if not self.d.guard(obs):return "blocked"
            frame,box=screen.grab_frame(obs.hwnd)
            if tuple(box)!=obs.box:return "blocked"
            if media.search_caret(base,frame,hit):
                focused=True;break
        if not focused:return "blocked"
        guard=lambda:self.d.guard(obs) and not self.stop()
        try:
            self.progress("搜索框已聚焦，替换旧歌名")
            if not guard():return "blocked"
            input_controls.perform({"action":"key_tap","keys":["ctrl","a"]},obs.frame.size,guard,lambda x,y:False)
            if not guard():return "blocked"
            self.d.type(obs,title)
        except (desktop.ControlBlocked,input_controls.InputStopped,desktop.PossiblyDispatched):
            return "blocked"
        # A fresh screenshot and two exact query reads are required before
        # Enter. No repeated type/submit if dispatch or echo is uncertain.
        after=self.observe();readback=after.raw
        if readback.identity!=obs.identity or readback.box!=obs.box or not guard() or not self.d.guard(readback):return "blocked"
        current=media.catalogue_search_box_recheck(after)
        if not current or abs(current["rect"][0]-hit["rect"][0])>6 or abs(current["rect"][1]-hit["rect"][1])>6:return "blocked"
        if not media.catalogue_query_exact(readback.frame,current,title):
            self.progress("新歌名未完整读回，不提交")
            return "blocked"
        if not guard() or not self.d.guard(readback):return "blocked"
        self.progress("已核验新歌名，提交一次搜索")
        try:input_controls.perform({"action":"key_tap","keys":["enter"]},readback.frame.size,lambda:self.d.guard(readback) and guard(),lambda x,y:False)
        except (OSError,ValueError,RuntimeError):return "uncertain"
        return "submitted"

    def locate_track(self,title,ordinal=None,*,authorized_library=False,play=False):
        """Find catalogue metadata; never infer playback from a search result."""
        # The common dispatcher independently checks self.goal on Enter. A
        # track title alone is not a search intent. Preserve the original goal
        # and scope this subtask to its explicit, literal search target.
        previous=self.goal
        self.goal="搜索"+title
        submitted=False
        uncertain_submission=False
        actions=set()
        replaced=False
        single_opened=False
        missing_entry=0
        custom_attempted=False
        try:
            for _ in range(15):
                if self.stop():return "已停止曲库搜索。"
                scene=self.observe()
                base_scene=scene
                if ordinal is not None:
                    import local_playback as media
                    # Re-read only the current window with deep local OCR to
                    # resolve faint numbered list rows and exact tab labels.
                    rows,_,_=screen.inspect_frame(scene.raw.hwnd,scene.raw.frame,scene.raw.box,deep=True)
                    scene=engine.Scene(scene.title,scene.identity,rows,scene.raw)
                    if not self.d.guard(scene.raw):continue
                    proof=media.single_result(scene,title,ordinal)
                    if proof:
                        fresh=self.observe()
                        more,_,_=screen.inspect_frame(fresh.raw.hwnd,fresh.raw.frame,fresh.raw.box,deep=True)
                        fresh=engine.Scene(fresh.title,fresh.identity,more,fresh.raw)
                        other=media.single_result(fresh,title,ordinal)
                        if other and scene.identity==fresh.identity and self.d.guard(fresh.raw) and screen.canonical(proof.get("text"))==screen.canonical(other.get("text")) and screen.same_observed_control(proof,other):
                            label="已核验单曲列表第"+str(ordinal)+"首："+other["text"]
                            self.last_catalogue_row=(title,ordinal,other["text"])
                            if not play:return label+"（已定位，尚未播放）。"
                            if not authorized_library:return label+"；请在你有权访问的播放器曲库中播放。"
                            # Only the authorized existing player UI receives a
                            # normal single-click on the freshly verified row.
                            # No audio files, streaming endpoints or downloads.
                            if not media.dispatch_verified_library_row(self.d,fresh,other,authorized_library=authorized_library):
                                return label+"；窗口状态改变，未派发播放。"
                            actual=re.sub(r"\s*TOP\s*\d+\s*\d+\s*名\s*$","",str(other["text"]),flags=re.I).strip()
                            ids={str(self.target_item["AppID"]),Path(self.target_path).name,Path(self.target_path).stem}
                            if media.verify(actual,ids,self.stop):return label+"；已核验播放中。"
                            return label+"；已单击歌名，播放器尚未回报可核验播放状态，不重复点击。"
                    nav=media.single_tab(rows)
                    if nav and not single_opened:
                        # Require exact query echo before changing category.
                        tab,_=nav
                        current=media.search_query_visible(scene,title,tab)
                        if current:
                            labels={screen.canonical(r.get("text")) for r in rows if screen.trustworthy_observation(r) and r["rect"][1]>tab["rect"][3]}
                            if not ("播放全部" in labels and any(x.endswith("下载全部") or x.endswith("批量操作") for x in labels)):
                                self.progress("已识别单曲分类，进入歌曲列表")
                                self.d.click(scene.raw,tab["rect"],"单曲分类")
                            single_opened=True;submitted=True;continue
                    if submitted:
                        self.wait(.5);continue
                    # The skin draws its actual editor without a UIA Edit.
                    # Use a freshly observed magnifier + contour even when
                    # the placeholder has been replaced by the previous query.
                    if not custom_attempted and Path(getattr(self,"target_path","")).name.casefold()=="kugou.exe":
                        field=media.catalogue_search_box_recheck(scene)
                        if field:
                            result=self.replace_catalogue_search(scene,title,field)
                            if result=="retry":continue
                            custom_attempted=True
                            if result in ("submitted","uncertain"):
                                submitted=True;uncertain_submission=result=="uncertain";continue
                            return "已找到曲库搜索框，但无法可靠核验替换后的歌名；未重复输入或提交。"
                    # Keep the actual guarded native search focus.
                    scene=base_scene
                proof=engine.lookup_engine.result_evidence(scene.rows,title) if ordinal is None else None
                if proof:
                    fresh=self.observe()
                    other=engine.lookup_engine.result_evidence(fresh.rows,title)
                    if (other and fresh.identity==scene.identity and self.d.guard(fresh.raw)
                            and screen.same_observed_control(proof,other)):
                        return "已在"+scene.title+"定位到《"+title+"》的搜索结果（尚未核验播放）。"
                if submitted:
                    self.wait(.5);continue
                choice=engine.lookup_engine.grounded_next(scene.rows,title,web_page=True)
                if not choice:
                    # A known native search field may already contain the last
                    # search term. Replace only that one field, never a document,
                    # chat composer, browser address bar or unknown visual input.
                    fields=[r for r in scene.rows if engine.lookup_engine.search_field(r)
                            and not engine.lookup_engine.browser_chrome_field(r)
                            and r.get("editable") and r.get("value_known") and r.get("value")]
                    field=screen.unique_observed_control(fields)
                    if field and screen.canonical(field["value"])!=screen.canonical(title) and not replaced:
                        if not field.get("focused"):
                            choice={"action":"click","target":field["id"]}
                        else:
                            fresh,row=self._fresh_row(scene,{"action":"replace_search","evidence":field})
                            if not row.get("focused") or row.get("value")!=field["value"] or not engine.lookup_engine.search_field(row):
                                continue
                            guard=lambda:self.d.guard(fresh.raw)
                            if not guard():continue
                            self.progress("替换已核验的旧搜索词")
                            replaced=True
                            try:
                                input_controls.perform({"action":"key_tap","keys":["ctrl","a"]},fresh.raw.frame.size,guard,lambda x,y:False)
                                if not guard():return "真人操作打断了搜索词替换，未继续输入。"
                                self.d.type(fresh.raw,title)
                            except (desktop.ControlBlocked,input_controls.InputStopped):
                                return "搜索词替换可能已派发，未重复操作。"
                            continue
                    if not choice:
                        anchors=[r for r in scene.rows if engine._safe_row(r) and engine.search_label(engine._label(r))]
                        anchor=screen.unique_observed_control(anchors)
                        if not anchor:
                            missing_entry+=1
                            if missing_entry>=4:return "未确认唯一可操作的曲库搜索入口。"
                            self.wait(.4);continue
                        choice={"action":"click","target":anchor["id"]}
                action=engine.action_for(scene,choice,self.goal)
                signature=engine.signature(action)
                if signature in actions:
                    self.wait(.3);continue
                self.progress("曲库搜索："+choice["action"])
                try:
                    self.apply(scene,action)
                except desktop.Reobserve:
                    # Human input or an expired observation: obtain a fresh one.
                    continue
                except desktop.PossiblyDispatched:
                    # Never blindly repeat an Enter whose result is uncertain.
                    if choice["action"]=="key":submitted=True;uncertain_submission=True;continue
                    return "曲库操作可能已经派发，未重复操作或认定成功。"
                actions.add(signature)
                submitted=choice["action"]=="key" and choice.get("key")=="enter"
            if uncertain_submission:return "搜索提交结果不明确，未重复提交。"
            return "已提交歌名搜索，结果列表尚未核验。" if submitted else "未确认曲库搜索结果。"
        finally:
            self.goal=previous

    def first_video(self,scene,site):
        if not self.d.guard(scene.raw):return None
        def read():
            proc=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-File",
                str(Path(__file__).with_name("video_links_local.ps1")),str(scene.raw.hwnd)],
                capture_output=True,timeout=8,encoding="utf-8-sig",creationflags=subprocess.CREATE_NO_WINDOW)
            host=urlsplit(site).hostname or ""
            rows=[]
            for row in json.loads(proc.stdout or "[]"):
                link_host=urlsplit(row["url"]).hostname
                if link_host!=host and not (host.startswith("www.") and (link_host or "").endswith("."+host[4:])):continue
                if screen.valid_rect(row["rect"],scene.raw.box):rows.append(row)
            if not rows:return None
            rows.sort(key=lambda r:(r["rect"][1],r["rect"][0]))
            top=rows[0]
            same=[r for r in rows if r["url"]==top["url"] and r["name"]]
            if not same:return None
            link=min(same,key=lambda r:len(r["name"]))
            return link["name"],link["url"],link["rect"]
        item=read()
        if not item or item!=read() or not self.d.guard(scene.raw):return None
        self.d.click(scene.raw,item[2],"首个视频")
        self.play_clicked=False
        return item

    def video_playing(self,target):
        scene=self.observe()
        address=app_actions._browser_address(scene.raw.hwnd,self.cancelled) or ""
        wanted=urlsplit(target[1]);actual=urlsplit(address if "://" in address else "https://"+address)
        if (actual.hostname,actual.path.rstrip("/"))!=(wanted.hostname,wanted.path.rstrip("/")):return False
        if wanted.path=="/watch" and parse_qs(wanted.query).get("v")!=parse_qs(actual.query).get("v"):return False
        def audible(rows):
            return any(r.get("role")=="TabItem" and r.get("selected") is True and
                       re.search(r"音频正在播放|正在播放音频|audio playing",r.get("text",""),re.I) for r in rows)
        if audible(scene.rows):
            fresh=self.observe()
            return fresh.identity==scene.identity and audible(fresh.rows) and self.d.guard(fresh.raw)
        play=screen.unique_observed_control([r for r in scene.rows if r.get("source")=="uia" and
            r.get("role")=="Button" and engine.norm(r.get("text","")) in ("播放","play","播放视频")])
        if play and not self.play_clicked:
            self.play_clicked=True
            self.apply(scene,{"action":"click","evidence":play})
        return False

    def search_result_url(self,site,term,scene):
        if not self.d.guard(scene.raw):return ""
        address=app_actions._browser_address(scene.raw.hwnd,self.cancelled)
        if not address:return ""
        parsed=urlsplit(address if "://" in address else "https://"+address)
        host=urlsplit(site).hostname or ""
        same_site=parsed.hostname==host or (host.startswith("www.") and
                  (parsed.hostname or "").endswith("."+host[4:]))
        if not same_site:return ""
        segments=[unquote(x) for x in parsed.path.split("/") if x]
        query=parse_qs(parsed.query)
        in_route=any(s.casefold() in ("search","results") and term==t for s,t in zip(segments,segments[1:]))
        in_query=any(term in query.get(k,[]) for k in ("q","query","keyword","search","search_query"))
        if not (in_route or in_query) or not self.d.guard(scene.raw):return ""
        return address
    def verify_url(self,url):
        for _ in range(3):
            obs=self.d.observe()
            value=app_actions._browser_address(obs.hwnd,self.cancelled)
            if self.d.guard(obs) and self._address_matches(value,url):
                fresh=self.d.observe()
                if self.d.guard(fresh) and self._address_matches(app_actions._browser_address(fresh.hwnd,self.cancelled),url):return True
            self.wait(.3)
        return False
    def open_receipt(self):
        obs=self.d.observe()
        if not self.d.guard(obs):raise desktop.Reobserve("前台身份已变化")
        return app_actions._title(obs.hwnd)
    def current(self):
        hwnd=self.initial_hwnd or U.GetForegroundWindow()
        if not hwnd or desktop.pid(hwnd)==os.getpid() or not app_actions._title(hwnd):
            raise desktop.ControlBlocked("未找到明确的当前软件窗口")
        exe=app_actions.window_executable_path(hwnd);name=app_actions._title(hwnd)
        if not exe or engine.risk(name) or tasks._BLOCK_APP.fullmatch(Path(exe).stem):
            raise desktop.ControlBlocked("当前窗口不是可安全操作的软件")
        self.d.bind(hwnd,(name,Path(exe).stem));self.last_scene=None;self.known_windows={hwnd:self.d.identity}
    def search_focus(self,obs,rows):
        if not self.search_anchor:return None
        hwnd,version,rect,query=self.search_anchor
        if (hwnd,version)!=(obs.hwnd,obs.version):return None
        left,top,right,bottom=rect
        height=bottom-top
        area=(max(obs.box[0],left-height),max(obs.box[1],top-height//2),
              min(obs.box[2],right+height*2),min(obs.box[3],bottom+height//2))
        nearby=[r for r in rows if r.get("source")=="ocr" and engine._safe_row(r)
                and screen.overlapping_rect(area,r["rect"])]
        if query:
            if not any(engine.norm(query) in engine.norm(engine._label(r)) for r in nearby):return None
        else:
            # A static vertical stroke is not a caret. Read multiple frames after
            # the grounded click, and require a narrow blinking pixel difference.
            base=obs.frame.crop(area).convert("L")
            for _ in range(5):
                self.wait(.14)
                if not self.d.guard(obs):return None
                frame,box=screen.grab_frame(hwnd)
                if tuple(box)!=obs.box:return None
                delta=ImageChops.difference(base,frame.crop(area).convert("L")).point(lambda p:255 if p>35 else 0)
                blink=delta.getbbox()
                if blink and 1<=blink[2]-blink[0]<=3 and 8<=blink[3]-blink[1]<=height*2:break
            else:return None
        return {"id":"F1","source":"visual_focus","role":"Edit","text":"搜索","rect":rect,
                "focused":True,"editable":True,"value_known":True,"value":query}
    def observe(self):
        # A directly owned modal from the *same* application can be inspected.
        # Never adopt an unrelated foreground window just because it appeared.
        for _ in range(3):
            new=U.GetForegroundWindow()
            if self.last_scene and new!=self.d.hwnd:
                identity=(desktop.pid(new),desktop.owner(new),app_actions.window_executable_path(new).casefold()) if new else None
                if identity and self.known_windows.get(new)==identity:
                    # An already verified parent can regain focus after its
                    # owned modal closes. No new app is adopted.
                    self.d.bind(new,self.d.names)
                elif self.monitor.guard(self.last_scene.raw.version) and new and desktop.pid(new)==desktop.pid(self.d.hwnd) and U.GetWindow(new,4)==self.d.hwnd:
                    self.d.bind(new,self.d.names);self.known_windows[new]=self.d.identity
            if not self.d.valid() and self.target_item:
                if not self.recover_window(self.target_item,self.target_path):
                    raise desktop.ControlBlocked("原应用窗口已关闭或无法唯一恢复")
            obs=self.d.observe()
            title=app_actions._title(obs.hwnd)
            if AI_CONTROL.search(title):raise desktop.ControlBlocked("禁止消耗第三方 AI 额度")
            rows,errors,_=screen.inspect_frame(obs.hwnd,obs.frame,obs.box,deep=False)
            if self.d.guard(obs):
                focus=self.search_focus(obs,rows)
                if focus:rows=rows+[focus]
                scene=engine.Scene(title,obs.identity,rows,obs)
                self.last_scene=scene;return scene
        raise desktop.ControlBlocked("真人操作或窗口变化导致观察连续失效")
    def image(self,scene):return screen.vision_image(scene.raw.frame,scene.raw.box,limit=896)[0]
    def marked(self,scene,visible_ids=()):
        return visual_agent.mark_regions(scene.raw.frame,scene.raw.box,scene.rows,limit=8,visible_ids=visible_ids)
    def _approve_region(self,scene,action):
        if not self.approve_visual:raise ValueError("未知图标无法在无人确认时自动点击")
        rect=tuple(action["evidence"]["rect"])
        if not self.d.guard(scene.raw):raise desktop.Reobserve("旧视觉候选失效")
        if not self.approve_visual(scene,rect,self.goal):raise desktop.ControlBlocked("已取消不明确视觉控件点击")
        fresh=self.observe()
        if fresh.identity!=scene.identity or fresh.raw.box!=scene.raw.box:raise desktop.Reobserve("确认后窗口或几何变化")
        if max(ImageStat.Stat(ImageChops.difference(scene.raw.frame.crop(rect),fresh.raw.frame.crop(rect))).mean)>2:
            raise desktop.Reobserve("确认后图标像素改变")
        if any(engine.risk(r.get("text","")) and screen.overlapping_rect(rect,r["rect"]) for r in fresh.rows):
            raise ValueError("未知图标区域与敏感控件重叠")
        self.d.click(fresh.raw,rect,"用户确认的真实视觉区域")
    def _fresh_row(self,scene,action):
        obs=scene.raw
        if not self.d.guard(obs):raise desktop.Reobserve("旧观察已失效")
        original=action.get("evidence",{})
        if not original:return None
        fresh=self.observe()
        if fresh.identity!=scene.identity or not self.d.guard(obs):raise desktop.Reobserve("当前窗口/真人版本变化")
        if original.get("source")=="uia":
            matches=[r for r in fresh.rows if screen.same_native_identity(original,r)]
        else:
            matches=[r for r in fresh.rows if r.get("source")==original.get("source")
                     and engine.norm(engine._label(original))==engine.norm(engine._label(r))
                     and screen.same_observed_control(original,r)]
        row=screen.unique_observed_control(matches)
        if not row or not engine._safe_row(row):raise desktop.Reobserve("未重新找到同一控件")
        if action["action"]=="type" and not (row.get("focused") and (screen.focused_empty_edit(fresh.rows) or row.get("source")=="visual_focus" and not row.get("value"))):raise desktop.Reobserve("输入框焦点或空白状态变化")
        return fresh,row
    def apply(self,scene,action):
        # File writes, destructive/externally consequential actions and paid AI
        # are handled only by existing explicit permission-controlled tools.
        exe=app_actions.window_executable(scene.raw.hwnd)
        if permissions.gui_write_risk(action,self.goal,scene.title,exe):
            raise ValueError("可能写入文件或生成项目，需使用已有路径确认工具")
        if engine.risk(scene.title) or engine.risk(action.get("evidence",{}).get("text","")):
            raise ValueError("敏感目标，不能自主派发")
        kind=action["action"]
        if kind=="click":
            if action.get("manual_visual"):return self._approve_region(scene,action)
            fresh,row=self._fresh_row(scene,action)
            self.search_anchor=None
            if engine.lookup_engine.search_field(row) and not engine.lookup_engine.browser_chrome_field(row):
                if not self.d.guard(fresh.raw):raise desktop.Reobserve("输入框的前台观察已失效")
                screen._native_dispatch(fresh.raw.hwnd,row,"focus")
                return
            self.d.click(fresh.raw,row["rect"],row.get("text","控件"))
            if row.get("source")=="ocr" and engine.search_label(engine._label(row)):
                self.search_anchor=(fresh.raw.hwnd,fresh.raw.version,tuple(row["rect"]),"")
        elif kind=="native_state":
            fresh,row=self._fresh_row(scene,action)
            operation=action["state_op"];desired=action["desired_state"]
            before=screen.state_value(row,operation)
            if before is None or before==desired:raise desktop.Reobserve("原生选择状态已变化")
            guard=lambda:self.d.guard(fresh.raw)
            l,t,r,b=row["rect"];x,y=(l+r)//2,(t+b)//2
            if not guard() or not desktop.point_belongs(fresh.raw.hwnd,x,y):raise desktop.Reobserve("控件不在真实前台可见区域")
            # Keep the original ZD pointer and human-input guard. The UIA
            # provider performs a semantic Select/Expand instead of guessing
            # where on a large list item a physical click will land.
            try:
                if self.pointer and self.pointer.show(x,y,"click",wait=True) and not self.pointer.hold(guard,.32):raise desktop.Reobserve("真人接管，未选择")
                if not guard():raise desktop.Reobserve("真人接管，未选择")
                screen.invoke_state(fresh.raw.hwnd,row,operation,desired)
            except screen.StaleControl as exc:raise desktop.Reobserve(str(exc)) from exc
            except desktop.Reobserve:raise
            except Exception as exc:raise desktop.PossiblyDispatched("原生选择可能已经派发") from exc
            finally:
                if self.pointer:self.pointer.hold(guard,.32);self.pointer.hide(wait=True)
        elif kind=="type":
            fresh,row=self._fresh_row(scene,action)
            self.d.type(fresh.raw,action["text"])
            if row.get("source")=="visual_focus":self.search_anchor=(*self.search_anchor[:3],action["text"])
        elif kind=="scroll":
            fresh,row=self._fresh_row(scene,action)
            if not screen.can_scroll(row,action["amount"]):raise desktop.Reobserve("滚动状态变化")
            if not self.d.guard(fresh.raw):raise desktop.Reobserve("真人接管")
            try:screen.invoke_scroll(fresh.raw.hwnd,row,action["amount"])
            except screen.StaleControl as exc:raise desktop.Reobserve(str(exc)) from exc
            except Exception as exc:raise desktop.PossiblyDispatched("滚动可能已经派发") from exc
        elif kind=="key_tap":
            obs=self.d.observe()
            if obs.identity!=scene.identity or obs.version!=scene.raw.version:raise desktop.Reobserve("键盘目标变化")
            if action["keys"]==["enter"]:
                fresh=self.observe()
                engine.action_for(fresh,{"action":"key","key":"enter"},self.goal)
                target=action.get("evidence") or {}
                if target:
                    if not any(r.get("focused") and r.get("value_known") and r.get("value")==target.get("value")
                               and (screen.same_native_identity(target,r) or (target.get("source")==r.get("source")=="visual_focus" and screen.same_observed_control(target,r)))
                               for r in fresh.rows):
                        raise desktop.Reobserve("搜索框或搜索词已变化，未提交")
                obs=fresh.raw
            self.search_anchor=None
            guard=lambda:self.d.guard(obs)
            if not guard():raise desktop.Reobserve("键盘目标失效")
            try:input_controls.perform({"action":"key_tap","keys":action["keys"]},obs.frame.size,guard,lambda x,y:False)
            except Exception as exc:raise desktop.PossiblyDispatched("按键可能已经派发") from exc
        else:raise ValueError("不支持的通用动作")
