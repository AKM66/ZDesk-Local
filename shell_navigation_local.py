"""Windows shell navigation, separate from model-directed in-app keystrokes."""
import ctypes
import json
import os
import subprocess
import time
from pathlib import Path

import app_actions
import input_controls
import screen_local as screen

U=ctypes.windll.user32
WINDOWS=Path(os.environ["SystemRoot"]).resolve()

def shell_kind(hwnd):
    if not hwnd:return ""
    path=Path(app_actions.window_executable_path(hwnd)).resolve()
    cls=ctypes.create_unicode_buffer(128)
    U.GetClassNameW(hwnd,cls,128)
    if path==WINDOWS/"explorer.exe" and cls.value=="XamlExplorerHostIslandWindow" and app_actions._title(hwnd) in ("任务视图","Task View"):
        return "view"
    if WINDOWS/"SystemApps" in path.parents and path.name.lower() in ("searchhost.exe","searchapp.exe","startmenuexperiencehost.exe"):
        return "start"
    return ""

def shortcut(keys,guard):
    input_controls._perform_validated({"action":"key_tap","codes":keys},guard,lambda x,y:False)

def enter_shell(kind,keys,guard):
    if not guard():return 0
    if shell_kind(U.GetForegroundWindow())!=kind:shortcut(keys,guard)
    end=time.monotonic()+3
    while guard() and time.monotonic()<end:
        hwnd=U.GetForegroundWindow()
        if shell_kind(hwnd)==kind:return hwnd
        time.sleep(.12)
    return 0

def dismiss(hwnd,guard):
    if guard() and U.GetForegroundWindow()==hwnd and shell_kind(hwnd):shortcut((27,),guard)

# The task-view thumbnails live under the focused XAML list, which can be
# hosted outside the foreground Explorer HWND. Read the actual sibling items.
ITEMS=r"""
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
$e=[Windows.Automation.AutomationElement]::FocusedElement
if ($e.Current.ControlType -ne [Windows.Automation.ControlType]::ListItem){return}
$p=[Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($e)
$rows=@(foreach($item in $p.FindAll(2,[Windows.Automation.Condition]::TrueCondition)){
 if($item.Current.ControlType -eq [Windows.Automation.ControlType]::ListItem){
 $r=$item.Current.BoundingRectangle
 if(!$r.IsEmpty){[pscustomobject]@{name=$item.Current.Name;rect=@($r.Left,$r.Top,$r.Right,$r.Bottom)}}
 }})
ConvertTo-Json -InputObject $rows -Compress
"""

def task_view(target,guard,progress):
    hwnd=enter_shell("view",(91,9),guard)
    if not hwnd:return False
    try:
        def read():
            proc=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",ITEMS],
                capture_output=True,encoding="utf-8-sig",timeout=5,creationflags=subprocess.CREATE_NO_WINDOW)
            return json.loads(proc.stdout or "[]")
        progress("Win+Tab 已打开任务视图，正在读取窗口缩略图")
        rows=read()
        if not target:return False
        title=app_actions._title(target)
        choices=[r for r in rows if title and r["name"]==title]
        verified=[r for r in read() if r in choices]
        if not verified:return False
        l,t,r,b=verified[0]["rect"]
        x,y=round((l+r)/2),round((t+b)/2)
        shell_guard=lambda:guard() and U.GetForegroundWindow()==hwnd
        if not shell_guard():return False
        input_controls.perform({"action":"click","x":x,"y":y},(U.GetSystemMetrics(0),U.GetSystemMetrics(1)),
            shell_guard,lambda px,py:(px,py)==(x,y) and shell_guard())
        time.sleep(.3)
        return guard() and U.GetForegroundWindow()==target
    except (RuntimeError,OSError,ValueError,subprocess.TimeoutExpired):
        return guard() and U.GetForegroundWindow()==target
    finally:dismiss(hwnd,guard)

def start_search(name,guard,type_text,progress):
    hwnd=enter_shell("start",(91,),guard)
    if not hwnd:return False
    current=lambda:guard() and shell_kind(U.GetForegroundWindow())=="start"
    try:
        progress("Win 键搜索已安装应用："+name)
        type_text(name,current)
        for _ in range(3):
            time.sleep(.35)
            if not current():return False
            hwnd=U.GetForegroundWindow()
            image,box=screen.grab_frame(hwnd)
            rows,_,_=screen.inspect_frame(hwnd,image,box,deep=True)
            # Only click an explicitly labelled app result, never the edit box,
            # a web suggestion or an unverified first result.
            matches=[r for r in rows if screen.canonical(r.get("text"))==screen.canonical(name)
                     and screen.trustworthy_observation(r) and not r.get("editable")]
            categories=[r for r in rows if screen.canonical(r.get("text")) in ("应用","app","应用程序")
                        and screen.trustworthy_observation(r)]
            for row in matches:
                l,t,r,b=row["rect"]
                if not any(0<=c["rect"][1]-b<=2*(b-t) and abs(c["rect"][0]-l)<=2*(b-t) for c in categories):continue
                x,y=(l+r)//2,(t+b)//2
                focus=lambda:current() and U.GetForegroundWindow()==hwnd
                if not focus():return False
                try:input_controls.perform({"action":"click","x":x,"y":y},image.size,focus,lambda px,py:focus() and (px,py)==(x,y))
                except input_controls.InputStopped:
                    if focus():raise
                return True
        return False
    finally:dismiss(hwnd,guard)
