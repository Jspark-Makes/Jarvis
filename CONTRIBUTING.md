# Contributing

Thanks for helping improve NEO. For a bug or idea, open an issue first so the change can be scoped before code is written. Keep pull requests focused and avoid unrelated formatting or generated files.

## Before opening a pull request

1. Describe the user-visible problem and the smallest change that fixes it.
2. Do not include API keys, `.env` files, personal configuration, memory, screenshots containing private information, or logs with secrets.
3. Run the relevant checks. For Python changes, use `python -m pytest -q tests`; for release changes, follow [BUILD.md](BUILD.md).
4. In the pull request, list what changed, what you checked, and anything that still needs a real device, credential, or live service to verify.

The repository is proprietary. Submitting a pull request does not change the terms in [LICENSE](LICENSE); ask the maintainer before contributing code if those terms are unclear.

For security vulnerabilities, follow [SECURITY.md](SECURITY.md) instead of filing a public issue.
