# Builds the Windows app, virtual camera and installer into dist\.
# Needs Python 3.13, Visual Studio 2022 or newer with C++ and CMake, and Inno Setup 6.
#   powershell -ExecutionPolicy Bypass -File windows\build.ps1
param([switch]$SkipInstaller)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
function Run { param([string]$Exe, [string[]]$With) & $Exe @With; if ($LASTEXITCODE -ne 0) { throw "$Exe failed with $LASTEXITCODE" } }

$version = (Select-String -Path fokaldesk\__init__.py -Pattern '"(.+)"').Matches[0].Groups[1].Value
Write-Host "FokalDesk $version"
Remove-Item -Recurse -Force dist, build -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force dist\camera | Out-Null

foreach ($a in @(@("x64", "64"), @("Win32", "32"))) {
    $b = "build\camera$($a[1])"
    Run cmake @("-S", "windows\camera", "-B", $b, "-A", $a[0])
    Run cmake @("--build", $b, "--config", "Release")
    Copy-Item "$b\Release\*.dll" dist\camera
}
Run cmake @("-S", "windows\native", "-B", "build\native", "-A", "x64")
Run cmake @("--build", "build\native", "--config", "Release")
Copy-Item build\native\Release\fokal.dll fokaldesk\native\fokal.dll

Run python @("-m", "pip", "install", "-q", "-r", "requirements.txt", "pyinstaller>=6.10,<7")
Run python @("packaging\licences.py", "build\licences")
Run python @("-m", "PyInstaller", "--noconfirm", "--distpath", "dist", "--workpath", "build\app", "packaging\fokaldesk.spec")

if (-not $SkipInstaller) {
    $iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
    if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
    if (-not (Test-Path $iscc)) { throw "Inno Setup 6 was not found. Install it with: winget install JRSoftware.InnoSetup" }
    Run $iscc @("/Q", "/DVersion=$version", "windows\installer.iss")
}
Get-ChildItem dist | Format-Table Name, Length
