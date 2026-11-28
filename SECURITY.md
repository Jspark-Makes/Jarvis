# Security notes

- Error history, logs, repair proposals and memory are local and pass through
  the existing credential redactor before persistence.
- AI diagnosis is opt-in, marked unverified and never executed as code.
- Source repair only stages a deterministic, narrow syntax repair. Applying
  source patches and restoring snapshots go through JARVIS's existing
  confirmation gate. Installed builds do not stage edits into the application.
- The updater requires HTTPS and a SHA-256 match before opening an installer.
  Releases are not code-signed in this repository yet; a checksum is not a
  substitute for publisher signature verification.
- API credentials and writable state are outside the installation directory
  for packaged builds. Keep .env, private config and release tokens out of
  version control and release artifacts.
- The release workflow uses GitHub's scoped GITHUB_TOKEN only to publish a
  release. No repository secrets are embedded in the application.
- The former `core/features/computer_use/sandbox.py` is a folder-scoped host
  execution helper, not a security sandbox. It remains subject to Windows user
  permissions and must never be described as VM isolation.
- `core/sandbox_manager.py` is the isolated-code execution boundary. When a
  local Docker daemon is unavailable, it disables execution and only allows
  workspace lifecycle operations. Docker runs mount only the task workspace,
  disable networking by default, and apply resource and capability limits.
  This has not been live-tested on a Docker-enabled host in the current run.
- Computer Use can operate the live desktop. Risky actions request approval;
  screenshots stay local and the preview capture is user initiated. This is
  separate from the code sandbox and does not confine desktop side effects.
