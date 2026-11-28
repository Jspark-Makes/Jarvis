param([string]$Python = "python", [string]$Repository = "")
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root
if (-not (Test-Path "config/jarvis.ico")) { throw "Required icon is missing: config/jarvis.ico" }
if ($Repository -and $Repository -notmatch "^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$") { throw "Repository must be owner/name." }
if ($Repository) {
  $ReleaseConfig = @{ repository = $Repository } | ConvertTo-Json
  Set-Content -LiteralPath "config/release.json" -Value $ReleaseConfig -Encoding utf8
  $env:JARVIS_GITHUB_REPOSITORY = $Repository
} elseif (Test-Path -LiteralPath "config/release.json") {
  $BuildRelease = Get-Content -Raw "config/release.json" | ConvertFrom-Json
  $Repository = [string]$BuildRelease.repository
  if ($Repository -and $Repository -notmatch "^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$") { throw "config/release.json contains an invalid repository." }
}
$BuildEnv = Join-Path $Root ".build-venv"
$BuildPython = Join-Path $BuildEnv "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $BuildPython)) {
  & $Python -m venv $BuildEnv
  if ($LASTEXITCODE -ne 0) { throw "Could not create the isolated Windows build environment." }
}
& $BuildPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Runtime dependency installation failed." }
& $BuildPython -m pip install "numpy>=1.24,<2" "protobuf>=4.25.3,<5" "opencv-python>=4.10,<5" matplotlib absl-py attrs flatbuffers
if ($LASTEXITCODE -ne 0) { throw "Gesture tracking runtime dependencies failed." }
& $BuildPython -m pip install --no-deps -r requirements-gesture.txt
if ($LASTEXITCODE -ne 0) { throw "Gesture tracking dependency installation failed." }
& $BuildPython -m pip install -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "Build dependency installation failed." }
& $BuildPython -m core.diagnostics --json
if ($LASTEXITCODE -ne 0) { throw "Project diagnostics failed; build stopped." }
& $BuildPython -m pytest -q tests
if ($LASTEXITCODE -ne 0) { throw "Automated tests failed; build stopped." }
$env:PYTHONPATH = $Root
& $BuildPython -m PyInstaller --noconfirm --clean Jarvis.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
$Iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
if (-not $Iscc) {
  $UserProgramCompiler = Join-Path $env:USERPROFILE "AppData\Local\Programs\Inno Setup 6\ISCC.exe"
  $LocalAppCompiler = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"
  foreach ($Candidate in @($UserProgramCompiler, $LocalAppCompiler,
      "C:\Program Files (x86)\Inno Setup 6\ISCC.exe", "C:\Program Files\Inno Setup 6\ISCC.exe")) {
    if (Test-Path -LiteralPath $Candidate) { $Iscc = Get-Command -Name $Candidate -ErrorAction SilentlyContinue; break }
  }
}
if (-not $Iscc) { throw "Install Inno Setup 6; iscc.exe was not found." }
& $Iscc.Source "packaging/JARVIS.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup installer build failed." }
$Version = (Select-String -Path "jarvis/version.py" -Pattern '__version__\s*=\s*["'']([^"'']+)').Matches.Groups[1].Value
$Installer = Join-Path $Root "dist/installer/JARVIS-Setup-$Version.exe"
if (-not (Test-Path -LiteralPath $Installer)) { throw "Installer output was not created." }
$Digest = (Get-FileHash -Algorithm SHA256 -LiteralPath $Installer).Hash.ToLower()
$Notes = Get-Content docs/CHANGELOG.md -Raw
$Manifest = @{
  version = $Version
  release_date = [DateTime]::UtcNow.ToString("o")
  minimum_supported_version = "0.1.0"
  download_url = ""
  sha256 = $Digest
  size = (Get-Item -LiteralPath $Installer).Length
  signature_url = ""
  release_notes = $Notes.Substring(0, [Math]::Min(12000, $Notes.Length))
}
if ($Repository) {
  $Manifest.download_url = "https://github.com/$Repository/releases/download/v$Version/JARVIS-Setup-$Version.exe"
}
$Manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "dist/jarvis-update.json" -Encoding utf8
Write-Host "Build gates passed. Installer: $Installer"
