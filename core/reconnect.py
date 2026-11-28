"""
core/reconnect.py — classifying why a Live session ended.

WHY THIS FILE EXISTS
    These helpers were a self-contained block in main.py: the signal exception
    the session TaskGroup raises to force a rebuild, and the classifiers that
    decide whether a drop is worth retrying. Extracting them (with the tool
    schema and the audio pipeline) is what brought main.py back under the
    project's own HUGE_FILE_LINES self-check.

    They depend on nothing in main.py — only on the built-in exception types —
    so this module has no imports from the app and cannot create a cycle.

WHY THE FLATTENING MATTERS
    asyncio.TaskGroup does not raise the child exception; it raises a group
    containing it, and groups nest. Every classifier below therefore works on
    the LEAVES. Each one re-flattening the tree by hand is exactly how the
    classifiers drift apart, so _iter_exceptions is the single place that knows
    the shape.
"""
from __future__ import annotations


class ReconnectSignal(Exception):
    """Raised inside the session TaskGroup to force a clean, voluntary reconnect
    (e.g. the user picked a new voice — the voice is fixed at connect time, so
    the session must be rebuilt).

    Carries `keep_context`: True for an ordinary rebuild, where the stored
    resumption handle is replayed and the conversation continues; False when the
    new session must genuinely start clean (see the voice-change note in
    _on_voice_change)."""

    def __init__(self, keep_context: bool = True):
        super().__init__()
        self.keep_context = keep_context


def _iter_exceptions(exc: BaseException):
    """Yield every leaf exception, unwrapping nested Group exceptions.

    TaskGroup does not raise the child exception directly; it raises a group
    containing it, and nested groups are possible. Every classifier here needs
    the leaves, and each one re-flattening the tree by hand is how they drift.
    """
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            yield from _iter_exceptions(sub)
    else:
        yield exc


def is_reconnect_signal(exc: BaseException) -> bool:
    """True if `exc` is a ReconnectSignal, or a group that wraps one."""
    return any(isinstance(leaf, ReconnectSignal) for leaf in _iter_exceptions(exc))


# Close codes and phrases that mean the socket broke, not the request. The Live
# endpoint surfaces an opaque 1011 or a bare 1006 when a session is dropped
# server-side. They arrive as an APIError carrying that status, which the generic
# handlers in main.py never matched: every drop printed a full Traceback plus
# ExceptionGroup dump, then retried after a flat 3s with no growth, so a real
# outage became an endless reconnect storm.
TRANSIENT_LIVE_CODES = (1001, 1006, 1011, 1012, 1013)

TRANSIENT_MARKERS = (
    "internal error occurred",
    "abnormal closure",
    "no close frame received",
    "connection closed",
    "connection refused",
    "actively refused",
    "connection reset",
    "winerror 1236",
    "network connection was aborted",
)

_RESUME_REJECTION_MARKERS = (
    "invalid resumption handle",
    "expired resumption handle",
    "resumption handle expired",
    "invalid resume handle",
    "resume handle expired",
    "invalid resumption token",
    "expired resumption token",
    "resumption token expired",
    "could not resume session",
    "failed to resume session",
)


def is_transient_disconnect(exc: BaseException) -> bool:
    """True for a dropped or overloaded Live connection, however it is wrapped.

    Deliberately does NOT treat every APIError as transient: an invalid-key
    response or malformed request must reach its dedicated handler rather than
    be retried forever against a server that will never accept it.
    """
    for leaf in _iter_exceptions(exc):
        text = f"{type(leaf).__name__}: {leaf}".lower()
        if any(m in text for m in TRANSIENT_MARKERS):
            return True
        if any(str(code) in text for code in TRANSIENT_LIVE_CODES):
            return True
    return False


def is_resume_handle_rejection(
    exc: BaseException,
    *,
    resumed_with_handle: bool,
    handle_refreshed: bool,
) -> bool:
    """Only treat a failure as a bad resume handle when the failed attempt used one.

    An opaque transient disconnect before the server issues a replacement handle
    also invalidates the handle that was just used. Once a new handle arrives,
    unrelated failures must not discard it.
    """
    if not resumed_with_handle:
        return False

    for leaf in _iter_exceptions(exc):
        text = f"{type(leaf).__name__}: {leaf}".lower()
        if any(marker in text for marker in _RESUME_REJECTION_MARKERS):
            return True

    return not handle_refreshed and is_transient_disconnect(exc)


def is_invalid_live_request(exc: BaseException) -> bool:
    """Recognize malformed Live requests without treating every 1007 as a bad key."""
    markers = (
        "request contains an invalid argument",
        "invalid_argument",
        "invalid frame payload data",
    )
    return any(
        any(marker in f"{type(leaf).__name__}: {leaf}".lower() for marker in markers)
        for leaf in _iter_exceptions(exc)
    )


def is_invalid_api_key(exc: BaseException) -> bool:
    """Match the server's actual invalid-key message, not the generic 1007 code."""
    markers = (
        "api key not valid",
        "api key is not valid",
        "invalid api key",
        "api key invalid",
    )
    return any(
        any(marker in f"{type(leaf).__name__}: {leaf}".lower() for marker in markers)
        for leaf in _iter_exceptions(exc)
    )


# How long a command is worth replaying after a reconnect. Past this the user
# has moved on and answering it is more disruptive than dropping it.
PENDING_TEXT_TTL = 30.0


def keep_context_of(exc: BaseException) -> bool:
    """Read `keep_context` off a reconnect signal, unwrapping any group.

    Defaults to True: an unexpected shape must not silently wipe the
    conversation.
    """
    for leaf in _iter_exceptions(exc):
        if isinstance(leaf, ReconnectSignal):
            return getattr(leaf, "keep_context", True)
    return True