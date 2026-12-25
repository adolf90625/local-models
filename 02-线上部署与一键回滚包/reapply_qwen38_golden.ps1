param(
    [string]$CodexV1Dir = $env:CODEX_LOCAL_V1_DIR
)
$ErrorActionPreference = 'Stop'
if (-not $CodexV1Dir) {
    throw 'Please pass -CodexV1Dir <path-to-codex-v1> or set $env:CODEX_LOCAL_V1_DIR before running.'
}
$rel = Join-Path $PSScriptRoot 'release\codex-v1'
$py = Join-Path $env:LOCALAPPDATA 'Strata\terminal\current\python\python.exe'
Copy-Item -LiteralPath (Join-Path $rel 'qwen38.json') -Destination (Join-Path $CodexV1Dir 'qwen38.json') -Force
Copy-Item -LiteralPath (Join-Path $rel 'menu.py') -Destination (Join-Path $CodexV1Dir 'menu.py') -Force
Write-Host "[OK] Reapplied Qwen3.8 golden launcher (256K + int8 + DFlash2 selq4 + conv-cache 0) into $CodexV1Dir."
& $py -I -B -X utf8 (Join-Path $CodexV1Dir 'menu.py') --check
exit $LASTEXITCODE
