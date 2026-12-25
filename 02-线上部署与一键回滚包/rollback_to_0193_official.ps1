# One-click rollback from G1 V1.7 back to official Strata 0.1.93 frontend.py
$ErrorActionPreference = 'Stop'
$deployDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$bakCtrl = Join-Path $deployDir 'backups\control_0.1.93_frontend.py.orig'
$bakTerm = Join-Path $deployDir 'backups\terminal_0.1.93_frontend.py.orig'
$dstCtrl = Join-Path $env:LOCALAPPDATA 'Strata\components\control\0.1.93\serve\frontend.py'
$dstTerm = Join-Path $env:LOCALAPPDATA 'Strata\terminal\0.1.93\serve\frontend.py'
$origSha = '0C0DAED7D259027F43928F217EBBA377E32474CCEAE306D569ACE1DD982DA496'

if (Get-Process -Name 'strata*','Strata*' -ErrorAction SilentlyContinue) {
    throw 'Strata is currently running. Stop Strata before rolling back.'
}
foreach ($pair in @(@($bakCtrl, $dstCtrl), @($bakTerm, $dstTerm))) {
    $src, $dst = $pair[0], $pair[1]
    if (-not (Test-Path $src)) { throw "Missing backup: $src" }
    $h = (Get-FileHash $src -Algorithm SHA256).Hash
    if ($h -ne $origSha) { throw "Backup SHA mismatch on ${src}: $h" }
    Copy-Item -LiteralPath $src -Destination $dst -Force
    $pycache = Join-Path (Split-Path $dst -Parent) '__pycache__'
    Get-ChildItem $pycache -Filter 'frontend*.pyc' -ErrorAction SilentlyContinue | Remove-Item -Force
    $after = (Get-FileHash $dst -Algorithm SHA256).Hash
    if ($after -ne $origSha) { throw "Rollback verify failed on ${dst}: $after" }
    Write-Host "[OK] Restored official 0.1.93 -> $dst ($after)"
}
Write-Host 'Rollback to official Strata 0.1.93 complete.'
