$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$req=[Console]::In.ReadToEnd() | ConvertFrom-Json
function New-Recognizer {
    $culture=[Globalization.CultureInfo]::GetCultureInfo('zh-CN')
    $info=[System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | Where-Object {$_.Culture.Name -eq 'zh-CN'} | Select-Object -First 1
    if ($null -eq $info) {throw '未安装中文离线语音识别。请先安装 Windows 中文语音语言包。'}
    $r=New-Object System.Speech.Recognition.SpeechRecognitionEngine $info
    $dict=New-Object System.Speech.Recognition.DictationGrammar
    $dict.Name='dictation';$r.LoadGrammar($dict)
    $choices=New-Object System.Speech.Recognition.Choices
    $choices.Add([string[]]@('打开记事本','打开计算器','打开浏览器','打开微信','打开深度求索','打开百度','打开文件资源管理器','看看当前屏幕','看一下屏幕','停止任务','停止语音','关闭语音模式'))
    $builder=New-Object System.Speech.Recognition.GrammarBuilder
    $builder.Culture=$culture
    $builder.Append($choices)
    $commands=New-Object System.Speech.Recognition.Grammar $builder
    $commands.Name='command';$r.LoadGrammar($commands)
    if ($req.kind -in @('wake','transcribe_wake_pcm')) {
        $prefix=[System.Speech.Recognition.Choices]::new([string[]]@('嗨高高','嘿高高','Hi 高高'))
        foreach($withTail in @($false,$true)){
            $g=[System.Speech.Recognition.GrammarBuilder]::new()
            $g.Culture=$culture;$g.Append($prefix)
            if($withTail){$g.AppendDictation()}
            $wake=[System.Speech.Recognition.Grammar]::new($g)
            $wake.Name=if($withTail){'wake_command'}else{'wake'}
            $r.LoadGrammar($wake)
        }
    }
    $r.InitialSilenceTimeout=[TimeSpan]::FromSeconds(5)
    $r.BabbleTimeout=[TimeSpan]::FromSeconds(8)
    $r.EndSilenceTimeout=[TimeSpan]::FromMilliseconds(700)
    $r.EndSilenceTimeoutAmbiguous=[TimeSpan]::FromMilliseconds(1300)
    return $r
}
function New-Voice {
    $s=New-Object System.Speech.Synthesis.SpeechSynthesizer
    $v=$s.GetInstalledVoices() | Where-Object {$_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'zh-CN' -and $_.VoiceInfo.Gender.ToString() -eq 'Female'} | Select-Object -First 1
    if ($null -eq $v) {$v=$s.GetInstalledVoices() | Where-Object {$_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'zh-CN'} | Select-Object -First 1}
    if ($null -eq $v) {$s.Dispose();throw '未安装中文离线播报语音。请先安装 Windows 中文语音语言包。'}
    $s.SelectVoice($v.VoiceInfo.Name);$s.Rate=0;$s.Volume=86
    return $s
}
function Convert-Result($a) {
    if($null -eq $a){return @{ok=$true;text='';confidence=0;grammar=''}}
    return @{ok=$true;text=$a.Text;confidence=[double]$a.Confidence;grammar=$a.Grammar.Name}
}
try {
    if ($req.kind -eq 'probe') {
        $recognizers=@([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | ForEach-Object {@{name=$_.Name;culture=$_.Culture.Name}})
        $s=New-Object System.Speech.Synthesis.SpeechSynthesizer
        try {$voices=@($s.GetInstalledVoices() | ForEach-Object {@{name=$_.VoiceInfo.Name;culture=$_.VoiceInfo.Culture.Name;gender=$_.VoiceInfo.Gender.ToString();available=$_.Enabled}})} finally {$s.Dispose()}
        $out=@{ok=$true;recognizers=$recognizers;voices=$voices}
    } elseif($req.kind -in @('recognize','wake')) {
        $r=New-Recognizer
        try {
            $r.SetInputToDefaultAudioDevice()
            $a=$r.Recognize([TimeSpan]::FromSeconds(5))
            $out=Convert-Result $a
        } finally {$r.Dispose()}
    } elseif($req.kind -in @('transcribe_pcm','transcribe_wake_pcm')) {
        if ([string]$req.text -and ([string]$req.text).Length -gt 690000) {throw 'Invalid PCM length'}
        $raw=[Convert]::FromBase64String([string]$req.text)
        if ($raw.Length -gt 512000 -or ($raw.Length % 2) -ne 0) {throw 'Invalid PCM length'}
        $r=New-Recognizer
        $m=[IO.MemoryStream]::new([byte[]]$raw,$false)
        try {
            $format=[System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)
            $r.SetInputToAudioStream($m,$format)
            $a=$r.Recognize([TimeSpan]::FromSeconds(16))
            $out=Convert-Result $a
        } finally {$r.Dispose();$m.Dispose()}
    } elseif($req.kind -eq 'speak') {
        $s=New-Voice
        try {
            $s.SetOutputToDefaultAudioDevice()
            $s.Speak([string]$req.text)
            $out=@{ok=$true;voice=$s.Voice.Name}
        } finally {$s.Dispose()}
    } elseif($req.kind -eq 'selftest') {
        $s=New-Voice;$r=New-Recognizer;$m=New-Object IO.MemoryStream
        try {
            $s.SetOutputToWaveStream($m)
            $s.Speak([string]$req.text)
            $s.SetOutputToNull()
            $m.Position=0;$r.SetInputToWaveStream($m)
            $a=$r.Recognize([TimeSpan]::FromSeconds(5))
            $out=Convert-Result $a
            $out.voice=$s.Voice.Name
        } finally {$r.Dispose();$s.Dispose();$m.Dispose()}
    } else {throw '不支持的语音请求'}
} catch {$out=@{ok=$false;error=$_.Exception.Message}}
[Console]::Out.WriteLine(($out | ConvertTo-Json -Depth 6 -Compress))