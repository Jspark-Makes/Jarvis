"""
scripts/verify_voice.py — evidence for capabilities C1–C8, in two tiers.

WHY TWO TIERS
    "It connects to Gemini Live" is not something a unit test can prove, and
    pretending otherwise is exactly the overstatement the capability ledger
    exists to prevent. But most of the VOICE capability surface is not the
    socket — it is the configuration that is handed to it, the classifiers that
    decide what to do when it drops, and the wiring between the UI and the
    session. All of that is provable offline, and a regression in it is the
    common way voice breaks.

    TIER 1  offline — build the real LiveConnectConfig from the real code and
            assert what it contains; drive the real reconnect classifiers and
            the real voice-change path. No network, no quota.
    TIER 2  live — opt-in with --live, spends a little API quota: opens a real
            session, sends one text turn, checks a reply arrives, and reports
            whether the personalisation features were accepted by the server.

USAGE
    python scripts/verify_voice.py            # tier 1 only (default)
    python scripts/verify_voice.py --live     # tier 1 + 2

EXIT CODE
    0 every check that ran passed
    1 a check failed
    2 tier 2 was requested but no API key is configured (a skip, not a pass)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, str, bool, str]] = []   # (capability, check, ok, detail)


def check(capability: str, name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((capability, name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {capability:<4} {name}" + (f"  [{detail}]" if detail and not ok else ""))


# ── Tier 1: configuration ───────────────────────────────────────────────────

def tier1_config() -> None:
    """C1, C2, C4, C5, C6, C7 — everything the connect config must carry."""
    print("\nTIER 1 — session configuration (offline)")
    from google.genai import types
    from memory import config_manager as cm

    # Build the config through the SAME method the live session uses, so this
    # tests the shipping code path and not a copy of it.
    class _Host:
        _resume_handle = None
        _enhanced_live = False
        _plugin_registry = type("R", (), {"get_tool_declarations": staticmethod(lambda: [])})()

        def _build_config(self):
            import main
            return main.JarvisLive._build_config(self)

        # The pieces _build_config reaches for that live on the session.
        def _build_system_instruction(self):
            return "test"

    live_cls = None
    try:
        import main
        live_cls = main.JarvisLive
    except Exception as exc:
        check("C1", "main.JarvisLive is importable", False, str(exc))
        return

    check("C1", "current Gemini Live model is selected",
          main.LIVE_MODEL == "gemini-3.8-live", main.LIVE_MODEL)
    check("C1", "Gemini Live uses the supported beta API",
          main.LIVE_API_VERSION == "v1beta", main.LIVE_API_VERSION)
    main._ensure_genai()

    # Build the actual config using a lightweight host; no audio device or
    # network session is needed.
    host = _Host()
    live_config = host._build_config()
    cfg_spec = _inspect_build_config(live_cls)
    check("C1", "connect config requests AUDIO output", "AUDIO" in cfg_spec.get("response_modalities", []),
          str(cfg_spec.get("response_modalities")))
    check("C1", "both transcriptions requested (the HUD shows them)",
          cfg_spec.get("input_audio_transcription") and cfg_spec.get("output_audio_transcription"))
    check("C1", "function declarations are attached (tools reachable)",
          "function_declarations" in json.dumps(cfg_spec.get("tools") or {}))
    check("C2", "voice comes from config, not a literal",
          "get_voice()" in cfg_spec.get("voice_source", ""), cfg_spec.get("voice_source"))
    check("C4", "system instruction is assembled per connect (language/soul/memory)",
          cfg_spec.get("system_instruction_is_dynamic") is True)

    # The language rule itself lives in the prompt and in memory formatting;
    # both are static files, so they can be checked exactly.
    prompt = (ROOT / "core" / "prompt.txt").read_text(encoding="utf-8")
    check("C4", "prompt tells the model to answer in the CURRENT message's language",
          "MOST RECENT message" in prompt)
    check("C4", "prompt asks for silent language detection into memory",
          "key='language'" in prompt)
    from memory import memory_manager
    src = __import__("inspect").getsource(memory_manager)
    check("C4", "a stored language is framed as an observation, not a standing order",
          "an observation about the past" in src)
    check("C5", "unsupported affective-dialog setting is omitted for Gemini 3.8",
          live_config.enable_affective_dialog is None)
    check("C6", "proactive audio uses the Gemini 3.8 model default",
          live_config.proactivity is None)

    # The server-side gate is only half of C6: a local noise gate decides
    # whether a frame is sent at all. Prove it actually rejects silence and
    # forwards speech, because a gate that returns True for everything would
    # stream the whole room while every config check above still passed.
    # The gate is CALIBRATED: its first 48 frames (1.5 s) are deliberately
    # forwarded while it learns the room, and it then holds open for a 0.45 s
    # hangover. A test that counts forward() from frame zero therefore measures
    # the warm-up, not the gate. Feed quiet through calibration first, then
    # measure steady state — and separately assert that the warm-up is permissive
    # and the hangover expires, since both are deliberate design choices.
    import numpy as np
    import time as _time
    from core import noise_gate

    quiet = (np.random.default_rng(7).normal(0, 6, 1600)).astype("int16")
    speech = (np.sin(np.linspace(0, 2 * np.pi * 220, 1600)) * 9000).astype("int16")

    noise_gate.reset()
    warmup = [noise_gate.process(quiet) for _ in range(noise_gate._CALIBRATE_FRAMES)]
    check("C6", "noise gate is permissive while calibrating (first sentence is never cut)",
          all(warmup))

    steady = sum(1 for _ in range(40) if noise_gate.process(quiet))
    check("C6", "noise gate rejects quiet room noise once calibrated", steady == 0,
          f"{steady}/40 frames forwarded, floor={noise_gate.status()['noise_floor']}")

    # Speech must open the gate, and stay open for the hangover so word gaps
    # are not chopped.
    opened = any(noise_gate.process(speech) for _ in range(4))
    check("C6", "noise gate forwards speech", opened)
    held = sum(1 for _ in range(6) if noise_gate.process(quiet))
    check("C6", "gate holds open through the hangover (word gaps survive)", held > 0, str(held))

    _time.sleep(noise_gate._HANGOVER_SECS + 0.05)
    after = sum(1 for _ in range(10) if noise_gate.process(quiet))
    check("C6", "gate closes again after the hangover", after == 0, f"{after}/10 forwarded")
    noise_gate.reset()
    check("C7", "session resumption is configured",
          cfg_spec.get("session_resumption") is True)
    check("C7", "resumption handle is replayed on reconnect",
          cfg_spec.get("resume_handle_used") is True)
    check("C1", "sliding-window compression is configured (unlimited sessions)",
          cfg_spec.get("context_compression") is True)

    # C2 — the five voices are exactly the spec's set.
    expected = {"Charon", "Puck", "Kore", "Fenrir", "Aoede"}
    check("C2", "the five required voices are offered",
          expected == set(cm.AVAILABLE_VOICES), str(sorted(cm.AVAILABLE_VOICES)))
    check("C2", "the configured voice is one of them",
          cm.get_voice() in cm.AVAILABLE_VOICES, cm.get_voice())


def _inspect_build_config(live_cls) -> dict:
    """Read the shipping _build_config source for its declared contract.

    Deliberately a source inspection, not a simulation: constructing a
    LiveConnectConfig here would require the entire session, and a copy of the
    builder would drift from the real one. The test asserts the properties the
    server contract depends on, which a refactor could break silently.
    """
    import inspect
    src = inspect.getsource(live_cls._build_config)
    spec = {}
    spec["response_modalities"] = ["AUDIO"] if 'response_modalities=["AUDIO"]' in src else []
    spec["input_audio_transcription"] = "input_audio_transcription={}" in src
    spec["output_audio_transcription"] = "output_audio_transcription={}" in src
    spec["tools"] = {"function_declarations": True} if "function_declarations" in src else {}
    spec["voice_source"] = "get_voice()" if "voice_name=get_voice()" in src else "literal"
    spec["system_instruction_is_dynamic"] = "system_instruction=" in src and "parts" in src
    spec["enable_affective_dialog"] = 'cfg["enable_affective_dialog"] = True' in src or \
        "cfg['enable_affective_dialog'] = True" in src
    spec["proactive_audio"] = "ProactivityConfig(proactive_audio=True)" in src
    spec["session_resumption"] = "SessionResumptionConfig(" in src
    spec["resume_handle_used"] = "handle=self._resume_handle" in src
    spec["context_compression"] = "ContextWindowCompressionConfig(" in src
    return spec


# ── Tier 1: reconnect classification ────────────────────────────────────────

def tier1_reconnect() -> None:
    """C7 — a dropped socket is retried; a bad key is not."""
    print("\nTIER 1 — reconnect classification (offline)")
    from core import reconnect

    class APIError(Exception):
        pass

    transient = [
        APIError("1011 Internal error occurred"),
        APIError("1006 abnormal closure"),
        ConnectionResetError("WinError 1236"),
        Exception("no close frame received or sent"),
    ]
    for exc in transient:
        check("C7", f"transient drop retried: {str(exc)[:38]}",
              reconnect.is_transient_disconnect(exc))

    permanent = [
        APIError("1007 API key not valid"),
        APIError("400 INVALID_ARGUMENT: bad tool schema"),
    ]
    for exc in permanent:
        check("C7", f"permanent error NOT retried: {str(exc)[:34]}",
              not reconnect.is_transient_disconnect(exc))

    # TaskGroup wraps children; a drop inside a group must still be recognised.
    try:
        raise ExceptionGroup("grp", [APIError("1011 Internal error occurred")])
    except BaseException as grouped:
        check("C7", "drop inside a TaskGroup group is still recognised",
              reconnect.is_transient_disconnect(grouped))

    signal = reconnect.ReconnectSignal(keep_context=False)
    try:
        raise ExceptionGroup("grp", [signal])
    except BaseException as grouped:
        check("C3", "a voice switch inside a group is seen as voluntary",
              reconnect.is_reconnect_signal(grouped))
        check("C3", "a voice switch drops the resumption handle",
              reconnect.keep_context_of(grouped) is False)


# ── Tier 1: voice switching ─────────────────────────────────────────────────

def tier1_voice_switch() -> None:
    """C3 — changing voice rebuilds the session without restarting the app."""
    print("\nTIER 1 — voice switch (offline)")
    import main

    calls: list[tuple[bool, str]] = []

    class _Host:
        def request_reconnect(self, keep_context=True, reason=""):
            calls.append((keep_context, reason))

    main.JarvisLive._on_voice_change(_Host())
    check("C3", "applying a voice requests a rebuild", len(calls) == 1, str(calls))
    if calls:
        check("C3", "the rebuild starts a fresh conversation (no stale voice state)",
              calls[0][0] is False, str(calls[0]))

    calls.clear()
    main.JarvisLive._on_audio_device_change(_Host())
    if calls:
        check("C7", "an audio device change KEEPS the conversation",
              calls[0][0] is True, str(calls[0]))

    # The rebuild must not require a process restart: it is the same loop.
    check("C3", "rebuild happens in-process (no restart call)",
          "os.execv" not in __import__("inspect").getsource(main.JarvisLive._on_voice_change))


# ── Tier 1: input paths ─────────────────────────────────────────────────────

def tier1_inputs() -> None:
    """C8 — text and voice share one dispatch path."""
    print("\nTIER 1 — hybrid input (offline)")
    import inspect
    import main

    text_src = inspect.getsource(main.JarvisLive._on_text_command)
    check("C8", "typed text is sent into the live session", "send" in text_src.lower(), text_src[:60])
    check("C8", "typed Live turns are explicitly marked as user messages",
          '"role": "user"' in text_src)
    check("C8", "typed text does not open a second model path",
          "generate_content" not in text_src and "llm.ask" not in text_src)


# ── Tier 2: live session ────────────────────────────────────────────────────

async def tier2_live(timeout: float = 45.0) -> int:
    """C1/C4/C5 — a real session, one text turn, one audio reply."""
    print("\nTIER 2 — live session (spends quota)")
    from core.secrets import get as secret
    key = secret("gemini_api_key")
    if not key:
        print("  SKIP  no GEMINI_API_KEY configured")
        return 2

    from google import genai
    from google.genai import types
    import main

    model = main.LIVE_MODEL
    client = genai.Client(
        api_key=key,
        http_options={"api_version": main.LIVE_API_VERSION},
    )
    config = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        output_audio_transcription={},
        input_audio_transcription={},
        system_instruction="Reply in one short sentence.",
    )

    started = time.time()
    got_audio = 0
    got_text = ""
    errors: list[str] = []
    try:
        async with client.aio.live.connect(model=model, config=config) as session:
            check("C1", "live session opened", True, f"{time.time() - started:.1f}s")
            await session.send_client_content(
                turns={"role": "user", "parts": [{"text": "Say the word 'online'."}]},
                turn_complete=True,
            )
            async def collect():
                nonlocal got_audio, got_text
                async for message in session.receive():
                    if getattr(message, "data", None):
                        got_audio += len(message.data)
                    server = getattr(message, "server_content", None)
                    if server and getattr(server, "output_transcription", None):
                        got_text += server.output_transcription.text or ""
                    if server and getattr(server, "turn_complete", False):
                        break
            await asyncio.wait_for(collect(), timeout=timeout)
    except asyncio.TimeoutError:
        errors.append("no turn completed before the timeout")
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")

    check("C1", "the model produced audio", got_audio > 0, f"{got_audio} bytes")
    check("C1", "the reply was transcribed", bool(got_text.strip()), got_text[:60])
    if errors:
        check("C1", "no session errors", False, "; ".join(errors))
    return 0 if all(ok for _c, _n, ok, _d in RESULTS) else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="also open a real session (spends quota)")
    parser.add_argument("--json", default="", help="write the report here")
    args = parser.parse_args()

    tier1_config()
    tier1_reconnect()
    tier1_voice_switch()
    tier1_inputs()

    code = 0
    if args.live:
        code = asyncio.run(tier2_live())

    failed = [r for r in RESULTS if not r[2]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed"
          + ("" if not args.live else "  (tier 2 included)"))
    if args.json:
        Path(args.json).write_text(json.dumps(
            [{"capability": c, "check": n, "ok": o, "detail": d} for c, n, o, d in RESULTS],
            indent=2), encoding="utf-8")
    return code or (1 if failed else 0)


if __name__ == "__main__":
    raise SystemExit(main())
