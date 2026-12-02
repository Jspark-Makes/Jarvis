"""
jarvis/ — NEO application services and user interface.

WHY A NEW PACKAGE WHEN core/ AND actions/ ALREADY EXIST
    The existing tree (`core/`, `actions/`, `plugins/`, `ui.py`) is ~60k lines of
    working, tested code. Moving it wholesale would break every import, the
    self-check, the plugin loader and the launch scripts for no user-visible
    gain — so the rule for this package is: **new subsystems live here, old ones
    stay where they are and are described by this package, not relocated into
    it.**

    What lives here is the layer that did not exist before:

        jarvis/core/registry.py     the capability ledger (74 capabilities)
        jarvis/ui/settings.py       the Settings panel backend
        jarvis/security/            (Phase 2) approval tokens
        jarvis/ui/dynamicbar/       the always-on-top desktop interface

    Nothing in `jarvis/` may be imported by `main.py` at module scope unless it
    is cheap: startup time on this machine is already ~2 s and the UI must paint
    before any optional subsystem is touched.

VERSION
    Kept in step with core/version.py's release metadata; see `__version__` below.
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "NEO-0.1"
