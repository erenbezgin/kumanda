# Build ONE per-user Windows installer exe (kumanda-setup.exe) using only
# PyInstaller and the Python standard library (no Inno Setup, no downloads).
#
# Output: bridge\packaging\build\dist\kumanda-setup.exe

[CmdletBinding()]
param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"

$PackagingDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BridgeDir = Split-Path -Parent $PackagingDir
$BuildDir = Join-Path $PackagingDir "build"
$DistDir = Join-Path $BuildDir "dist"
$AppWorkDir = Join-Path $BuildDir "app"
$InstallerWorkDir = Join-Path $BuildDir "installer"
$IconPath = Join-Path $BuildDir "kumanda.ico"
$PayloadZip = Join-Path $BuildDir "payload.zip"

if (-not $Python) {
    $VenvPython = Join-Path $BridgeDir ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $VenvPython) {
        $Python = $VenvPython
    } else {
        $Python = "python"
    }
}

Write-Host "Python: $Python"

& $Python -c "import PyInstaller, pystray, PIL, qrcode"
if ($LASTEXITCODE -ne 0) {
    throw "Eksik paket var. Kurmak icin: $Python -m pip install -r bridge\requirements-desktop.txt pyinstaller==6.22.3"
}

New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null
New-Item -ItemType Directory -Force -Path $DistDir | Out-Null

# Generate kumanda.ico from the tray icon renderer (no binary checked into git).
$env:PYTHONPATH = $BridgeDir
$env:KUMANDA_ICON_PATH = $IconPath
& $Python -c "import os; from kumanda_desktop.tray import create_icon_image; from kumanda_desktop.state import BridgeState; create_icon_image(BridgeState.RUNNING, 256).save(os.environ['KUMANDA_ICON_PATH'], format='ICO', sizes=[(16,16),(32,32),(48,48),(64,64),(256,256)])"
if ($LASTEXITCODE -ne 0) {
    throw "kumanda.ico olusturulamadi."
}

# Stage 1: build the onedir app bundle containing kumanda.exe (tray + --bridge + --uninstall).
Write-Host "Stage 1: kumanda.exe derleniyor..."
& $Python -m PyInstaller --noconfirm --clean --distpath $DistDir --workpath $AppWorkDir (Join-Path $PackagingDir "kumanda.spec")
if ($LASTEXITCODE -ne 0) {
    throw "Stage 1 (kumanda.spec) basarisiz oldu."
}

$AppDistDir = Join-Path $DistDir "kumanda"
$AppExe = Join-Path $AppDistDir "kumanda.exe"
if (-not (Test-Path -LiteralPath $AppExe)) {
    throw "Beklenen dosya bulunamadi: $AppExe"
}

# Stage 2: pack dist\kumanda into payload.zip and embed it into one kumanda-setup.exe.
Write-Host "Stage 2: payload.zip olusturuluyor..."
if (Test-Path -LiteralPath $PayloadZip) {
    Remove-Item -LiteralPath $PayloadZip -Force
}
& $Python -m kumanda_desktop.installer --pack $AppDistDir $PayloadZip
if ($LASTEXITCODE -ne 0) {
    throw "payload.zip olusturulamadi."
}

Write-Host "Stage 3: kumanda-setup.exe derleniyor..."
& $Python -m PyInstaller --noconfirm --clean --distpath $DistDir --workpath $InstallerWorkDir (Join-Path $PackagingDir "installer.spec")
if ($LASTEXITCODE -ne 0) {
    throw "Stage 3 (installer.spec) basarisiz oldu."
}

$SetupExe = Join-Path $DistDir "kumanda-setup.exe"
if (-not (Test-Path -LiteralPath $SetupExe)) {
    throw "Beklenen kurulum dosyasi bulunamadi: $SetupExe"
}

$SizeMB = [Math]::Round((Get-Item -LiteralPath $SetupExe).Length / 1MB, 1)
Write-Host "Hazir: $SetupExe ($SizeMB MB)"
