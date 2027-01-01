$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$manager=[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$props=[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties,Windows.Media.Control,ContentType=WindowsRuntime]
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1 } | Select-Object -First 1
function Read-Result($op,[Type]$resultType) {
    $asTask.MakeGenericMethod($resultType).Invoke($null,@($op)).GetAwaiter().GetResult()
}
$ids=@(ConvertFrom-Json $env:ZDESK_MEDIA_IDS)
$sessions=Read-Result ($manager::RequestAsync()) $manager
if ($env:ZDESK_MEDIA_COMMAND -eq 'pause') {
    $matched=@($sessions.GetSessions() | Where-Object {$ids -contains $_.SourceAppUserModelId})
    if ($matched.Count -ne 1){throw 'No unique media session'}
    $session=$matched[0]
    if ($session.GetPlaybackInfo().PlaybackStatus.ToString() -ne 'Paused'){
        if (!(Read-Result ($session.TryPauseAsync()) ([bool]))){throw 'Pause was declined'}
    }
    for($i=0;$i -lt 8;$i++){
        if($session.GetPlaybackInfo().PlaybackStatus.ToString() -eq 'Paused'){'paused';exit 0}
        Start-Sleep -Milliseconds 150
    }
    throw 'Pause not verified'
}
$rows=@(foreach ($s in $sessions.GetSessions()) {
    if ($ids -notcontains $s.SourceAppUserModelId) {continue}
    try {
        $meta=Read-Result ($s.TryGetMediaPropertiesAsync()) $props
        @{title=$meta.Title;playing=($s.GetPlaybackInfo().PlaybackStatus.ToString() -eq 'Playing')}
    } catch { continue }
})
ConvertTo-Json -InputObject $rows -Compress
