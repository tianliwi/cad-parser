$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
python -m uvicorn web_app:app --host 127.0.0.1 --port 8000
