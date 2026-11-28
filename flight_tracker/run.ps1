# Starts the JARVIS Flight Tracker.
# Reads OpenSky OAuth2 credentials from credentials.json (git-ignored) and puts
# them in this process's environment, then boots the Flask app.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$credFile = Join-Path $PSScriptRoot "credentials.json"
if (-not (Test-Path $credFile)) {
    Write-Error "credentials.json not found next to run.ps1. Copy credentials.sample.json and fill it in."
}
$cred = Get-Content $credFile -Raw | ConvertFrom-Json
$env:OPENSKY_CLIENT_ID = $cred.clientId
$env:OPENSKY_CLIENT_SECRET = $cred.clientSecret

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Error "No .venv found. Run: python -m venv .venv ; .\.venv\Scripts\python.exe -m pip install -r requirements.txt"
}

Write-Host "Starting JARVIS Flight Command on http://127.0.0.1:5000"
& $python app.py
