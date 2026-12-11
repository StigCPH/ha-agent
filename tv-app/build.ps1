<#
Builds the Jarvis TV app (Tizen .wgt), signs it with your Samsung certificate and installs it
on a Samsung TV in developer mode. Uses Tizen's "tz" tool (tools\tizen-core\tz.exe).

  .\build.ps1 -Canvas "https://example.duckdns.org/api/ha_agent/tv?key=..." -Tv 192.168.1.135

Canvas = Home Assistant's address + the "path" attribute of sensor.ha_tv_link.
Tv     = the TV's IP address (developer mode must point at this PC).
Profile = the Samsung certificate profile from Certificate Manager (default Jarvis).
The key only lives in build\, which git ignores.
#>
param(
    [Parameter(Mandatory)] [string] $Canvas,
    [string] $Tv,
    [string] $Profile = "Jarvis",
    [string] $TizenStudio = "C:\tizen-studio"
)
$ErrorActionPreference = "Stop"
$tz = Join-Path $TizenStudio "tools\tizen-core\tz.exe"
$sdb = Join-Path $TizenStudio "tools\sdb.exe"
foreach ($tool in $tz, $sdb) { if (-not (Test-Path $tool)) { throw "Missing $tool - install Tizen Studio first" } }
if ($Canvas -notmatch '^https?://.+/api/ha_agent/tv\?key=.+') { throw "Canvas must be the full TV link, ending in ?key=..." }

$build = Join-Path $PSScriptRoot "build"
Remove-Item $build -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $build | Out-Null
$staging = Join-Path $build "app"
Copy-Item (Join-Path $PSScriptRoot "src") $staging -Recurse
$index = Join-Path $staging "index.html"
(Get-Content $index -Raw).Replace("__CANVAS_URL__", $Canvas) | Set-Content $index -Encoding utf8 -NoNewline
$unsigned = Join-Path $build "unsigned.wgt"
Compress-Archive -Path (Join-Path $staging "*") -DestinationPath ($unsigned -replace '\.wgt$', '.zip')
Move-Item ($unsigned -replace '\.wgt$', '.zip') $unsigned
$signed = Join-Path $build "Jarvis.wgt"

# Signs with the certificate profile made in Certificate Manager; its passwords are stored
# encrypted for this Windows user and read by tools\certificate-encryptor\wincrypt.exe.
& $tz pack -t wgt -s $Profile -b $unsigned -o $signed
if ($LASTEXITCODE -or -not (Test-Path $signed)) { throw "Signing failed - is tools\certificate-encryptor\wincrypt.exe there?" }
Write-Host "Built and signed $signed"

if ($Tv) {
    & $sdb connect $Tv | Out-Host
    $serial = "${Tv}:26101"
    if (-not (& $sdb devices | Select-String ([regex]::Escape($serial)))) { throw "The TV did not connect. Is developer mode on, with this PC's IP?" }
    # tz install first uninstalls the old app, which this TV refuses; installing over it works.
    $remote = "/home/owner/share/tmp/sdk_tools/tmp/Jarvis.wgt"
    & $sdb -s $serial push $signed $remote | Out-Host
    $result = & $sdb -s $serial shell 0 vd_appinstall JarvisTV01 $remote 2>&1
    $result | Select-Object -Last 2 | Out-Host
    if (-not ($result -match "cmd_ret:0")) { throw "Install failed" }
    Write-Host "Installed. Start it from Apps on the TV, or from Home Assistant (app id JarvisTV01.Jarvis)."
}
