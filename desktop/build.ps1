# Builds dist\OdysseusDesktop.exe (one file). Run from this folder:
#   powershell -ExecutionPolicy Bypass -File .\build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name OdysseusDesktop `
  --icon odie_desktop\ui\icon.ico `
  --add-data "odie_desktop\ui;ui" --add-data "odie_desktop\studio\guest;studio\guest" `
  --hidden-import anyio._backends._asyncio --collect-submodules mcp.server --collect-submodules mcp.shared --collect-submodules mcp.types `
  --collect-submodules uvicorn --collect-data esptool `
  run_odysseus.py
Write-Host "Built dist\OdysseusDesktop.exe"
