"""
identify_component.py — JARVIS looks at an electronic component and identifies it.

Design rule (the reason this file exists separately from screen_process):
    identification is READ-ONLY and advisory. It never invents pinouts, never
    states voltages/currents that are not backed by a datasheet-verified source,
    and refuses to answer below a confidence floor.

This action reuses the project's existing camera stack (`_capture_camera`) and
the same Gemini Live vision session that `screen_processor.py` already uses — so
image input works with no new API surface. A single frame is captured and sent
to the vision model with a strict JSON-response instruction; the model's reply is
parsed, confidence-gated, and (optionally) cross-checked against a local
datasheet index before anything is stored or returned.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

# Reuse the project's proven frame-capture path. It already auto-detects the
# camera index, picks the right backend per OS, and compresses to JPEG.
from actions.screen_processor import _capture_camera


# Below this, we say "I'm not sure" instead of naming the part. Matches the
# 0.8 floor specified in the feature design.
_CONFIDENCE_FLOOR = 0.80

# Directory of locally-cached, human-curated datasheets. Anything JARVIS can
# read a verified pinout from lives here as a small JSON file. This is the ONLY
# source of truth for pin/voltage claims — the vision model is never trusted for
# electrical facts.
_BASE = Path(__file__).resolve().parent.parent
_DATASHEET_DIR = _BASE / "data" / "datasheets"

_REJECTION = (
    "I can see something, but I cannot identify it with confidence. "
    "Please show me the markings or the part number, or move it closer to the camera."
)

# The model is instructed to answer ONLY with this JSON shape. Low temperature +
# explicit schema beats free-form prose when the output drives control flow.
_IDENTIFY_PROMPT = (
    "You are an electronics identification engine. Look at the component in this "
    "image and answer with STRICT JSON only — no prose, no markdown fences.\n"
    "Schema:\n"
    "{\n"
    '  "identified": true|false,\n'
    '  "name": "human-readable part name, e.g. ESP32-WROOM-32 or 220 ohm resistor",\n'
    '  "category": "resistor|capacitor|diode|led|transistor|ic|module|connector|other",\n'
    '  "markings": "any text/color bands/codes you can actually read on the part",\n'
    '  "confidence": 0.0-1.0,\n'
    '  "notes": "one short sentence of visual evidence"\n'
    "}\n"
    "If you cannot identify it, set identified=false and confidence below 0.5. "
    "Do NOT guess a part number. Do NOT state voltages, currents, or pin functions — "
    "that is not your job here."
)


def _extract_json(text: str) -> Optional[dict]:
    """Pull the first JSON object out of a possibly-chatty model reply."""
    if not text:
        return None
    # Strip markdown fences if the model added them despite instructions.
    cleaned = re.sub(r"```(?:json)?", "", text).strip().strip("`").strip()
    try:
        return json.loads(cleaned)
    except Exception:
        pass
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except Exception:
            return None
    return None


def _load_datasheet(name: str) -> Optional[dict]:
    """Look up a verified datasheet entry for an identified part.

    Returns None when we have no verified entry — which is the correct, safe
    answer. Never fabricate a pinout to fill this gap.
    """
    if not name:
        return None
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    path = _DATASHEET_DIR / f"{slug}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("pins"):
            return data
    except Exception as e:
        print(f"[identify_component] datasheet parse failed for {name}: {e}")
    return None


def _store_inventory(part_name: str, confidence: float, session_memory=None) -> None:
    """Record the identification in long-term memory so JARVIS builds an inventory."""
    if not part_name:
        return
    try:
        from memory.memory_manager import load_memory, save_memory
        memory = load_memory()
        inv = memory.setdefault("projects", {})
        key = "component_inventory"
        entry = inv.get(key, {"value": {}})
        value = entry.get("value")
        if not isinstance(value, dict):
            value = {}
        value[part_name] = value.get(part_name, 0) + 1
        inv[key] = {"value": value}
        save_memory(memory)
    except Exception as e:
        print(f"[identify_component] inventory store skipped: {e}")

    if session_memory and hasattr(session_memory, "set_last_search"):
        try:
            session_memory.set_last_search(
                query=f"identify {part_name}",
                response=f"Identified {part_name} (confidence {confidence:.2f})",
            )
        except Exception:
            pass


def _run_vision(image_bytes: bytes, mime_type: str, prompt: str) -> Optional[str]:
    """One-shot image→text call through the project's Gemini client.

    Uses a non-live generate_content call so this action is independent of the
    streaming audio session lifecycle — identification should not require the
    voice pipeline to be mid-turn.
    """
    try:
        import configparser  # noqa: F401  (kept import-light; config read below)
    except Exception:
        pass

    try:
        from google import genai
        import json as _json

        cfg_path = _BASE / "config" / "api_keys.json"
        key = (_json.loads(cfg_path.read_text(encoding="utf-8")).get("gemini_api_key") or "").strip()
        if not key:
            print("[identify_component] no gemini_api_key configured")
            return None

        client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                {"inline_data": {"mime_type": mime_type, "data": image_bytes}},
                prompt,
            ],
            config={
                "temperature": 0.1,
                "response_mime_type": "application/json",
            },
        )
        return getattr(resp, "text", None)
    except Exception as e:
        print(f"[identify_component] vision call failed: {e}")
        return None


def _show_still_and_report(player, image_bytes, title: str, report: str) -> None:
    # Keep the captured photo on screen AND surface the report in the content
    # panel, then hand back to the normal chat UI.
    #
    # The camera preview (cameraView) and the content panel (brief) are separate
    # DOM elements, so this is a two-step hand-off: first pin the still frame and
    # open the panel with the report, then - after the visitor has had a moment
    # to read it - close the camera view. Closing the view is 'back to normal' in
    # this UI; there is no separate chat-mode flag (see ui.py:
    # stop_camera_stream marshals a signal that tears down the live view).
    if not player:
        return
    # 1. Pin the captured frame so the photo is visible even though the live
    #    stream is about to stop.
    if image_bytes and hasattr(player, "show_camera_frame"):
        try:
            player.show_camera_frame(image_bytes)
        except Exception as e:
            print(f"[identify_component] frame display skipped: {e}")

    # 2. Open the content panel with the report - this persists after the camera
    #    view closes, so the answer stays readable in the normal UI. The panel is
    #    opened FIRST: pySetContent clears any previous image, so the photo must
    #    be set after it or it would be wiped immediately.
    if hasattr(player, "show_content"):
        try:
            player.show_content(title, report)
        except Exception as e:
            print(f"[identify_component] report display skipped: {e}")

    # 3. Put the captured photo INTO the panel so it survives the camera view
    #    closing - this is what keeps the image on screen after returning to the
    #    normal UI.
    if image_bytes and hasattr(player, "show_brief_image"):
        try:
            player.show_brief_image(image_bytes)
        except Exception as e:
            print(f"[identify_component] panel image skipped: {e}")

def _return_to_chat(player) -> None:
    # Close the camera view so the HUD returns to normal chat. Best-effort: a UI
    # that is mid-teardown must never turn a finished identification into an
    # error.
    #
    # This is deliberately synchronous. The captured still and the report were
    # already pushed (step 1/2 above); the still lives in the camera view, which
    # closing tears down - but the REPORT lives in the content panel, which
    # persists. Deferring the close on a timer thread would race the GUI and the
    # test suite for no benefit: the report is what the user keeps.
    if not player or not hasattr(player, "stop_camera_stream"):
        return
    try:
        player.stop_camera_stream()
    except Exception as e:
        print(f"[identify_component] UI reset skipped: {e}")


def identify_component(
    parameters=None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    # The HUD is returned to its normal chat state on EVERY exit path (success,
    # refusal, camera failure, or an unexpected exception). This action is called
    # from the voice pipeline, so it must never raise into it: an unexpected
    # error becomes a graceful spoken line, and the UI still resets.
    try:
        return _identify_component_inner(parameters, player, session_memory)
    except Exception as e:
        print(f"[identify_component] unexpected error: {e}")
        return "Something went wrong while identifying the component. I am back to normal."
    finally:
        _return_to_chat(player)


def _identify_component_inner(
    parameters,
    player,
    session_memory,
) -> str:
    """Capture a webcam frame, identify the component, and return a safe answer.

    parameters:
        question (str, optional): what the user actually asked, for context.

    Returns a spoken-friendly string. Never raises for expected failure modes.
    """
    params = parameters or {}

    if player:
        try:
            player.write_log("[identify_component] capturing...")
        except Exception:
            pass

    # 1. Capture — reuses the exact camera path screen_processor.py uses.
    # The try is deliberately narrow: only the capture itself may fail the
    # action. A console that cannot render an emoji (Windows cp1252) must not
    # turn a successful capture into an error, so logging stays outside it.
    try:
        image_bytes, mime_type = _capture_camera()
    except Exception as e:
        print(f"[identify_component] capture failed: {e}")
        return "I could not access the camera to identify the component."
    print(f"[identify_component] frame: {len(image_bytes):,} bytes")

    # Show the frame in the HUD camera panel while we work.
    if player and hasattr(player, "show_camera_frame"):
        try:
            player.show_camera_frame(image_bytes)
        except Exception:
            pass

    # 2. Identify with the vision model, expecting strict JSON.
    raw = _run_vision(image_bytes, mime_type, _IDENTIFY_PROMPT)
    parsed = _extract_json(raw) if raw else None

    if not parsed or not parsed.get("identified"):
        _show_still_and_report(player, image_bytes, "Component", _REJECTION)
        return _REJECTION

    try:
        confidence = float(parsed.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0

    name     = (parsed.get("name") or "").strip()
    category = (parsed.get("category") or "").strip()
    markings = (parsed.get("markings") or "").strip()

    # 3. Confidence gate — refuse to name a part we are not sure about.
    if confidence < _CONFIDENCE_FLOOR or not name:
        seen = f" I can read the markings: {markings}." if markings else ""
        low = (
            f"I think this might be a {name or 'unknown part'}, but I am only "
            f"{confidence * 100:.0f}% confident, so I will not assert it.{seen} "
            "Can you show me the markings more clearly?"
        )
        report = (
            f"Possible part : {name or 'unknown'}\n"
            f"Confidence   : {confidence * 100:.0f}%  (below {_CONFIDENCE_FLOOR * 100:.0f}% floor)\n"
            f"Markings     : {markings or 'not readable'}\n"
            "Result       : NOT ASSERTED - no pinout or voltage given."
        )
        _show_still_and_report(player, image_bytes, "Component (uncertain)", report)
        return low

    # 4. Datasheet lookup — the only source allowed to make pin/voltage claims.
    datasheet = _load_datasheet(name)

    # 5. Record for the inventory.
    _store_inventory(name, confidence, session_memory=session_memory)

    # 6. Compose the answer. Notice: NO pinout, NO voltage, unless the datasheet
    #    lookup returned a verified entry.
    lines = [f"This looks like a {name}"]
    if category and category != "other":
        lines[0] += f" ({category})"
    lines[0] += f". Confidence {confidence * 100:.0f}%."
    if markings:
        lines.append(f"Markings I can read: {markings}.")

    if datasheet:
        lines.append(
            f"I have a verified datasheet entry for it ({datasheet.get('source', 'local index')}), "
            "so I can give you its pinout and wiring if you ask."
        )
    else:
        lines.append(
            "I do not have a verified datasheet for it, so I will not guess its "
            "pinout or voltages — I can look one up if you want."
        )

    answer = " ".join(lines)
    report = (
        f"Part         : {name}\n"
        f"Category     : {category or 'unknown'}\n"
        f"Confidence   : {confidence * 100:.0f}%\n"
        f"Markings     : {markings or 'none read'}\n"
        f"Datasheet    : "
        + (datasheet.get("source", "local index") if datasheet
           else "NOT on file - no pinout or voltage will be given")
    )
    _show_still_and_report(player, image_bytes, f"Identified: {name}", report)
    try:
        print(f"[identify_component] OK: {answer}")
    except UnicodeEncodeError:
        # Windows console with a non-UTF8 codepage — never let logging fail the action.
        print(f"[identify_component] OK: {answer.encode('ascii', 'replace').decode('ascii')}")
    if player:
        try:
            player.write_log(f"Jarvis: {answer}")
        except Exception:
            pass
    return answer


if __name__ == "__main__":
    print("[TEST] identify_component.py")
    print(identify_component({"question": "what is this?"}))
