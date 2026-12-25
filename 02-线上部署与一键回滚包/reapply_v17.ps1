# Re-apply verified G1 V1.7 frontend.py to Strata 0.1.93 (control + terminal)
$ErrorActionPreference = 'Stop'
$deployDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$v17Src = Join-Path $deployDir 'release\frontend.py'
$dstCtrl = Join-Path $env:LOCALAPPDATA 'Strata\components\control\0.1.93\serve\frontend.py'
$dstTerm = Join-Path $env:LOCALAPPDATA 'Strata\terminal\0.1.93\serve\frontend.py'
$v17Sha = '5DE9307CDCAEA90C507254F84A24DBF4360CA1B5314C210A3ECC401873D8E682'

if (Get-Process -Name 'strata*','Strata*' -ErrorAction SilentlyContinue) {
    throw 'Strata is currently running. Stop Strata before applying V1.7.'
}
if ((Get-FileHash $v17Src -Algorithm SHA256).Hash -ne $v17Sha) {
    throw "Release V1.7 SHA mismatch: $v17Src"
}
foreach ($dst in @($dstCtrl, $dstTerm)) {
    Copy-Item -LiteralPath $v17Src -Destination $dst -Force
    $pycache = Join-Path (Split-Path $dst -Parent) '__pycache__'
    Get-ChildItem $pycache -Filter 'frontend*.pyc' -ErrorAction SilentlyContinue | Remove-Item -Force
    $after = (Get-FileHash $dst -Algorithm SHA256).Hash
    if ($after -ne $v17Sha) { throw "Verify failed on ${dst}: $after" }
    Write-Host "[OK] Deployed G1 V1.7 -> $dst ($after)"
}
Write-Host 'G1 V1.7 deployment complete.'
