"""jarvis_core — JARVIS's independent orchestration and PC-tool layer.

    from jarvis_core.core import Brain
    print(Brain().ask("how much RAM am I using?").text)

Design rule (see docs/ARCHITECTURE.md): this package never imports Qt, never
reads API keys directly, and never touches a protected system path except
through `jarvis_core.safety`. The Qt interface imports *this*, not the reverse.
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "1.0.0"
