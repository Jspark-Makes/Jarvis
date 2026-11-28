# JARVIS Sandbox

The Sandbox page manages per-task workspaces under `%LOCALAPPDATA%\\JARVIS\\sandboxes` in packaged builds (source checkouts use the project data directory).

## Current execution modes

- **Docker isolated runner:** enabled only when the local Docker engine is running. It uses only locally cached images, one task at a time, a 1.5 GB memory limit, two CPU limit, 128 process limit, no Linux capabilities, no-new-privileges, a read-only container root, and the workspace as the only mounted host directory. Network is disabled by default. The UI requires a separate confirmation before enabling network access or running a command that appears to install software. JARVIS never pulls an image automatically.
- **Restricted workspace mode:** available even without Docker. It can create, reset, and remove temporary folders. It does not execute terminal commands, Python, build steps, or generated code. It is not a security sandbox.

Windows Sandbox and WSL2 are not execution backends in this implementation. Their presence is not treated as proof of an isolated runner. Add them only with a dedicated runner and boundary tests.

## Use

Open **More → Sandbox**, create a workspace, and optionally enter a project folder to copy after approving access. JARVIS skips environment files, common key files, browser/profile folders, virtual environments, dependency folders, and Git data; it caps copies at 2000 files and 200 MB. Review the workspace files before running a command. Select an existing local Docker image, enter a command, and run. Leave network access off unless the task needs it and you approve the prompt. The Docker image must already be present locally.

Reset clears workspace contents. Delete permanently removes that temporary workspace and requires an in-app confirmation. Stop requests cancellation of the active Docker CLI process. Do not rely on this runner for hostile code; a container is practical isolation, not a substitute for a dedicated disposable VM.

## Current machine status

At the time of this implementation, Docker and Windows Sandbox were unavailable and WSL was installed as a command but the WSL environment itself was not installed. Therefore the actual working mode on this PC is **Restricted workspace mode**, with code execution disabled. The UI must not claim code ran in isolation unless Docker engine readiness is confirmed.

## Limits

The dashboard lists workspace files, recent execution history, and live Docker CPU, memory, and process readings while a task is running. It supports exporting selected files after confirmation to `Documents\\JARVIS Exports`. It does not manage Windows Sandbox/WSL. The Docker backend accepts shell commands inside the selected local image; carefully inspect commands and artifacts. Network approvals are per run, while other commands remain offline. Only one job is permitted at once to fit this PC's memory.
