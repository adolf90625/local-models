$ErrorActionPreference = 'Stop'
$python = Join-Path $env:LOCALAPPDATA 'Strata\terminal\current\python\python.exe'
$raw = & $python -I -B -X utf8 "$PSScriptRoot\check-stable.py"
$rc=$LASTEXITCODE
$info = $raw | ConvertFrom-Json
if ($rc -ne 0 -or !$info.ok) {throw "Strata 检查失败。$($info.error.message)"}
Write-Host "官方 $($info.feed.channel) 清单 #$($info.feed.sequence)     $($info.feed.trusted_by)"
@(
[pscustomobject]@{Component='Desktop';Local=$info.app.installed;Offered=$info.app.offered;Status=$info.app.status}
[pscustomobject]@{Component='Control';Local=$info.control.installed;Offered=$info.control.offered;Status=$info.control.status}
[pscustomobject]@{Component='Qwen3.8';Local=$info.engine.installed.version;Offered=$info.engine.offered.version;Status=$info.engine.status}
foreach($row in $info.shape_engines){[pscustomobject]@{Component=$row.shape;Local=$row.installed;Offered=$row.offered;Status=$row.status}}
) | Format-Table -AutoSize
