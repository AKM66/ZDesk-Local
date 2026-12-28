# Read-only launcher check. Do not resolve or traverse install-time reparse
# links into C:; require ordinary non-C local installation and temp paths.
$ErrorActionPreference = 'Stop'
try {
    $root = Get-Item -LiteralPath $PSScriptRoot -Force
    if ($root.PSDrive.Name -eq 'C' -or $root.FullName -notmatch '^[D-Z]:\\') { throw 'Install ZDesk on a non-C local drive; no automatic C: writes.' }
    $drive = $root.PSDrive.Name + ':'
    # A substituted drive may actually refer to C:; do not guess.
    $subst = & "$env:SystemRoot\System32\subst.exe"
    if ($LASTEXITCODE -ne 0 -or @($subst | Where-Object { $_ -match ('^'+[regex]::Escape($drive)) }).Count -gt 0) { throw 'Substituted drive is not supported.' }
    $node = $root
    while ($null -ne $node) {
        if (($node.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Installation path uses a reparse point.' }
        $node = $node.Parent
    }
    foreach ($relative in @('.zdesk-state','.zdesk-state\tmp','.zdesk-state\logs','.zdesk-state\ollama-home','.zdesk-state\pip-cache')) {
        $path=Join-Path $root.FullName $relative
        if (Test-Path -LiteralPath $path) {
            $item=Get-Item -Force -LiteralPath $path
            if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'App state or temp path is an unexpected file or reparse point.' }
        }
    }
    exit 0
} catch { Write-Error $_.Exception.Message; exit 1 }
