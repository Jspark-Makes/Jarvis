"""Native-UI subsystems added by NEXUS (settings panel, island, theme).

These are BACKENDS: they compute data and perform writes. They never touch Qt
directly, so they can be unit-tested headless and called from any thread. The
Qt window in ui.py marshals their results onto the GUI thread.
"""
