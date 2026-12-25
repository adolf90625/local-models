param(
    [string]$CodexV1Dir = $env:CODEX_LOCAL_V1_DIR
)
$ErrorActionPreference = 'Stop'
if (-not $CodexV1Dir) {
    throw 'Please pass -CodexV1Dir <path-to-codex-v1> or set $env:CODEX_LOCAL_V1_DIR before running.'
}
$bak = Join-Path $PSScriptRoot 'backups\codex-v1'
$py = Join-Path $env:LOCALAPPDATA 'Strata\terminal\current\python\python.exe'
Copy-Item -LiteralPath (Join-Path $bak 'qwen38.json.pre_q38_opt') -Destination (Join-Path $CodexV1Dir 'qwen38.json') -Force
Copy-Item -LiteralPath (Join-Path $bak 'menu.py.pre_q38_opt') -Destination (Join-Path $CodexV1Dir 'menu.py') -Force
Write-Host "[OK] Restored qwen38.json and menu.py to pre-2026-12-25 backup in $CodexV1Dir."
& $py -I -B -X utf8 (Join-Path $CodexV1Dir 'menu.py') --check
exit $LASTEXITCODE
