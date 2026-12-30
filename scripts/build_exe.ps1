param(
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"

$BridgeDir = Split-Path -Parent $PSScriptRoot
$ParentRoot = Split-Path -Parent $BridgeDir
$VenvDir = Join-Path $BridgeDir "build\venv_pyinstaller"
if (-not (Test-Path $VenvDir) -and (Test-Path (Join-Path $ParentRoot "build\venv_pyinstaller"))) {
    $VenvDir = Join-Path $ParentRoot "build\venv_pyinstaller"
}
if (-not $OutDir) {
    $OutDir = $BridgeDir
}

if (-not (Test-Path $VenvDir)) {
    Write-Host "Creating isolated build venv for PyInstaller..."
    & python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$VenvPyInst = Join-Path $VenvDir "Scripts\pyinstaller.exe"

if (-not (Test-Path $VenvPyInst)) {
    Write-Host "Installing PyInstaller in isolated build venv..."
    & $VenvPy -m pip install --upgrade pip pyinstaller
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
$WorkDir = Join-Path $BridgeDir "build\pyinstaller_work"
$EntryScript = Join-Path $BridgeDir "ChaoBridge.pyw"
$AssetsDir = Join-Path $BridgeDir "chao_bridge\assets"
$IconPath = Join-Path $AssetsDir "chao_bridge.ico"

Write-Host "Building standalone windowed ChaoBridge.exe..."
& $VenvPyInst `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name ChaoBridge `
    --icon $IconPath `
    --add-data "$AssetsDir;chao_bridge\assets" `
    --paths $BridgeDir `
    --distpath $OutDir `
    --workpath $WorkDir `
    --specpath $WorkDir `
    $EntryScript
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (Test-Path $WorkDir) {
    Remove-Item -Recurse -Force $WorkDir -ErrorAction SilentlyContinue
}

$ExePath = Join-Path $OutDir "ChaoBridge.exe"
if (-not (Test-Path $ExePath)) {
    Write-Error "Expected $ExePath was not created!"
    exit 1
}

$SizeMB = [math]::Round((Get-Item $ExePath).Length / 1MB, 2)
Write-Host "Built $ExePath ($SizeMB MB) cleanly."
