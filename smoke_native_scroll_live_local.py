"""Opt-in true foreground ScrollPattern acceptance, only on our own test window."""
import base64,ctypes,subprocess,time
from ctypes import wintypes
from pathlib import Path
import tempfile
import file_permissions as permissions
import screen_local as screen
import visual_agent as visual

FIXTURE=r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName PresentationFramework,PresentationCore,WindowsBase
$w=[Windows.Window]::new()
$w.Title='ZDesk isolated foreground navigation acceptance'
$w.Width=330;$w.Height=265;$w.ShowInTaskbar=$false
$w.WindowStartupLocation='CenterScreen';$w.ResizeMode='NoResize'
$scroll=[Windows.Controls.ScrollViewer]::new()
[Windows.Automation.AutomationProperties]::SetAutomationId($scroll,'QA_LiveScroll')
$scroll.VerticalScrollBarVisibility='Auto'
$panel=[Windows.Controls.StackPanel]::new()
for($i=1;$i -le 40;$i++){
  $t=[Windows.Controls.Button]::new()
  $t.Content="Synthetic row $i";$t.Height=27
  $panel.Children.Add($t)|Out-Null
}
$scroll.Content=$panel;$w.Content=$scroll
$w.Show();$w.UpdateLayout();$w.Activate()|Out-Null
$h=([Windows.Interop.WindowInteropHelper]::new($w)).Handle
[Console]::WriteLine("HWND "+$h.ToInt64());[Console]::Out.Flush()
$close=[Windows.Threading.DispatcherTimer]::new()
$close.Interval=[TimeSpan]::FromSeconds(35)
$close.Add_Tick({$close.Stop();$w.Close();[Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown()})
$close.Start()
[Windows.Threading.Dispatcher]::Run()
"""

def main():
    u=ctypes.windll.user32
    prior=u.GetForegroundWindow()
    p=subprocess.Popen(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-STA","-EncodedCommand",
        base64.b64encode(FIXTURE.encode("utf-16-le")).decode("ascii")],stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,text=True,encoding="utf-8",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        line=p.stdout.readline().strip()
        if not line.startswith("HWND "):raise RuntimeError("Isolated fixture did not open")
        hwnd=int(line.split()[1])
        pid=wintypes.DWORD();u.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        if pid.value==p.pid and u.GetForegroundWindow()==prior:
            # Single ordinary focus request for our own created fixture only.
            u.SetForegroundWindow(hwnd);time.sleep(.15)
        if pid.value!=p.pid or u.GetForegroundWindow()!=hwnd:
            print("BLOCKED: own fixture not confirmed foreground; no OS action", "pid_confirmed",pid.value==p.pid)
            return 2
        rect=wintypes.RECT();u.GetWindowRect(hwnd,ctypes.byref(rect));box=(rect.left,rect.top,rect.right,rect.bottom)
        def read():
            if u.GetForegroundWindow()!=hwnd:raise RuntimeError("Focus changed; no further input")
            return screen.make_targets(screen.probe(hwnd),box)
        with tempfile.TemporaryDirectory(dir=permissions.state_root()/"tmp",prefix="native-nav-live-") as tmp:
            session=visual.Session("查找 Synthetic row 12","isolated-navigation",path=Path(tmp)/"skills.json")
            targets=read()
            if visual.located_readonly(session.goal,targets):raise RuntimeError("Fixture target unexpectedly visible initially")
            for _ in range(6):
                session.state(targets,"",settle=False)
                found=visual.located_readonly(session.goal,targets)
                if found:
                    verified=visual.fresh_located(session.goal,targets,read())
                    if not verified:raise RuntimeError("Two independent reads disagree")
                    print("VERIFIED:",verified["text"],"native scroll dispatches:",session.dispatched,"clicks: 0")
                    return 0
                plan=visual.seek_navigation(session.goal,targets,session)
                if not plan:raise RuntimeError("No reliable native seek target")
                action=visual.action_policy(plan,targets,box,session.goal)
                if not action.get("native_scroll") or action.get("manual_only"):
                    raise RuntimeError("Native action not safely resolved")
                if not session.can_attempt(action):raise RuntimeError("Native action not eligible")
                session.record(action)
                if u.GetForegroundWindow()!=hwnd:raise RuntimeError("Focus changed")
                screen.invoke_scroll(hwnd,action["evidence"],action["amount"])
                time.sleep(.2);fresh=read()
                if not screen.scroll_progress(action["evidence"],fresh,action["amount"]):
                    raise RuntimeError("Native scroll movement not verified")
                current=next(t["scroll_v_percent"] for t in fresh if screen.same_native_identity(t,action["evidence"]))
                print("Real ScrollPattern",action["evidence"]["scroll_v_percent"],"->",current,flush=True)
                targets=fresh
            raise RuntimeError("Target not located within six pages")
    finally:
        # Only our disposable fixture process; never close an existing app.
        if p.poll() is None:p.terminate()
        p.wait(timeout=5)

if __name__=="__main__":raise SystemExit(main())
