param(
    [string]$CodexV1Dir = $env:CODEX_LOCAL_V1_DIR
)
$ErrorActionPreference = 'Stop'
if (-not $CodexV1Dir) {
    throw 'Please pass -CodexV1Dir <path-to-codex-v1> or set $env:CODEX_LOCAL_V1_DIR before running.'
}
$rel = Join-Path $PSScriptRoot 'release\codex-v1'
$py = Join-Path $env:LOCALAPPDATA 'Strata\terminal\current\python\python.exe'
Copy-Item -LiteralPath (Join-Path $rel 'glimmer.json') -Destination (Join-Path $CodexV1Dir 'glimmer.json') -Force
Copy-Item -LiteralPath (Join-Path $rel 'menu.py') -Destination (Join-Path $CodexV1Dir 'menu.py') -Force
Write-Host "[OK] Reapplied Glimmer 1.5 30B golden launcher (256K + q8_0 + DFlash-2 k=7 + CPU Vision + high) into $CodexV1Dir."
& $py -I -B -X utf8 (Join-Path $CodexV1Dir 'menu.py') --check
exit $LASTEXITCODE
