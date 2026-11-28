"""JARVIS NEXUS — the PySide6 desktop shell (replaces the old PyQt6 HUD).

`NexusUI` is the public entry point; import as ::

    from jarvis.ui.nexus import NexusUI

The Qt layer lives in ``window.py``, the data layer in ``service.py`` and the
interface itself in ``index.html`` + ``theme.css``.
"""
from .window import NexusUI, NexusWindow, run_standalone  # noqa: F401
