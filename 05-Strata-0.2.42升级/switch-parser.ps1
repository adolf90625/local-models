[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('Official','V17')][string]$Mode)
$ErrorActionPreference='Stop'
$root=Join-Path $env:LOCALAPPDATA 'Strata'
$version='0.1.94'
$official='713F9946E3B11FE524C1D3B1F797C34CD851A75C3F1DA5250BA59A2D4C83E375'
$patched='E86F85FC76F60E773C19FA705953636DEE0CAAFBB2BC8A7D01D6AEB7125E36DC'
$desired=if($Mode -eq 'V17'){$patched}else{$official}
$src=Join-Path $PSScriptRoot "release\frontend.$Mode.py"
$locations=@("$root\components\control\$version","$root\terminal\$version")
if((Get-Content "$root\components\control\active.json" -Raw | ConvertFrom-Json).version -ne $version){throw 'Control has changed'}
if((Get-Item "$root\terminal\current").Target -ne $locations[1]){throw 'Terminal has changed'}
if((Get-Process -Name 'strata*' -ErrorAction SilentlyContinue) -or (Get-NetTCPConnection -LocalPort 8095,8096 -State Listen -ErrorAction SilentlyContinue)){throw 'Stop Strata before switching the parser'}
if((Get-FileHash -LiteralPath $src).Hash -ne $desired){throw 'Invalid source hash'}
$changes=@()
foreach($dir in $locations) {
  $path="$dir\serve\frontend.py"
  if((Get-Content "$dir\VERSION" -Raw).Trim() -ne $version){throw "Unknown version at $dir"}
  if((Get-FileHash -LiteralPath "$dir\serve\server.py").Hash -ne '00447750AE75AFB6E244D8D214D37F5184750591FED9B78C0B645B3C57F74342'){throw 'Server has been modified'}
  $before=(Get-FileHash -LiteralPath $path).Hash
  if($before -notin @($official,$patched)){throw "Unrecognized local change at $path"}
  if($before -ne $desired){$changes+=$dir}
}
$done=@()
try {
  foreach($dir in $changes){
    $p="$dir\serve\frontend.py"
    $tmp="$p.$([guid]::NewGuid()).tmp"
    Copy-Item -LiteralPath $src -Destination $tmp
    [IO.File]::Replace($tmp,$p,"$tmp.bak")
    $done+=@{path=$p;bak="$tmp.bak";dir=$dir}
    if((Get-FileHash -LiteralPath $p).Hash -ne $desired){throw 'Install hash mismatch'}
    Get-ChildItem -LiteralPath "$dir\serve\__pycache__" -Filter 'frontend.*.pyc' -File -ErrorAction SilentlyContinue | ForEach-Object {Remove-Item -LiteralPath $_.FullName}
    & "$dir\python\python.exe" -I -m py_compile $p
    if($LASTEXITCODE -ne 0){throw 'Parser did not compile'}
  }
  foreach($dir in $locations){
    if($Mode -eq 'V17'){
      & "$dir\python\python.exe" -I -B -X utf8 "$PSScriptRoot\smoke.py" $dir $dir
      if($LASTEXITCODE -ne 0){throw 'Parser validation failed'}
    }else{
      & "$dir\python\python.exe" -I -B -X utf8 -c "import sys;sys.modules['_wmi']=None;sys.path.insert(0,sys.argv[1]);from serve import frontend;print('Official',frontend.__file__)" $dir
      if($LASTEXITCODE -ne 0){throw 'Official parser failed to import'}
    }
  }
} catch {
  foreach($x in $done){
    [IO.File]::Copy($x.bak,$x.path,$true)
    & "$($x.dir)\python\python.exe" -I -m py_compile $x.path
  }
  throw
}
foreach($x in $done){Remove-Item -LiteralPath $x.bak}
Write-Output "Verified $Mode on both 0.1.94 paths."
