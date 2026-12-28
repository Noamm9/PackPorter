# Builds dist\PackPorter.exe
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { python -m venv .venv }
& .venv\Scripts\python -m pip install -q -r requirements.txt
& .venv\Scripts\pyinstaller --noconfirm --clean --onefile --windowed --name PackPorter --icon "$PSScriptRoot\data\icon.ico" `
    --add-data "$PSScriptRoot\data;data" --collect-data tkinterdnd2 --specpath build --distpath dist --workpath build PackPorter.py
