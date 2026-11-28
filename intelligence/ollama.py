"""Small, native-Ollama adapter for discovery, testing and streaming chat."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Iterable


def normalise_url(url: str) -> str:
    return str(url or "http://127.0.0.1:11434").strip().rstrip("/")


def tags(base_url: str) -> dict:
    """Return Ollama's real /api/tags response plus a readable status."""
    url = normalise_url(base_url) + "/api/tags"
    started = time.perf_counter()
    try:
        request = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(request, timeout=5.0) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        return {
            "ok": False,
            "error": f"Ollama is offline or unreachable: {exc.reason}",
            "models": [],
            "latency_s": round(time.perf_counter() - started, 3),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"Ollama connection failed: {type(exc).__name__}: {exc}",
            "models": [],
            "latency_s": round(time.perf_counter() - started, 3),
        }

    models = []
    for item in payload.get("models", []) if isinstance(payload, dict) else []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        details = item.get("details") or {}
        models.append({
            "name": str(item["name"]),
            "size": int(item.get("size") or 0),
            "modified_at": str(item.get("modified_at") or ""),
            "parameter_size": str(details.get("parameter_size") or ""),
            "quantization": str(details.get("quantization_level") or ""),
            "family": str(details.get("family") or ""),
            "capabilities": list(item.get("capabilities") or []),
            "context_length": int(details.get("context_length") or 0),
        })
    return {
        "ok": True,
        "error": "",
        "models": models,
        "latency_s": round(time.perf_counter() - started, 3),
    }


def test_chat(base_url: str, model: str) -> dict:
    """Send one small real message and return the model's answer."""
    url = normalise_url(base_url) + "/api/chat"
    body = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with exactly: JARVIS OLLAMA OK"}],
        "stream": False,
        "think": False,
        "options": {"temperature": 0.0, "num_predict": 16},
    }
    started = time.perf_counter()
    try:
        data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(request, timeout=30.0) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return {"ok": False, "error": f"HTTP {exc.code}: {raw[:300]}",
                "latency_s": round(time.perf_counter() - started, 3)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "latency_s": round(time.perf_counter() - started, 3)}

    reply = str((payload.get("message") or {}).get("content") or "").strip()
    if not reply:
        return {"ok": False, "error": "Ollama returned an empty answer",
                "latency_s": round(time.perf_counter() - started, 3)}
    return {"ok": True, "reply": reply,
            "latency_s": round(time.perf_counter() - started, 3),
            "prompt_tokens": int(payload.get("prompt_eval_count") or 0),
            "completion_tokens": int(payload.get("eval_count") or 0)}


def stream_chat(base_url: str, model: str, messages: Iterable[dict],
                on_token: Callable[[str], None],
                stop_event: threading.Event | None = None,
                system: str = "", temperature: float = 0.2,
                max_tokens: int = 1024, timeout: float = 120.0) -> dict:
    """Stream native Ollama NDJSON and optionally stop between chunks."""
    all_messages = []
    if system:
        all_messages.append({"role": "system", "content": system})
    all_messages.extend(
        {"role": str(m.get("role") or "user"), "content": str(m.get("content") or "")}
        for m in messages
    )
    body = {
        "model": model,
        "messages": all_messages,
        "stream": True,
        "think": False,
        "options": {"temperature": temperature, "num_predict": max_tokens},
    }
    started = time.perf_counter()
    response = None
    finished = threading.Event()
    try:
        data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            normalise_url(base_url) + "/api/chat",
            data=data, headers={"Content-Type": "application/json"}, method="POST",
        )
        response = urllib.request.urlopen(request, timeout=max(1.0, float(timeout)))
        if stop_event is not None:
            def close_on_cancel():
                while not finished.wait(0.1):
                    if stop_event.is_set():
                        try:
                            response.close()
                        except Exception:
                            pass
                        return
            threading.Thread(target=close_on_cancel, daemon=True,
                             name="ollama-stream-cancel").start()
        text = []
        for raw in response:
            if stop_event and stop_event.is_set():
                break
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            chunk = json.loads(line)
            token = str((chunk.get("message") or {}).get("content") or "")
            if token:
                text.append(token)
                on_token(token)
            if chunk.get("done"):
                return {
                    "ok": True,
                    "reply": "".join(text).strip(),
                    "latency_s": round(time.perf_counter() - started, 3),
                    "prompt_tokens": int(chunk.get("prompt_eval_count") or 0),
                    "completion_tokens": int(chunk.get("eval_count") or 0),
                }
        return {"ok": True, "reply": "".join(text).strip(),
                "latency_s": round(time.perf_counter() - started, 3),
                "stopped": bool(stop_event and stop_event.is_set())}
    except Exception as exc:
        if stop_event and stop_event.is_set():
            return {"ok": True, "reply": "", "stopped": True,
                    "latency_s": round(time.perf_counter() - started, 3)}
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "latency_s": round(time.perf_counter() - started, 3)}
    finally:
        finished.set()
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
