# Updates

Settings > JARVIS Updates can check, download, verify and open a Windows
installer. Startup checks run asynchronously and may be disabled in Settings.
The selected channel is stored in the local user-data directory.

For a packaged release build, config/release.json contains the public
owner/repository source. The updater reads GitHub Releases over HTTPS, obtains
jarvis-update.json, downloads the installer only over HTTPS and verifies its
SHA-256 before making it available to the installer button. A changed file or
checksum mismatch is rejected. Development channel checks never offer installs.

GitHub Actions publishes stable/prerelease tags after diagnostics, tests,
PyInstaller and Inno Setup succeed. Use semantic tags such as v1.2.3 or
v1.2.3-beta.1. Releases are not signed yet; the manifest checksum protects
against transfer corruption and mismatch but does not establish publisher
identity. Configure a Windows code-signing certificate and verify its
Authenticode identity before treating packages as publisher-authenticated.

Installation is an explicit user action and runs through Inno Setup, outside
the running JARVIS process. The installer leaves %LOCALAPPDATA%\JARVIS alone.
Automatic rollback after a broken post-install launch is not yet implemented;
retain the previous installer when upgrading.

No Git remote/release repository is configured in this checkout. A packaged
build must be created with the repository setting before online update checks
can find releases.
