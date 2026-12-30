@echo off
cd /d "%~dp0"
if exist "ChaoBridge.exe" (
    start "" "ChaoBridge.exe"
) else (
    start "" pythonw "ChaoBridge.pyw"
)
