$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$req = [Console]::In.ReadToEnd() | ConvertFrom-Json
$out = [ordered]@{uia=@(); ocr=@(); errors=@(); ocr_language=''}
$uia = [Collections.Generic.List[object]]::new()
$ocr = [Collections.Generic.List[object]]::new()
try {
    if ([long]$req.hwnd -ne 0) {
        Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase
        $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr][long]$req.hwnd)
        $walker = [Windows.Automation.TreeWalker]::ControlViewWalker
        $queue = [Collections.Generic.Queue[object]]::new()
        if ($null -ne $root) { $queue.Enqueue($root) }
        $seen = 0
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $controls = @('Button','MenuItem','Edit','ComboBox','CheckBox','RadioButton','Hyperlink','TabItem','TreeItem','ListItem','DataItem','Text','Document','SplitButton','Slider','Spinner','ToggleButton')
        while ($queue.Count -gt 0 -and $seen -lt 650 -and $uia.Count -lt 140 -and $timer.ElapsedMilliseconds -lt 1800) {
            $e = $queue.Dequeue(); $seen++
            try {
                $c = $e.Current
                $role = $c.ControlType.ProgrammaticName -replace '^ControlType.',''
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
                        } catch {}
                    }
                }
                $name = [string]$c.Name
                if ($controls -contains $role -and -not $c.IsOffscreen -and -not $c.IsPassword -and $c.IsEnabled) {
                    $b=$c.BoundingRectangle
                    if (-not $b.IsEmpty -and $b.Width -gt 2 -and $b.Height -gt 2 -and ($name.Length -gt 0 -or $role -in @('Edit','Document'))) {
                        $editable=$false
                        if ($role -in @('Edit','Document')) {
                            try {
                                $vp=$null
                                if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern,[ref]$vp)) { $editable=-not $vp.Current.IsReadOnly }
                                elseif ($role -eq 'Edit') { $editable=$true }
                            } catch {}
                        }
                        $uia.Add([ordered]@{source='uia';text=$name.Substring(0,[Math]::Min(100,$name.Length));role=$role;rect=@([int]$b.Left,[int]$b.Top,[int]$b.Right,[int]$b.Bottom);focused=[bool]$c.HasKeyboardFocus;editable=$editable})
                    }
                }
                $child=$walker.GetFirstChild($e)
                $siblings=0
                while ($null -ne $child -and $siblings -lt 120 -and $queue.Count -lt 500 -and $timer.ElapsedMilliseconds -lt 1800) {
                    $queue.Enqueue($child); $siblings++; $child=$walker.GetNextSibling($child)
                }
            } catch {}
        }
    }
} catch { $out.errors += ('UIA: '+$_.Exception.Message) }
try {
    if ($req.image) {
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
        $bytes=[Convert]::FromBase64String([string]$req.image)
        $ms=[IO.MemoryStream]::new($bytes)
        $ras=[System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($ms)
        try {
            $dec=Await-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bmp=Await-Result ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            try {
                $result=Await-Result ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
                foreach ($line in $result.Lines) {
                    $words=@($line.Words)
                    if ($words.Count -eq 0) { continue }
                    $left=[double]::MaxValue; $top=[double]::MaxValue; $right=0.0; $bottom=0.0
                    foreach ($word in $words) {
                        $b=$word.BoundingRect
                        $left=[Math]::Min($left,$b.X); $top=[Math]::Min($top,$b.Y)
                        $right=[Math]::Max($right,$b.X+$b.Width); $bottom=[Math]::Max($bottom,$b.Y+$b.Height)
                        if ($ocr.Count -lt 200 -and $word.Text.Length -gt 0) {
                            $ocr.Add([ordered]@{source='ocr';text=[string]$word.Text;role='word';rect=@([int]$b.X,[int]$b.Y,[int]($b.X+$b.Width),[int]($b.Y+$b.Height))})
                        }
                    }
                    if ($words.Count -gt 1 -and $ocr.Count -lt 220 -and $line.Text.Length -le 80) {
                        $ocr.Add([ordered]@{source='ocr';text=[string]$line.Text;role='line';rect=@([int]$left,[int]$top,[int]$right,[int]$bottom)})
                    }
                    if ($ocr.Count -ge 220) { break }
                }
            } finally { $bmp.Dispose() }
        } finally { $ras.Dispose(); $ms.Dispose() }
    }
} catch { $out.errors += ('OCR: '+$_.Exception.Message) }
$out.uia=@($uia.ToArray())
$out.ocr=@($ocr.ToArray())
$out | ConvertTo-Json -Depth 6 -Compress
