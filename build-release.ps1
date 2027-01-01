param(
    [ValidatePattern('^v[0-9]+\.[0-9]+\.[0-9]+$')][string]$Version="v0.3.0",
    [string]$Python="python"
)
$ErrorActionPreference="Stop"
$root=(Resolve-Path -LiteralPath $PSScriptRoot).Path
& powershell.exe -NoProfile -NonInteractive -File (Join-Path $root 'runtime-path-guard.ps1')
if($LASTEXITCODE -ne 0){throw 'Install root refused'}
Set-Location -LiteralPath $root
$commit=(& git -c "safe.directory=$($root.Replace('\','/'))" rev-parse HEAD).Trim()
if($LASTEXITCODE -ne 0 -or $commit -notmatch '^[0-9a-f]{40}$'){throw 'No valid commit'}
$build=Join-Path $root ".zdesk-state\releases\$Version-$($commit.Substring(0,8))"
if(Test-Path -LiteralPath $build){throw "Build already exists: $build"}
foreach($d in @($build,(Join-Path $build 'tmp'),(Join-Path $build 'src'),(Join-Path $build 'package'),(Join-Path $build 'spec'),(Join-Path $build 'work'))) {
  New-Item -ItemType Directory -Path $d -Force | Out-Null
}
$env:TEMP=Join-Path $build 'tmp'; $env:TMP=$env:TEMP; $env:TMPDIR=$env:TEMP
$env:PYINSTALLER_CONFIG_DIR=Join-Path $build 'pyinstaller-cache'
$env:PYTHONDONTWRITEBYTECODE='1';$env:PYTHONIOENCODING='utf-8'
$src=Join-Path $build 'src';$pkg=Join-Path $build 'package';$snapshot=Join-Path $build 'source.zip'
& git -c "safe.directory=$($root.Replace('\','/'))" archive --format=zip -o $snapshot $commit
if($LASTEXITCODE -ne 0){throw 'Git source export failed'}
Expand-Archive -LiteralPath $snapshot -DestinationPath $src
Set-Location -LiteralPath $src
$common=@('-B','-m','PyInstaller','--noconfirm','--onefile','--specpath',(Join-Path $build 'spec'),'--workpath',(Join-Path $build 'work'),'--distpath',$pkg,'--paths',$src)
$data=@()
foreach($f in @('screen_probe.ps1','voice_probe.ps1','voice_neural_worker.py','media_session_local.ps1','video_links_local.ps1')){
    $data+=@('--add-data',"$((Join-Path $src $f));.")
}
& $Python @common '--windowed' '--name' 'ZDesk' @data (Join-Path $src 'agent.py')
if($LASTEXITCODE -ne 0){throw 'ZDesk build failed'}
& $Python @common '--console' '--name' 'ZDeskVoiceVolume' (Join-Path $src 'voice_volume_guard.py')
if($LASTEXITCODE -ne 0){throw 'Volume helper build failed'}
foreach($name in @('README.md','CHANGELOG.md','start-agent.cmd','start-ollama.cmd','setup-local.cmd','runtime-owner.ps1','runtime-path-guard.ps1',
  'setup-voice.cmd','setup_voice.py','voice_local.py','voice_neural_worker.py','ptt_local.py','file_permissions.py','voice_volume_guard.py','player_volume_local.py','voice_probe.ps1')){
    Copy-Item -LiteralPath (Join-Path $src $name) -Destination (Join-Path $pkg $name)
}
Set-Content -LiteralPath (Join-Path $pkg 'VERSION.txt') -Value "$Version`nSource commit: $commit" -Encoding ascii
$agent=Start-Process -FilePath (Join-Path $pkg 'ZDesk.exe') -ArgumentList '--release-self-test' -WorkingDirectory $pkg -WindowStyle Hidden -PassThru -Wait
if($agent.ExitCode -ne 0){throw "Frozen agent self-test failed: $($agent.ExitCode)"}
$probe=& (Join-Path $pkg 'ZDeskVoiceVolume.exe') --probe
if($LASTEXITCODE -ne 0 -or ($probe | ConvertFrom-Json).ok -ne $true){throw 'Frozen volume helper read-only probe failed'}
$zip=Join-Path $build "ZDesk-$Version-Windows-x64.zip"
Compress-Archive -Path (Join-Path $pkg '*') -DestinationPath $zip -CompressionLevel Optimal
$checksum=(Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath (Join-Path $build 'SHA256SUMS.txt') -Value "$checksum  $([IO.Path]::GetFileName($zip))" -Encoding ascii
Write-Output "Package: $zip"
Write-Output "SHA256: $checksum"
