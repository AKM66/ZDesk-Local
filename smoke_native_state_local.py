"""Opt-in WinRT/UIA read-only test fixture; no activation, no desktop input."""
import base64,subprocess,time
import screen_local as s

FIXTURE=r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName PresentationFramework,PresentationCore,WindowsBase
$w=[Windows.Window]::new()
$w.Title='ZDesk isolated native state fixture'
$w.ShowActivated=$false;$w.ShowInTaskbar=$false
$w.Width=280;$w.Height=250
$w.Left=[Windows.SystemParameters]::WorkArea.Right-285
$w.Top=[Windows.SystemParameters]::WorkArea.Bottom-255
$w.WindowStyle='None';$w.ResizeMode='NoResize';$w.Topmost=$false
$panel=[Windows.Controls.StackPanel]::new()
function Name-Control($control,$id,$name) {
 [Windows.Automation.AutomationProperties]::SetAutomationId($control,$id)
 [Windows.Automation.AutomationProperties]::SetName($control,$name)
}
$check=[Windows.Controls.CheckBox]::new();$check.Content='Wrap preview';$check.IsChecked=$false
Name-Control $check 'QA_Check' 'Wrap preview'
$panel.Children.Add($check)|Out-Null
$r1=[Windows.Controls.RadioButton]::new();$r1.Content='Basic view';$r1.GroupName='QA';$r1.IsChecked=$true
Name-Control $r1 'QA_Radio1' 'Basic view'
$r2=[Windows.Controls.RadioButton]::new();$r2.Content='Detailed view';$r2.GroupName='QA';$r2.IsChecked=$false
Name-Control $r2 'QA_Radio2' 'Detailed view'
$panel.Children.Add($r1)|Out-Null;$panel.Children.Add($r2)|Out-Null
$tabs=[Windows.Controls.TabControl]::new();$tabs.Height=70
$t1=[Windows.Controls.TabItem]::new();$t1.Header='General';Name-Control $t1 'QA_Tab1' 'General'
$t2=[Windows.Controls.TabItem]::new();$t2.Header='Display';Name-Control $t2 'QA_Tab2' 'Display'
$tabs.Items.Add($t1)|Out-Null;$tabs.Items.Add($t2)|Out-Null;$tabs.SelectedIndex=0
$panel.Children.Add($tabs)|Out-Null
$exp=[Windows.Controls.Expander]::new();$exp.Header='Details';$exp.IsExpanded=$false
Name-Control $exp 'QA_Expand' 'Details'
$details=[Windows.Controls.TextBlock]::new();$details.Text='Synthetic details';$exp.Content=$details
$panel.Children.Add($exp)|Out-Null
$w.Content=$panel
$w.Show();$w.UpdateLayout()
$hwnd=([Windows.Interop.WindowInteropHelper]::new($w)).Handle
[Console]::WriteLine('HWND '+$hwnd.ToInt64());[Console]::Out.Flush()
$timer=[Windows.Threading.DispatcherTimer]::new();$timer.Interval=[TimeSpan]::FromSeconds(5)
$timer.Add_Tick({
 $timer.Stop()
 # Change only fixture controls from fixture code, never dispatch desktop input.
 $check.IsChecked=$true;$r2.IsChecked=$true;$tabs.SelectedIndex=1;$exp.IsExpanded=$true
 $w.UpdateLayout()
 [Console]::WriteLine('CHANGED');[Console]::Out.Flush()
})
$timer.Start()
$close=[Windows.Threading.DispatcherTimer]::new();$close.Interval=[TimeSpan]::FromSeconds(14)
$close.Add_Tick({$close.Stop();$w.Close();[Windows.Threading.Dispatcher]::CurrentDispatcher.InvokeShutdown()})
$close.Start();[Windows.Threading.Dispatcher]::Run()
"""

def main():
    fg=s.USER.GetForegroundWindow()
    proc=subprocess.Popen(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-STA","-EncodedCommand",base64.b64encode(FIXTURE.encode("utf-16-le")).decode("ascii")],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        line=proc.stdout.readline().strip();assert line.startswith("HWND "),line
        hwnd=int(line.split()[1]);box=(0,0,10000,10000)
        wanted={"QA_Check":("toggle","Off","On"),"QA_Radio2":("select",False,True),"QA_Tab2":("select",False,True),"QA_Expand":("expand","Collapsed","Expanded")}
        def read():
            rows=s.make_targets(s.probe(hwnd),box)
            result={r.get("automation_id"):r for r in rows if r.get("automation_id") in wanted}
            assert set(result)==set(wanted),[(r.get("role"),r.get("automation_id"),r.get("expand_state")) for r in rows]
            return result
        before=read()
        for key,(op,old,new) in wanted.items():
            assert s.state_value(before[key],op)==old,(key,before[key])
        assert proc.stdout.readline().strip()=="CHANGED"
        after=read()
        for key,(op,old,new) in wanted.items():
            assert before[key]["runtime_id"]==after[key]["runtime_id"],key
            assert s.state_readback(before[key],list(after.values()),op,new),key
            print(key,before[key]["role"],before[key]["native_role"],old,"->",new)
        assert s.USER.GetForegroundWindow()==fg,"fixture activated"
        for key,op,value in (("QA_Check","toggle","Off"),("QA_Expand","expand","Collapsed")):
            try:s.invoke_state(hwnd,after[key],op,value)
            except s.StaleControl:pass
            else:raise AssertionError("nonforeground dispatch was not refused")
        print("PASS real native state readback for 4 controls; nonforeground Toggle/Expand dispatch refused")
    finally:
        if proc.poll() is None:proc.terminate()
        proc.wait(timeout=5)

if __name__=="__main__":main()
