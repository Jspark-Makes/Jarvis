# Windows build

JARVIS targets Windows 11 x64 and uses the existing PySide6/NEXUS interface.
The release is a PyInstaller onedir app wrapped by an Inno Setup installer.
The icon and Windows product version are in config/jarvis.ico and
packaging/version_info.txt.

## Prerequisites

- 64-bit Python 3.11 or 3.12 (validated here with Python 3.12.10)
- Inno Setup 6 (iscc.exe on PATH)
- Network access to install requirements.txt
- The Microsoft Visual C++ 2015–2022 x64 Redistributable may be required on a
  clean Windows 11 machine if it is not already installed. It is not bundled by
  this installer.
- Ollama is optional and external; its models are not bundled or downloaded.
  Gemini needs a user supplied key and internet access. The small English
  Vosk speech model is bundled for offline transcription; API credentials are
  never bundled.

## Build

From PowerShell at the project root, run:

    .\scripts\build_windows.ps1

The script installs declared runtime, webcam gesture, and build dependencies,
runs project diagnostics and pytest, builds `dist\JARVIS\JARVIS.exe`, then
creates the installer under `dist\installer`. It stops at the first failed
gate. Inno Setup 6 is required only for the installer step.
For a hosted updater build, pass the GitHub repository:

    .\scripts\build_windows.ps1 -Repository "owner/repository"

That writes a non-secret config/release.json into the local build input.
Do not commit it if you do not want to configure updates for source builds.

The current source build was produced and smoke-tested. This script remains the
reproducible release path for future builds and installer creation.
