param(
    [string]$CodexV1Dir = $env:CODEX_LOCAL_V1_DIR
)
$ErrorActionPreference = 'Stop'
if (-not $CodexV1Dir) {
    throw 'Please pass -CodexV1Dir <path-to-codex-v1> or set $env:CODEX_LOCAL_V1_DIR before running.'
}
$bak = Join-Path $PSScriptRoot 'backups\codex-v1'
$py = Join-Path $env:LOCALAPPDATA 'Strata\terminal\current\python\python.exe'
$proc = Get-Process -Name 'strata-glimmer' -ErrorAction SilentlyContinue
if ($proc) { throw "strata-glimmer.exe is still running (PID $($proc.Id -join ',')). Stop it first." }
Copy-Item -LiteralPath (Join-Path $bak 'menu.py.pre_glimmer') -Destination (Join-Path $CodexV1Dir 'menu.py') -Force
$glJson = Join-Path $CodexV1Dir 'glimmer.json'
if (Test-Path -LiteralPath $glJson) { Remove-Item -LiteralPath $glJson -Force }
Write-Host "[OK] Restored menu.py to pre-Glimmer backup and removed glimmer.json in $CodexV1Dir."
& $py -I -B -X utf8 (Join-Path $CodexV1Dir 'menu.py') --check
exit $LASTEXITCODE
