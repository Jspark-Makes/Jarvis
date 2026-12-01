# NEO (Beta)

**NEO is a Windows desktop AI assistant with a compact floating interface, voice interaction, and optional tools for computer tasks.** This project is in beta; features and hardware support can vary by release and configuration.

[![Latest beta release](https://img.shields.io/github/v/release/Jspark-Makes/Neo?include_prereleases&label=latest%20beta)](https://github.com/Jspark-Makes/Neo/releases)
[![Windows](https://img.shields.io/badge/platform-Windows-2864D8)](https://github.com/Jspark-Makes/Neo/releases)
[Website](https://jspark-makes.github.io/Neo/) · [Download NEO](https://github.com/Jspark-Makes/Neo/releases/latest) · [Report a bug](https://github.com/Jspark-Makes/Neo/issues/new?template=bug_report.yml) · [Security](SECURITY.md)

## What it can do

- Talk through Gemini Live, with voice and text controls in the NEXUS interface.
- Use supported local text models through Ollama when Ollama and a model are installed and configured. **The live voice session still requires a Gemini API key and internet access.**
- Offer desktop actions, file tools, chat, agent tasks, and plugins. Some actions need separate setup or user approval.
- Show a floating Dynamic Island and optional hand-gesture controls. Camera use must be enabled in the gesture panel; gesture dependencies are optional.
- Keep app settings and personal data on the PC. See [Security](SECURITY.md) and [Installation](INSTALLATION.md).

These are available capabilities, not a claim that every integration works on every PC. Check the release notes and [capability ledger](CAPABILITIES.md); cloud services, camera hardware, permissions, and optional credentials can affect availability.

## Install on Windows

1. Download the newest **Neo-Setup** installer from [Releases](https://github.com/Jspark-Makes/Neo/releases/latest).
2. Run the installer. If Windows asks for the Microsoft Visual C++ 2015–2022 x64 runtime, install it from Microsoft's official download page.
3. Open NEO and add your Gemini API key in Settings. Keep the key private.

Ollama is optional and installed separately. NEO does not download Ollama or models for you. See [Installation](INSTALLATION.md) for data locations, upgrades, and prerequisites.

## Run from source

Use 64-bit Python 3.11 or 3.12 on Windows:

```powershell
git clone https://github.com/Jspark-Makes/Neo.git
cd Neo
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Add `GEMINI_API_KEY` to your local `.env`, then run:

```powershell
python main.py
```

Never commit `.env`, API keys, personal configuration, memory, or logs. The release build instructions are in [BUILD.md](BUILD.md).

## Feedback and contributions

Found a problem? Open a [bug report](https://github.com/Jspark-Makes/Neo/issues/new?template=bug_report.yml) with the NEO version, Windows version, steps to reproduce, and a redacted error message. **Do not attach API keys, `.env` files, personal data, or unredacted logs.** Use the private process in [SECURITY.md](SECURITY.md) for security issues.

Ideas and code contributions are welcome through issues and pull requests. Read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## License

NEO is proprietary software. The repository's [LICENSE](LICENSE) governs copying, redistribution, and derivative works; public visibility does not grant permission to reuse or republish the code.
