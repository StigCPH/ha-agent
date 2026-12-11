<#
Builds the Jarvis TV app (Tizen .wgt) and installs it on a Samsung TV in developer mode.

  .\build.ps1 -Canvas "https://example.duckdns.org/api/ha_agent/tv?key=..." -Profile Jarvis -Tv 192.168.1.50

Canvas  = Home Assistant's address + the "path" attribute of sensor.ha_tv_link.
Profile = the Samsung certificate profile made in Tizen Studio's Certificate Manager.
Tv      = the TV's IP address (developer mode must point at this PC).
The key only ever lives in build\, which git ignores.
#>
param(
    [Parameter(Mandatory)] [string] $Canvas,
    [Parameter(Mandatory)] [string] $Profile,
    [string] $Tv,
    [string] $TizenStudio = "C:\tizen-studio"
)
$ErrorActionPreference = "Stop"
$tizen = Join-Path $TizenStudio "tools\ide\bin\tizen.bat"
$sdb = Join-Path $TizenStudio "tools\sdb.exe"
foreach ($tool in $tizen, $sdb) { if (-not (Test-Path $tool)) { throw "Missing $tool - install Tizen Studio first" } }
if ($Canvas -notmatch '^https?://.+/api/ha_agent/tv\?key=.+') { throw "Canvas must be the full TV link, ending in ?key=..." }

$build = Join-Path $PSScriptRoot "build"
Remove-Item $build -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $PSScriptRoot "src") $build -Recurse
$index = Join-Path $build "index.html"
(Get-Content $index -Raw).Replace("__CANVAS_URL__", $Canvas) | Set-Content $index -Encoding utf8 -NoNewline

& $tizen package -t wgt -s $Profile -- $build
if ($LASTEXITCODE) { throw "Packaging failed" }
$wgt = Get-ChildItem $build -Filter *.wgt | Select-Object -First 1
Write-Host "Built $($wgt.FullName)"

if ($Tv) {
    & $sdb connect $Tv
    # "sdb devices" lists: <ip:port>  device  <name>; tizen install wants the name.
    $line = & $sdb devices | Select-String "^$([regex]::Escape($Tv))" | Select-Object -First 1
    if (-not $line) { throw "The TV did not connect. Is developer mode on, with this PC's IP?" }
    $device = ($line.Line.Trim() -split '\s+')[-1]
    & $tizen install -n $wgt.Name -t $device -- $build
    if ($LASTEXITCODE) { throw "Install failed" }
    Write-Host "Installed. Start it from Apps on the TV, or from Home Assistant (app id JarvisTV01.Jarvis)."
}
