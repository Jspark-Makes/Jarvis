# Installation

Run JARVIS-Setup-<version>.exe and follow the per-user installer. It installs
to %LOCALAPPDATA%\Programs\JARVIS without administrator rights, registers
Start Menu and optional Desktop shortcuts, and may close a running JARVIS
process during an upgrade.

The Microsoft Visual C++ 2015–2022 x64 Redistributable is an external runtime
prerequisite on systems where it is not already present. Ollama and its models
are also installed separately. JARVIS does not install either automatically.

Application data is kept separately in %LOCALAPPDATA%\JARVIS: .env,
preferences, SQLite databases, repair snapshots, downloads and logs. The
installer does not include these files and uninstall does not remove that
folder. Back it up manually before changing computers.

When moving from a source checkout to the installed app, enter API keys again
in Settings or copy the private .env file yourself. Never put .env,
config/api_keys.json, databases or personal memory into a release package.
Ollama and any model it uses remain separately installed.
