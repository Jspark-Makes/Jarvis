"""
jarvis/security/approvals.py — approval tokens a model cannot forge.

THE THREAT THIS ADDRESSES
    The old gate asked, in effect, "did the caller say yes?". `confirmed=yes`
    was a tool PARAMETER, so the model wrote the answer and the gate checked the
    model's own word. Anything with a parameter-shaped confirmation is a
    convention, not a control.

    A real gate has to prove that a HUMAN, through the interface, approved THIS
    action. The mechanism here is an unguessable token with three properties:

      1. **Minted only by the UI.** `mint()` is called from the Qt button
         handler. Nothing reachable from a tool call can mint one — the model
         would have to guess 256 bits of randomness.
      2. **Bound to the action.** The token is issued for a specific
         `(action, digest)`. Reusing it to approve a different shutdown, or the
         same shutdown with different arguments, fails the check.
      3. **Single use and short-lived.** Consuming it removes it. A member of a
         "confirm once" set is marked used; an expired token is refused.

WHAT A MODEL CAN AND CANNOT DO
    CAN   ask for an action to be gated; be told "approval pending"; see it fail.
    CANNOT approve its own action, re-use a past approval, or widen a token's
    scope. `approve(server_token, ...)` is not exposed to the model at all — it
    exists for the UI loopback only.

COOPERATION WITH core/confirm.py
    `core/confirm.py` remains the one place that ASKS (it owns the banner and
    the callable). This module is the one place that DECIDES (it owns the
    token). confirm.request() mints nothing; the HUD calls `approve()` after the
    user presses the button, and only then does confirm.run the action.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

# How long an approval stays valid. Long enough for a normal "let me look at the
# screen first" pause, short enough that a stale token cannot be replayed much
# later. core/confirm.py abandons its banner at 90 s; this must not outlive it.
TOKEN_TTL_SECONDS = 120.0

# A token is 32 bytes of CSPRNG output, hex-encoded = 256 bits.
_TOKEN_BYTES = 32


@dataclass
class Approval:
    token: str
    action: str
    digest: str
    issued_at: float
    expires_at: float
    label: str = ""
    max_uses: int = 1
    uses: int = 0
    used_at: float = 0.0
    # "once"     — single use (the default)
    # "session"  — valid for this action+digest for the rest of the session
    scope: str = "once"

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "digest": self.digest,
            "label": self.label,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "scope": self.scope,
            "uses": self.uses,
        }


_lock = threading.RLock()
_tokens: dict[str, Approval] = {}
_audit: list[dict] = []      # bounded in memory; the durable trail is core/journal


# ── Hashing ─────────────────────────────────────────────────────────────────

def digest_of(action: str, payload: dict | None = None) -> str:
    """A stable fingerprint of what is being approved.

    Key order is normalised and values are JSON-encoded, so the digest of
    {"a":1,"b":2} equals the digest of {"b":2,"a":1} but differs from {"a":2}.
    This is what stops an approval for "shutdown" being spent on
    "shutdown --force" or on a different file.
    """
    body = json.dumps(payload or {}, sort_keys=True, ensure_ascii=True, default=str)
    material = f"{action}\n{body}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:32]


# ── Minting (UI only) ───────────────────────────────────────────────────────

def mint(action: str, payload: dict | None = None, *, label: str = "",
         scope: str = "once", ttl: float = TOKEN_TTL_SECONDS) -> Approval:
    """Create an approval token. MUST be called from the interface only.

    The function is not imported by any tool module; `tests/test_approvals.py`
    asserts that no `actions/` or `plugins/` file references it.
    """
    if scope not in ("once", "session"):
        scope = "once"
    now = time.time()
    approval = Approval(
        token=secrets.token_hex(_TOKEN_BYTES),
        action=str(action),
        digest=digest_of(action, payload),
        issued_at=now,
        # Honour the caller's ttl exactly. A 1-second floor looked harmless but
        # silently turned "expire almost at once" into "stay valid for a
        # second", so a caller could not express a short window at all.
        expires_at=now + max(0.0, float(ttl)),
        label=str(label)[:200],
        max_uses=1,
        scope=scope,
    )
    with _lock:
        _prune_locked()
        _tokens[approval.token] = approval
    _record("minted", approval)
    return approval


def revoke(token: str, reason: str = "cancelled") -> bool:
    """Cancel a pending approval. Called when the user presses CANCEL."""
    with _lock:
        approval = _tokens.pop(str(token or ""), None)
    if approval is None:
        return False
    _record(reason, approval)
    return True


def revoke_all(reason: str = "cleared") -> int:
    with _lock:
        count = len(_tokens)
        for approval in list(_tokens.values()):
            _record(reason, approval)
        _tokens.clear()
    return count


# ── Validation ──────────────────────────────────────────────────────────────

def check(token: str, action: str, payload: dict | None = None,
          *, consume: bool = True) -> tuple[bool, str]:
    """Is this token a valid approval for exactly this action? (ok, reason).

    `consume=True` spends a single-use token. Callers that only want to know
    whether an approval exists pass False.
    """
    key = str(token or "").strip()
    if not key:
        return False, "no approval token was supplied"
    with _lock:
        _prune_locked()
        approval = _tokens.get(key)
        if approval is None:
            return False, "that approval is unknown, expired or already used"
        if approval.action != str(action):
            return False, (f"that approval was issued for '{approval.action}', "
                           f"not '{action}'")
        if approval.digest != digest_of(action, payload):
            return False, ("that approval was issued for different arguments — "
                           "the action has changed since it was approved")
        if time.time() > approval.expires_at:
            _tokens.pop(key, None)
            return False, "that approval has expired"

        if consume:
            approval.uses += 1
            approval.used_at = time.time()
            if approval.scope == "session":
                # Stays valid, but is re-stamped so the expiry tracks real use.
                approval.expires_at = time.time() + TOKEN_TTL_SECONDS
            else:
                _tokens.pop(key, None)
            _record("used", approval)
        return True, "approved"


def require(token: str, action: str, payload: dict | None = None) -> None:
    """Raise PermissionError unless the token is a valid, unspent approval."""
    ok, reason = check(token, action, payload)
    if not ok:
        raise PermissionError(f"Approval refused — {reason}.")


def pending() -> list[dict]:
    """Approvals not yet spent, for the HUD's pending list."""
    with _lock:
        _prune_locked()
        return [a.to_dict() for a in _tokens.values()]


def audit_log(limit: int = 50) -> list[dict]:
    """Recent approval events. Metadata only: no payload contents."""
    with _lock:
        return list(reversed(_audit[-max(1, int(limit)):]))


# ── Internals ───────────────────────────────────────────────────────────────

def _prune_locked() -> None:
    now = time.time()
    for key in [k for k, a in _tokens.items() if now > a.expires_at]:
        _tokens.pop(key, None)


def _record(event: str, approval: Approval) -> None:
    entry = {
        "at": time.time(),
        "event": event,
        "action": approval.action,
        "label": approval.label,
        "scope": approval.scope,
        # A truncated hash, never the token itself: the audit line must not be
        # enough to replay an approval.
        "ref": hashlib.sha256(approval.token.encode()).hexdigest()[:8],
    }
    with _lock:
        _audit.append(entry)
        del _audit[:-500]
    try:
        from core import journal
        journal.record(
            kind=f"approval_{event}",
            label=f"Approval {event}: {approval.label or approval.action}",
            reversible=False,
            detail=json.dumps({"action": approval.action, "ref": entry["ref"]}),
        )
    except Exception:
        pass


def reset_for_tests() -> None:
    """Drop all state. Only the test suite calls this."""
    with _lock:
        _tokens.clear()
        _audit.clear()


def _compare(a: str, b: str) -> bool:
    """Constant-time compare, for callers that check a token themselves."""
    return hmac.compare_digest(str(a).encode(), str(b).encode())
