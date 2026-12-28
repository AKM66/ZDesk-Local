"""Opt-in isolated Windows UIA readback fixture. No activation or OS input."""
import base64,subprocess,time
import screen_local as s

FIXTURE=r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName PresentationFramework,PresentationCore,WindowsBase
$w=[Windows.Window]::new()
$w.Title='ZDesk isolated native-scroll test'
$w.ShowActivated=$false
$w.ShowInTaskbar=$false
$w.Width=225;$w.Height=182
$w.Left=[Windows.SystemParameters]::WorkArea.Right-230
$w.Top=[Windows.SystemParameters]::WorkArea.Bottom-187
$w.WindowStyle='None';$w.ResizeMode='NoResize'
$w.Topmost=$false
$scroll=[Windows.Controls.ScrollViewer]::new()
[Windows.Automation.AutomationProperties]::SetAutomationId($scroll,'QA_ScrollView')
$scroll.VerticalScrollBarVisibility='Auto'
$panel=[Windows.Controls.StackPanel]::new()
for($i=1;$i -le 60;$i++){
  $t=[Windows.Controls.TextBlock]::new()
  $t.Text='Synthetic row '+$i
  $t.Height=24
  $panel.Children.Add($t)|Out-Null
}
$scroll.Content=$panel;$w.Content=$scroll
$w.Show();$w.UpdateLayout()
$hwnd=([Windows.Interop.WindowInteropHelper]::new($w)).Handle
[Console]::WriteLine('HWND '+$hwnd.ToInt64());[Console]::Out.Flush()
$timer=[Windows.Threading.DispatcherTimer]::new()
$timer.Interval=[TimeSpan]::FromSeconds(5)
$timer.Add_Tick({
  $timer.Stop()
  $scroll.ScrollToVerticalOffset(360)
  $w.UpdateLayout()
  [Console]::WriteLine('SCROLLED');[Console]::Out.Flush()
})
$timer.Start()
$close=[Windows.Threading.DispatcherTimer]::new()
$close.Interval=[TimeSpan]::FromSeconds(13)
$close.Add_Tick({$close.Stop();$w.Close();[Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown()})
$close.Start()
[Windows.Threading.Dispatcher]::Run()
"""

def main():
    before_fg=s.USER.GetForegroundWindow()
    proc=subprocess.Popen(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-STA","-EncodedCommand",base64.b64encode(FIXTURE.encode("utf-16-le")).decode("ascii")],
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        line=proc.stdout.readline().strip();assert line.startswith("HWND "),line
        hwnd=int(line.split()[1])
        def read():
            rows=s.probe(hwnd)["uia"]
            hit=[r for r in rows if r.get("automation_id")=="QA_ScrollView" and r.get("scroll_vertical")]
            assert len(hit)==1,[(r.get("role"),r.get("automation_id"),r.get("scroll_vertical")) for r in rows]
            item=hit[0];b=item["rect"];return s.make_targets({"uia":[item]},(b[0]-5,b[1]-5,b[2]+5,b[3]+5))[0]
        start=time.perf_counter();before=read()
        assert before["scroll_v_percent"]<1,before
        assert proc.stdout.readline().strip()=="SCROLLED"
        # Fixture code moved only its own scroll viewer; UIA is read-only.
        after=read()
        print("Native readback:",before["role"],before["native_role"],before["scroll_v_percent"],"->",after["scroll_v_percent"],"view",after["scroll_v_view"],"seconds",round(time.perf_counter()-start,2))
        assert before["runtime_id"]==after["runtime_id"]
        assert s.scroll_progress(before,[after],-480)
        assert not s.scroll_progress(before,[after],480)
        assert s.USER.GetForegroundWindow()==before_fg,"fixture unexpectedly activated"
        try:s.invoke_scroll(hwnd,after,-480)
        except s.StaleControl:pass  # nonforeground dispatch rejected, no actual OS input
        else:raise AssertionError("nonforeground dispatch must be refused")
        print("PASS: same native ID and expected movement; nonforeground dispatch refused, foreground unchanged")
    finally:
        if proc.poll() is None:proc.terminate()
        proc.wait(timeout=5)

if __name__=="__main__":main()
