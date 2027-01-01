param(
    [ValidateSet("Listener","Ready")][string]$Mode="Listener",
    [string]$Root=$PSScriptRoot
)
$ErrorActionPreference="Stop"
try {
    $rootFull=[IO.Path]::GetFullPath($Root)
    $expected=[IO.Path]::GetFullPath((Join-Path $rootFull 'ollama\ollama.exe'))
    if (-not (Test-Path -LiteralPath $expected -PathType Leaf)) { throw "This folder's Ollama executable is missing." }
    $rows=@(netstat.exe -ano -p tcp | ForEach-Object {
        if ($_ -match '^\s*TCP\s+(\S+):11435\s+(\S+)\s+(\S+)\s+(\d+)\s*$' -and
            ($Matches[2] -eq '0.0.0.0:0' -or $Matches[2] -eq '[::]:0')) {
            [ordered]@{ address=$Matches[1]; processId=[int]$Matches[4] }
        }
    })
    if ($rows.Count -eq 0) { throw "No verified listener on port 11435." }
    foreach ($row in $rows) {
        if ($row.address -ne '127.0.0.1' -and $row.address -ne '[::1]') { throw "Port 11435 is not restricted to loopback." }
        $actual=$null
        try { $actual=(Get-Process -Id $row.processId -ErrorAction Stop).Path } catch {}
        if (-not $actual) {
            try { $actual=(Get-CimInstance Win32_Process -Filter "ProcessId=$($row.processId)" -ErrorAction Stop).ExecutablePath } catch {}
        }
        if (-not $actual -or [IO.Path]::GetFullPath($actual) -ine $expected) {
            throw "Port 11435 belongs to a different installation. ZDesk will not borrow or stop it."
        }
    }
    if ($Mode -eq 'Ready') {
        $manifest=Join-Path $rootFull 'models\manifests\registry.ollama.ai\library\qwen3.5\4b-q4_K_M'
        if(-not (Test-Path -LiteralPath $manifest -PathType Leaf)){throw "This installation's local baseline model manifest is missing."}
        $data=Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json
        $items=@($data.config)+@($data.layers)
        if($items.Count -lt 2){throw "Invalid local model manifest."}
        foreach($item in $items){
            if([string]$item.digest -notmatch '^sha256:([a-fA-F0-9]{64})$'){throw "Invalid local model digest."}
            $blob=Join-Path $rootFull ('models\blobs\sha256-'+$Matches[1])
            if(-not (Test-Path -LiteralPath $blob -PathType Leaf)){throw "A model blob is missing from this installation."}
            if((Get-Item -LiteralPath $blob).Length -ne [long]$item.size){throw "A local model blob has incorrect length."}
        }
        $tags=& curl.exe --noproxy '*' -fsS --max-time 3 http://127.0.0.1:11435/api/tags
        if($LASTEXITCODE -ne 0 -or -not $tags){throw "Owned model service not responding."}
        $modelList=($tags | ConvertFrom-Json).models
        if(-not (@($modelList | Where-Object {$_.name -eq 'qwen3.5:4b-q4_K_M'}).Count)){throw "Owned service has no baseline model."}
    }
    Write-Output "Verified local runtime ($Mode)."
    exit 0
} catch {
    Write-Host $_.Exception.Message
    exit 1
}
