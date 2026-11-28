# Adds the per-user Python install to PATH so `python` and `py` work in any
# new terminal. Safe to run more than once: paths already on PATH are skipped.
#
#   powershell -ExecutionPolicy Bypass -File scripts\fix_path.ps1
#
# Writes to the USER PATH only. Nothing here needs administrator rights, and
# nothing here touches the machine-wide PATH that other software relies on.

$ErrorActionPreference = "Stop"

$candidates = @()
$base = Join-Path $env:LOCALAPPDATA "Programs\Python"
if (Test-Path $base) {
    # Newest version first, so 3.13 wins over 3.12 when both are installed.
    $candidates += Get-ChildItem $base -Directory -Filter "Python3*" |
        Sort-Object Name -Descending |
        ForEach-Object { $_.FullName }
}

# Also catch a machine-wide install, which is common on managed machines.
$machine = "C:\Program Files\Python312"
if (Test-Path $machine) { $candidates += $machine }

if (-not $candidates) {
    Write-Host "[ERROR] No Python 3.x install found." -ForegroundColor Red
    Write-Host "        Install it from https://www.python.org/downloads/" -ForegroundColor Red
    exit 1
}

$pythonDir = $candidates[0]
$pythonExe = Join-Path $pythonDir "python.exe"
if (-not (Test-Path $pythonExe)) {
    Write-Host "[ERROR] $pythonExe is missing." -ForegroundColor Red
    exit 1
}

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($null -eq $userPath) { $userPath = "" }
$entries = $userPath -split ";" | Where-Object { $_ -ne "" }

$added = @()
foreach ($dir in @($pythonDir, (Join-Path $pythonDir "Scripts"))) {
    if (-not (Test-Path $dir)) { continue }
    $already = $entries | Where-Object { $_.TrimEnd("\") -ieq $dir.TrimEnd("\") }
    if (-not $already) {
        $entries += $dir
        $added += $dir
    }
}

if (-not $added) {
    Write-Host "[OK] Python is already on your PATH:" -ForegroundColor Green
    Write-Host "     $pythonDir"
} else {
    [Environment]::SetEnvironmentVariable("Path", ($entries -join ";"), "User")
    Write-Host "[OK] Added to PATH:" -ForegroundColor Green
    $added | ForEach-Object { Write-Host "     $_" }
}

# Prove the interpreter actually runs, rather than assuming it does.
$version = & $pythonExe -c "import sys; print(sys.version.split()[0])" 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Host "[OK] $pythonExe reports Python $version" -ForegroundColor Green
} else {
    Write-Host "[WARN] $pythonExe exists but did not run. It may be the Microsoft Store alias." -ForegroundColor Yellow
    Write-Host "       Settings > Apps > Advanced app settings > App execution aliases" -ForegroundColor Yellow
    Write-Host "       -> switch off python.exe and python3.exe, then rerun this script." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Open a NEW terminal for the change to take effect, then run:  py --version" -ForegroundColor Cyan
