# Release guide

1. Finish the change and review the working tree.
2. Update jarvis/version.py, packaging/JARVIS.iss,
   packaging/version_info.txt and docs/CHANGELOG.md.
3. Run .\scripts\build_windows.ps1 -Repository "owner/repository" on a
   Windows 11 x64 build machine with Python 3.11 and Inno Setup 6.
4. Install the produced installer on a clean Windows account. Exercise startup,
   companion/workspace, tray, voice, chat, local Ollama, cloud-provider error
   handling, settings, VYNEX if configured, and user-data preservation.
5. After review and passing checks, create and push a semantic version tag.
   The Windows release GitHub workflow builds and publishes only if its gates
   pass.
6. Keep the prior installer available until the new release has been exercised.

The current checkout has no Git remote configured; it cannot publish a release
until a remote repository is created and connected.
