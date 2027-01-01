$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$req = [Console]::In.ReadToEnd() | ConvertFrom-Json
if ($req.invoke) {
    $answer=[ordered]@{ok=$false; error='UIA target unavailable'; dispatched=$false}
    try {
        Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class ZDeskForeground {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
"@
        $hwnd=[IntPtr][long]$req.hwnd
        if ([ZDeskForeground]::GetForegroundWindow() -ne $hwnd) { throw 'Foreground window changed' }
        $root=[Windows.Automation.AutomationElement]::FromHandle($hwnd)
        if ($null -eq $root) { throw 'Target window is unavailable' }
        $want=$req.invoke
        $rid=(@($want.runtime_id) -join ',')
        if (-not $rid) { throw 'No stable UIA runtime ID' }
        $walker=[Windows.Automation.TreeWalker]::ControlViewWalker
        $queue=[Collections.Generic.Queue[object]]::new();$queue.Enqueue($root)
        $clock=[Diagnostics.Stopwatch]::StartNew()
        $seen=0; $match=$null
        while($queue.Count -gt 0 -and $seen -lt 650 -and $clock.ElapsedMilliseconds -lt 2200){
            $e=$queue.Dequeue();$seen++
            try {
                if ((@($e.GetRuntimeId()) -join ',') -eq $rid) { $match=$e; break }
                $child=$walker.GetFirstChild($e);$siblings=0
                while ($null -ne $child -and $siblings -lt 300 -and $queue.Count -lt 500){
                    $queue.Enqueue($child);$siblings++;$child=$walker.GetNextSibling($child)
                }
            } catch {}
        }
        if ($null -eq $match) { throw 'UIA control disappeared or became stale' }
        $cur=$match.Current
        if ($cur.IsOffscreen -or $cur.IsPassword -or -not $cur.IsEnabled) { throw 'UIA control is not available' }
        $name=[string]$cur.Name
        $name=$name.Substring(0,[Math]::Min(100,$name.Length)).Trim()
        if ($name -cne [string]$want.native_name) { throw 'UIA accessible name changed' }
        if ($want.process_id -and $cur.ProcessId -ne [int]$want.process_id) { throw 'UIA provider process changed' }
        if ($want.native_role -and ($cur.ControlType.ProgrammaticName -replace '^ControlType.','') -cne [string]$want.native_role) { throw 'UIA control type changed' }
        if ($want.automation_id -ne $null) {
            $aid=[string]$cur.AutomationId
            if ($aid.Substring(0,[Math]::Min(80,$aid.Length)) -cne [string]$want.automation_id) { throw 'UIA automation ID changed' }
        }
        if ($want.class_name -and ([string]$cur.ClassName).Substring(0,[Math]::Min(80,([string]$cur.ClassName).Length)) -cne [string]$want.class_name) { throw 'UIA control class changed' }
        if ($want.label_origin -eq 'help') {
            $help=[string]$cur.HelpText
            if ($help.Trim() -cne [string]$want.text) { throw 'UIA help label changed' }
        } elseif ($want.label_origin -eq 'labeled_by') {
            $associated=$cur.LabeledBy
            if ($null -eq $associated -or ([string]$associated.Current.Name).Trim() -cne [string]$want.text) {throw 'UIA associated label changed'}
        } elseif ($want.label_origin -ne 'unlabeled' -and $name -cne [string]$want.text) { throw 'UIA control label changed' }
        $rect=$cur.BoundingRectangle
        $old=@($want.rect)
        if($old.Count -ne 4 -or [Math]::Abs($rect.Left-[double]$old[0]) -gt 12 -or
            [Math]::Abs($rect.Top-[double]$old[1]) -gt 12 -or [Math]::Abs($rect.Right-[double]$old[2]) -gt 12 -or
            [Math]::Abs($rect.Bottom-[double]$old[3]) -gt 12) { throw 'UIA control position changed' }
        $pattern=$null
        if ($want.operation -eq 'focus') {
            if ($cur.ControlType -ne [Windows.Automation.ControlType]::Edit -or !$cur.IsKeyboardFocusable -or [ZDeskForeground]::GetForegroundWindow() -ne $hwnd){throw 'Editor focus target changed'}
            $answer.dispatched=$true
            $match.SetFocus()
        } elseif ($want.operation -eq 'scroll') {
            if (-not $match.TryGetCurrentPattern([Windows.Automation.ScrollPattern]::Pattern,[ref]$pattern)) {throw 'Control no longer supports native ScrollPattern'}
            $sp=$pattern.Current
            if (-not $sp.VerticallyScrollable) {throw 'Vertical scrolling unavailable'}
            $percent=[double]$sp.VerticalScrollPercent
            if ([Math]::Abs($percent-[double]$want.scroll_v_percent) -gt 0.3) {throw 'Scroll position changed after observation'}
            if ($want.scroll_v_view -ne $null -and [Math]::Abs($sp.VerticalViewSize-[double]$want.scroll_v_view) -gt 0.5) {throw 'Scroll viewport changed after observation'}
            $amount=[int]$want.amount
            if ([Math]::Abs($amount) -lt 120 -or [Math]::Abs($amount) -gt 600 -or ($amount -lt 0 -and $percent -ge 99.7) -or ($amount -gt 0 -and $percent -le 0.3)) {throw 'Scroll direction or bound invalid'}
            $move=if($amount -lt 0){if([Math]::Abs($amount) -ge 480){[Windows.Automation.ScrollAmount]::LargeIncrement}else{[Windows.Automation.ScrollAmount]::SmallIncrement}}else{if([Math]::Abs($amount) -ge 480){[Windows.Automation.ScrollAmount]::LargeDecrement}else{[Windows.Automation.ScrollAmount]::SmallDecrement}}
            if ([ZDeskForeground]::GetForegroundWindow() -ne $hwnd) {throw 'Foreground window changed just before action'}
            $answer.dispatched=$true
            $pattern.Scroll([Windows.Automation.ScrollAmount]::NoAmount,$move)
        } elseif ($want.operation -in @('toggle','select','expand')) {
            if ($want.label_origin -ne 'name' -or -not $name) {throw 'Native state target has no exact accessible name'}
            if ($want.operation -eq 'toggle') {
                if (-not $match.TryGetCurrentPattern([Windows.Automation.TogglePattern]::Pattern,[ref]$pattern)) {throw 'Control no longer supports TogglePattern'}
                $actual=[string]$pattern.Current.ToggleState
                if ($actual -notin @('On','Off') -or $want.desired_state -notin @('On','Off') -or $actual -cne [string]$want.expected_state -or $actual -ceq [string]$want.desired_state) {throw 'Toggle state changed, indeterminate or already satisfied; no action'}
            } elseif ($want.operation -eq 'select') {
                if (-not $match.TryGetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern,[ref]$pattern)) {throw 'Control no longer supports SelectionItemPattern'}
                $actual=[bool]$pattern.Current.IsSelected
                if ($want.expected_state -isnot [bool] -or $want.desired_state -isnot [bool] -or -not $want.desired_state -or $actual -ne $want.expected_state -or $actual) {throw 'Selection state changed or already satisfied; no action'}
            } else {
                if (-not $match.TryGetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern,[ref]$pattern)) {throw 'Control no longer supports ExpandCollapsePattern'}
                $actual=[string]$pattern.Current.ExpandCollapseState
                if ($actual -notin @('Expanded','Collapsed') -or $want.desired_state -notin @('Expanded','Collapsed') -or $actual -cne [string]$want.expected_state -or $actual -ceq [string]$want.desired_state) {throw 'Expand/collapse state changed or unavailable; no action'}
            }
            if ([ZDeskForeground]::GetForegroundWindow() -ne $hwnd) {throw 'Foreground window changed just before action'}
            $answer.dispatched=$true
            if ($want.operation -eq 'toggle') {$pattern.Toggle()}
            elseif ($want.operation -eq 'select') {$pattern.Select()}
            elseif ($want.desired_state -eq 'Expanded') {$pattern.Expand()}
            else {$pattern.Collapse()}
        } else {
            if ($want.operation -and $want.operation -ne 'invoke') {throw 'Unknown native operation'}
            if (-not $match.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern,[ref]$pattern)) {throw 'Control no longer supports native InvokePattern'}
            if ([ZDeskForeground]::GetForegroundWindow() -ne $hwnd) { throw 'Foreground window changed just before action' }
            $answer.dispatched=$true
            $pattern.Invoke()
        }
        $answer.ok=$true;$answer.error=''
    } catch { $answer.error=$_.Exception.Message }
    $answer | ConvertTo-Json -Compress
    exit
}

$out = [ordered]@{uia=@(); ocr=@(); ocr_batches=@(); errors=@(); ocr_language='';uia_scan=$null}
$uia = [Collections.Generic.List[object]]::new()
$ocr = [Collections.Generic.List[object]]::new()
try {
    if ([long]$req.hwnd -ne 0) {
        Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase
        $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr][long]$req.hwnd)
        $walker = [Windows.Automation.TreeWalker]::ControlViewWalker
        $queue = [Collections.Generic.Queue[object]]::new()
        if ($null -ne $root) { $queue.Enqueue($root) }
        $seen = 0;$siblingCapped=$false
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $controls = @('Button','MenuItem','Edit','ComboBox','CheckBox','RadioButton','Hyperlink','TabItem','TreeItem','ListItem','DataItem','Text','Document','SplitButton','Slider','Spinner','ToggleButton','Group')
        while ($queue.Count -gt 0 -and $seen -lt 650 -and $timer.ElapsedMilliseconds -lt 1800) {
            $e = $queue.Dequeue(); $seen++
            try {
                $c = $e.Current
                $nativeRole = $c.ControlType.ProgrammaticName -replace '^ControlType.',''
                $role=$nativeRole
                # Legacy WinForms providers can expose actual native buttons as Pane.
                if ($role -in @('Pane','Custom')) {
                    $cls = [string]$c.ClassName
                    if ($cls -match '^(Button$|WindowsForms10.BUTTON.)') { $role='Button' }
                    elseif ($cls -match '^(Edit$|WindowsForms10.EDIT.)') { $role='Edit' }
                    elseif ($cls -match '^(ComboBox$|WindowsForms10.COMBOBOX.)') { $role='ComboBox' }
                    else {
                        try {
                            $pattern=$null
                            if ($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$pattern)) { $role='Button' }
                            elseif ($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$pattern)) { $role='ToggleButton' }
                            elseif ($e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$pattern)) { $role='ListItem' }
                            elseif ($e.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern,[ref]$pattern)) { $role='TreeItem' }
                        } catch {}
                    }
                }
                $scrollV=$false;$scrollP=-1.0;$scrollView=-1.0
                if ($role -in @('Pane','Custom','List','Tree','DataGrid','Document','Group') -and -not $c.IsOffscreen -and $c.IsEnabled) {
                    try {
                        $sp=$null
                        if ($e.TryGetCurrentPattern([Windows.Automation.ScrollPattern]::Pattern,[ref]$sp) -and $sp.Current.VerticallyScrollable) {
                            $scrollV=$true;$scrollP=[double]$sp.Current.VerticalScrollPercent;$scrollView=[double]$sp.Current.VerticalViewSize
                            if ($controls -notcontains $role) {$role='ScrollContainer'}
                        }
                    } catch {}
                }
                $groupActionable=$false
                if ($role -eq 'Group' -and -not $scrollV) {
                    try {$gp=$null;$groupActionable=$e.TryGetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern,[ref]$gp)} catch {}
                }
                $name = ([string]$c.Name).Trim()
                if (($controls -contains $role -or $scrollV) -and ($role -ne 'Group' -or $groupActionable -or $scrollV) -and -not $c.IsOffscreen -and -not $c.IsPassword -and $c.IsEnabled) {
                    $label=$name.Trim();$origin='name'
                    if (-not $label -and $role -notin @('Text','Document','Edit')) {
                        try { $help=([string]$c.HelpText).Trim() } catch { $help='' }
                        if ($help.Length -gt 0 -and $help.Length -le 100 -and $help -notmatch '[\x00-\x1f]') {
                            $label=$help;$origin='help'
                        } else {
                            $origin='unlabeled'
                            try {
                                $associated=$c.LabeledBy
                                if ($null -ne $associated -and $associated.Current.ProcessId -eq $c.ProcessId) {
                                    $associatedName=([string]$associated.Current.Name).Trim()
                                    if ($associatedName.Length -gt 0 -and $associatedName.Length -le 100 -and $associatedName -notmatch '[\x00-\x1f]') {
                                        $label=$associatedName;$origin='labeled_by'
                                    }
                                }
                            } catch {}
                        }
                    }
                    $b=$c.BoundingRectangle
                    if (-not $b.IsEmpty -and $b.Width -gt 2 -and $b.Height -gt 2 -and ($label.Length -gt 0 -or $role -notin @('Text'))) {
                        $editable=$false
                        if ($role -in @('Edit','Document')) {
                            try {
                                $vp=$null
                                if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern,[ref]$vp)) { $editable=-not $vp.Current.IsReadOnly }
                                elseif ($role -eq 'Edit') { $editable=$true }
                            } catch {}
                        }
                        $runtime=@();$invokable=$false;$value='';$valueKnown=$false;$automationId='';$className=[string]$c.ClassName
                        try { $runtime=@($e.GetRuntimeId()); $automationId=[string]$c.AutomationId } catch {}
                        if ($role -ne 'Text') {try { $ip=$null;$invokable=$e.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern,[ref]$ip) } catch {}}
                        if ($editable -and $c.HasKeyboardFocus) {
                            try {
                                $vp2=$null;$tp=$null
                                if($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern,[ref]$vp2)){ $value=[string]$vp2.Current.Value; $valueKnown=$true }
                                elseif($e.TryGetCurrentPattern([Windows.Automation.TextPattern]::Pattern,[ref]$tp)){ $value=[string]$tp.DocumentRange.GetText(300); $valueKnown=$true }
                            } catch {}
                        }
                        # Native selection and toggle changes are observable even without label changes.
                        $selected=$null;$toggle='';$expanded=''
                        if ($role -ne 'Text') {
                            try {$p=$null;if($e.TryGetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern,[ref]$p)){$selected=[bool]$p.Current.IsSelected}}catch{}
                            try {$p=$null;if($e.TryGetCurrentPattern([Windows.Automation.TogglePattern]::Pattern,[ref]$p)){$toggle=[string]$p.Current.ToggleState}}catch{}
                            try {$p=$null;if($e.TryGetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern,[ref]$p)){$expanded=[string]$p.Current.ExpandCollapseState}}catch{}
                        }
                        $uia.Add([ordered]@{source='uia';text=$label.Substring(0,[Math]::Min(100,$label.Length));native_name=$name.Substring(0,[Math]::Min(100,$name.Length)).Trim();label_origin=$origin;native_role=$nativeRole;scroll_vertical=$scrollV;scroll_v_percent=$scrollP;scroll_v_view=$scrollView;class_name=$className.Substring(0,[Math]::Min(80,$className.Length));process_id=[int]$c.ProcessId;selected=$selected;toggle_state=$toggle;expand_state=$expanded;role=$role;rect=@([int]$b.Left,[int]$b.Top,[int]$b.Right,[int]$b.Bottom);focused=[bool]$c.HasKeyboardFocus;editable=$editable;runtime_id=$runtime;invokable=[bool]$invokable;automation_id=$automationId.Substring(0,[Math]::Min(80,$automationId.Length));value=$value.Substring(0,[Math]::Min(300,$value.Length));value_known=[bool]$valueKnown})
                    }
                }
                $child=$walker.GetFirstChild($e)
                $siblings=0
                while ($null -ne $child -and $siblings -lt 300 -and $queue.Count -lt 500 -and $timer.ElapsedMilliseconds -lt 1800) {
                    $queue.Enqueue($child); $siblings++; $child=$walker.GetNextSibling($child)
                }
                if ($null -ne $child) {$siblingCapped=$true}
            } catch {}
        }
        $out.uia_scan=[ordered]@{seen=$seen;found=$uia.Count;remaining=$queue.Count;elapsed_ms=$timer.ElapsedMilliseconds;truncated=($siblingCapped -or $queue.Count -gt 0 -or $uia.Count -gt 140)}
    }
} catch { $out.errors += ('UIA: '+$_.Exception.Message) }
try {
    if ($req.image -or $req.images) {
        Add-Type -AssemblyName System.Runtime.WindowsRuntime
        $null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
        $null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
        $null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
        $null=[Windows.Media.Ocr.OcrEngine,Windows.Media.Ocr,ContentType=WindowsRuntime]
        $null=[Windows.Media.Ocr.OcrResult,Windows.Media.Ocr,ContentType=WindowsRuntime]
        $asyncGeneric=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1 } | Select-Object -First 1
        function Await-Result($op,[Type]$type) {
            $task=$asyncGeneric.MakeGenericMethod($type).Invoke($null,@($op))
            $task.GetAwaiter().GetResult()
        }
        $engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
        if ($null -eq $engine) { throw 'No installed OCR language for this user.' }
        $out.ocr_language=[string]$engine.RecognizerLanguage.LanguageTag
        function Read-OcrImage([string]$payload) {
            $rows=[Collections.Generic.List[object]]::new()
            $bytes=[Convert]::FromBase64String($payload)
            $ms=[IO.MemoryStream]::new($bytes)
            $ras=[System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
            try {
                $dec=Await-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
                $bmp=Await-Result ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                try {
                    $result=Await-Result ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
                    $lineIndex=0
                    foreach ($line in $result.Lines) {
                        $lineIndex++
                        $words=@($line.Words)
                        if ($words.Count -eq 0) { continue }
                        $left=[double]::MaxValue; $top=[double]::MaxValue; $right=0.0; $bottom=0.0
                        foreach ($word in $words) {
                            $b=$word.BoundingRect
                            $left=[Math]::Min($left,$b.X); $top=[Math]::Min($top,$b.Y)
                            $right=[Math]::Max($right,$b.X+$b.Width); $bottom=[Math]::Max($bottom,$b.Y+$b.Height)
                            if ($rows.Count -lt 200 -and $word.Text.Length -gt 0) {
                                $rows.Add([ordered]@{source='ocr';text=[string]$word.Text;role='word';line_id=$lineIndex;rect=@([int]$b.X,[int]$b.Y,[int]($b.X+$b.Width),[int]($b.Y+$b.Height))})
                            }
                        }
                        if ($words.Count -gt 1 -and $rows.Count -lt 220 -and $line.Text.Length -le 80) {
                            $rows.Add([ordered]@{source='ocr';text=[string]$line.Text;role='line';line_id=$lineIndex;rect=@([int]$left,[int]$top,[int]$right,[int]$bottom)})
                        }
                        if ($rows.Count -ge 220) { break }
                    }
                } finally { $bmp.Dispose() }
            } finally { $ras.Dispose(); $ms.Dispose() }
            return [ordered]@{ocr=@($rows.ToArray());error=''}
        }
        if ($req.image) {
            $one=Read-OcrImage ([string]$req.image)
            foreach ($row in $one.ocr) {$ocr.Add($row)}
        }
        if ($req.images) {
            $batch=[Collections.Generic.List[object]]::new()
            $images=@($req.images)
            if ($images.Count -gt 4) {throw 'OCR batch exceeds four crops'}
            for ($i=0;$i -lt $images.Count;$i++){
                try {
                    $one=Read-OcrImage ([string]$images[$i])
                    $batch.Add([ordered]@{index=$i;ocr=@($one.ocr);error=''})
                } catch {$batch.Add([ordered]@{index=$i;ocr=@();error=$_.Exception.Message})}
            }
            $out.ocr_batches=@($batch.ToArray())
        }
    }
} catch { $out.errors += ('OCR: '+$_.Exception.Message) }
# Dense lists may contain hundreds of plain-text elements before useful
# controls. Preserve actual focus and interaction controls first while
# reserving some read-only text for status/field inspection.
$focused=@($uia | Where-Object {$_.focused})
$actions=@($uia | Where-Object {-not $_.focused -and $_.role -ne 'Text'})
$texts=@($uia | Where-Object {-not $_.focused -and $_.role -eq 'Text'})
$focusCount=[Math]::Min(140,$focused.Count)
$textCount=[Math]::Min($texts.Count,[Math]::Min(35,140-$focusCount))
$actionCount=[Math]::Min($actions.Count,140-$focusCount-$textCount)
$textCount=[Math]::Min($texts.Count,140-$focusCount-$actionCount)
$out.uia=@($focused | Select-Object -First $focusCount)+@($actions | Select-Object -First $actionCount)+@($texts | Select-Object -First $textCount)
$out.ocr=@($ocr.ToArray())
$out | ConvertTo-Json -Depth 6 -Compress
