param([long]$Window)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
$root=[Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Window)
$type=[Windows.Automation.AutomationElement]::ControlTypeProperty
$doc=$root.FindFirst(4,[Windows.Automation.PropertyCondition]::new($type,[Windows.Automation.ControlType]::Document))
$items=@(if($doc){
 foreach($e in $doc.FindAll(4,[Windows.Automation.PropertyCondition]::new($type,[Windows.Automation.ControlType]::Hyperlink))){
  try {
   $c=$e.Current
   if($c.IsOffscreen -or !$c.IsEnabled){continue}
   $pattern=$null
   if(!$e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern,[ref]$pattern)){continue}
   $url=$pattern.Current.Value
   if($url -notmatch '^https?://[^/]+/(?:video/[^/?#]+|watch\?v=[^&]+)'){continue}
   $r=$c.BoundingRectangle
   if(!$r.IsEmpty -and $r.Width -gt 3 -and $r.Height -gt 3){
    [pscustomobject]@{name=$c.Name;url=$url;rect=@([int]$r.Left,[int]$r.Top,[int]$r.Right,[int]$r.Bottom)}
   }
  }catch{}
 }
})
ConvertTo-Json -InputObject $items -Compress
