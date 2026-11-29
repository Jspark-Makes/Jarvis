"""
core/audio_pipeline.py — the four coroutines that move audio in and out.

WHY THIS FILE EXISTS
    These four methods — the realtime sender, the microphone listener, the
    response receiver and the speaker player — are one cohesive unit: they share
    the two asyncio queues and the sample-rate constants, and nothing else in
    the app calls them. They were ~390 lines inside main.py, which is the bulk
    of what pushed that file past the project's own HUGE_FILE_LINES self-check.

HOW THE SPLIT WORKS
    Each function takes the live JarvisLive session as `host`, exactly the way
    the old methods used `self`. The body is a verbatim move: `self.` became
    `host.` and the four `_name(self)` signatures became `name(host)`. Nothing
    was reordered or rewritten, so the audio behaviour — including the noise
    gate ordering, the wake-word gate and the interrupt slicing — is unchanged.

WHY THIS MODULE CANNOT IMPORT main.py
    main.py imports this module, so importing back would be a cycle. The sample
    rates and the device list therefore arrive as arguments to configure()
    rather than being read from main.py's globals, and everything else the
    functions need is reached through `host`.
"""
from __future__ import annotations

import asyncio
import re
import time
import traceback
from datetime import datetime

import numpy as np
import sounddevice as sd

from core import audio_devices
from core import noise_gate
from core import wake_word
from core.reconnect import is_transient_disconnect as _is_transient_disconnect
from memory.config_manager import (
    get_input_device, get_output_device,
    get_noise_gate_enabled, get_noise_gate_level,
)

# Cleaned exactly as main.py's transcript handling does. This was a module-level
# helper in main.py rather than a method, so the extraction's `self. -> host.`
# pass did not carry it and receive_audio() raised NameError on the first
# transcript. Duplicated rather than imported: main.py imports this module, so
# importing back would be a cycle.
_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)


def _clean_transcript(text: str) -> str:
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()


def _island_is_active(ui) -> bool:
    """True when the floating island is the surface the user is talking to.

    The island reports its own visibility through `api.floating_state`, which
    NexusWindow._island_vis keeps in sync. When it is up, speaking must NOT
    raise the full window: the user chose the compact UI, and having the HUD
    thrown over the screen mid-sentence defeats it.

    Fails OPEN (returns False) on any doubt, so a UI that does not expose the
    flag keeps the old behaviour rather than silently losing the raise.
    """
    try:
        # NexusUI keeps the API on the WINDOW (ui._win.api); older facades put it
        # on the UI itself. Check both, then fall back to the island's own flag.
        for owner in (getattr(ui, "_win", None), ui):
            api = getattr(owner, "api", None) if owner is not None else None
            state = getattr(api, "floating_state", None)
            if isinstance(state, dict):
                return bool(state.get("on"))
        floating = getattr(ui, "_floating", None) or \
            getattr(getattr(ui, "_win", None), "_floating", None)
        return bool(getattr(floating, "visible", False))
    except Exception:
        return False

# Filled in by configure() from main.py's own constants, so the two can never
# drift apart — the same pattern core/audio_devices.py already uses.
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024


def configure(channels: int, send_rate: int, receive_rate: int, chunk: int) -> None:
    """Adopt main.py's stream constants. Called once at startup."""
    global CHANNELS, SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE, CHUNK_SIZE
    CHANNELS            = int(channels)
    SEND_SAMPLE_RATE    = int(send_rate)
    RECEIVE_SAMPLE_RATE = int(receive_rate)
    CHUNK_SIZE          = int(chunk)
    audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)


def _pcm_level(samples) -> float:
    """0..1 RMS level of an int16 frame, for the HUD waveform.

    Duplicated from main.py rather than imported: main.py imports this module,
    so importing back would be a cycle. It is eight lines and depends on
    nothing but numpy.
    """
    try:
        arr = np.frombuffer(samples, dtype=np.int16).astype(np.float32)
        if arr.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(arr * arr)))
        return min(1.0, rms / 32768.0 * 4.0)
    except Exception:
        return 0.0
async def send_realtime(host):
    while True:
        msg = await host.out_queue.get()
        await host.session.send_realtime_input(audio=msg)


def _feed_hud(host, indata) -> None:
    """Push the current mic level to the HUD waveform. Purely cosmetic — any
    failure here must never disturb the mic."""
    try:
        host.ui.set_audio_level(_pcm_level(indata))
    except Exception:
        pass


def _local_gates(indata) -> bool:
    """Apply the local frame filters in order. Returns True if the frame is
    gated (drop it) and False if it should continue down the pipeline.

    Both gates run LOCALLY: a frame that a gate rejects never reaches the
    network, but the HUD waveform is still fed so the mic visibly works even
    while the room is being filtered out. A gate failure must never silence
    the mic entirely, so every gate error is swallowed here.
    """
    for enabled, process in (
        # 🎙️ Background-noise suppression: a frame the learned noise floor says
        # is not speech (fan, fridge, traffic, TV murmur) is dropped here.
        (noise_gate.is_enabled, noise_gate.process),
        # 17 — wake-word gate: while it is on, the frame is inspected LOCALLY
        # first; only after the phrase is detected (or the gate is already
        # open) does anything reach the network. Nothing else about the
        # pipeline changes — this is a filter, not a second audio path.
        (wake_word.is_enabled, None),
    ):
        try:
            if not enabled():
                continue
            if process is not None:
                if not process(indata.tobytes(), SEND_SAMPLE_RATE):
                    return True
                continue
            if not wake_word.is_open():
                wake_word.detect(indata.tobytes(), SEND_SAMPLE_RATE)
            if not wake_word.is_open():
                return True
        except Exception:
            pass   # a gate failure must never silence the mic entirely
    return False


async def listen_audio(host):
    print("[JARVIS] 🎤 Mic started")
    loop = asyncio.get_event_loop()

    # 🎙️ Background-noise suppression — read the saved settings at session
    # start so a change made while the app was closed is honoured. The gate
    # is re-calibrated here because this is a fresh microphone session and
    # the previous noise floor belongs to whatever happened before.
    try:
        noise_gate.configure(
            enabled=get_noise_gate_enabled(),
            aggressiveness=get_noise_gate_level(),
        )
        noise_gate.reset()
    except Exception as _e:
        print(f"[JARVIS] ⚠️  Noise gate config: {_e}")

    def callback(indata, frames, time_info, status):
        with host._speaking_lock:
            jarvis_speaking = host._is_speaking
        # 🎙️ Local gates first: a frame the noise gate or the wake-word gate
        # rejects is dropped here and never reaches the network, the wake
        # gate, or the model. The HUD waveform is still fed inside the gate
        # helper so the mic visibly works even while the room is filtered out.
        if _local_gates(indata):
            _feed_hud(host, indata)
            return
        if not jarvis_speaking and not host.ui.muted and not host._phone_active:
            data = indata.tobytes()
            try:
                # FIX: the sounddevice callback can outlive the asyncio loop during shutdown.
                def _queue_audio(item):
                    # FIX: a slow network must not turn a bounded audio queue into an event-loop error.
                    try:
                        host.out_queue.put_nowait(item)
                    except (asyncio.QueueFull, AttributeError):
                        pass

                loop.call_soon_threadsafe(
                    _queue_audio,
                    {
                        "data": data,
                        "mime_type": f"audio/pcm;rate={SEND_SAMPLE_RATE}",
                    }
                )
            except RuntimeError:
                # FIX: ignore late audio callbacks after the session loop closes.
                return
            _feed_hud(host, indata)

    try:
        def _open_mic(dev):
            options = dict(
                samplerate=SEND_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                # Smaller blocks reduce perceived response latency while
                # never_drop_input prevents slow model/network turns from
                # silently discarding microphone frames.
                blocksize=512,
                device=dev,
                callback=callback,
            )
            try:
                return sd.InputStream(
                    **options, latency="low", never_drop_input=True
                )
            except (TypeError, sd.PortAudioError):
                # Some Windows PortAudio hosts reject optional stream flags
                # with PaErrorCode -9995 (Invalid flag). Retry the same
                # device with the portable base stream configuration.
                return sd.InputStream(**options)

        # Which microphone. resolve() returns None for "system default" and
        # for a saved device that is no longer present — so a headset
        # unplugged since the last run falls back to the built-in mic
        # instead of raising on startup and taking the session with it.
        _mic_name = get_input_device()
        _mic_dev  = audio_devices.resolve(_mic_name, "input")
        if _mic_dev is not None:
            print(f"[JARVIS] 🎤 Input device: {_mic_name}")
        else:
            # device=None is NOT a safe fallback on Windows. When the OS has
            # no default recording device, sounddevice's default input index
            # is -1 and opening the stream raises PortAudioError "Error
            # querying device -1" — the whole session dies and the only
            # symptom is "JARVIS can't hear me". So before accepting
            # None, find a microphone that provably delivers audio at our
            # rate and open that instead.
            _auto = audio_devices.first_working("input")
            if _auto is not None:
                _mic_dev = _auto
                host.ui.write_log(
                    "SYS: No system-default microphone — auto-selected one "
                    "that works. Set it in Settings to make this permanent."
                )
        try:
            _mic_stream = _open_mic(_mic_dev)
        except Exception as _e:
            # A device the picker listed but the driver will not open right
            # now — exclusive mode, a webcam already in use, a virtual mic
            # whose source went away. Chosen hardware failing must never
            # mean the assistant cannot hear at all.
            if _mic_dev is None:
                raise
            print(f"[JARVIS] ⚠️  Mic '{_mic_name}' failed: {_e} — using default")
            host.ui.write_log(
                f"SYS: Microphone '{_mic_name}' unavailable — using system default."
            )
            # The saved device failed too, so try the auto-detected one
            # before giving up on the system default, which is what just
            # proved unopenable in the first place.
            _mic_dev = audio_devices.first_working("input")
            _mic_stream = _open_mic(_mic_dev)

        with _mic_stream:
            print("[JARVIS] 🎤 Mic stream open")
            while True:
                await asyncio.sleep(0.1)
    except Exception as e:
        print(f"[JARVIS] ❌ Mic: {e}")
        raise

async def receive_audio(host):
    print("[JARVIS] 👂 Recv started")
    out_buf, in_buf = [], []
    turn_had_audio = False

    try:
        while True:
            async for response in host.session.receive():

                # ── Session resumption ───────────────────────────────────
                # The server sends this periodically. `resumable` goes false
                # while a turn is mid-flight — replaying a handle from that
                # moment is what the flag exists to prevent — so only
                # resumable handles are kept. This is three lines and it is
                # the entire fix for "every reconnect forgets everything".
                _sru = getattr(response, "session_resumption_update", None)
                if _sru is not None:
                    if getattr(_sru, "resumable", False) and getattr(_sru, "new_handle", None):
                        if host._resume_handle is None:
                            print("[JARVIS] 🔗 Session resumption armed")
                        host._resume_handle = _sru.new_handle
                        host._resume_update_received = True

                if response.data:
                    turn_had_audio = True
                    if host._interrupted:
                        pass  # discard: interrupted
                    else:
                        if host._turn_done_event and host._turn_done_event.is_set():
                            host._turn_done_event.clear()
                        # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                        # (24000 Hz × 2 bytes/sample × 0.05 s = 2400 bytes per slice)
                        _audio_data = response.data
                        _SLICE = 2400
                        for _i in range(0, len(_audio_data), _SLICE):
                            host.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])

                if response.server_content:
                    sc = response.server_content

                    if sc.output_transcription and sc.output_transcription.text:
                        txt = _clean_transcript(sc.output_transcription.text)
                        if txt and txt != (out_buf[-1] if out_buf else ""):
                            out_buf.append(txt)

                    if sc.input_transcription and sc.input_transcription.text:
                        txt = _clean_transcript(sc.input_transcription.text)
                        if txt:
                            in_buf.append(txt)
                            host._last_user_speech = time.monotonic()
                            # "Jarvis" brings the HUD up: the first transcript of
                            # an utterance raises the window so the panel the
                            # user asks for next is already visible. The latch
                            # resets on turn_complete so every new utterance
                            # re-raises — but one utterance's chunks don't.
                            #
                            # EXCEPT when the floating island is the surface in
                            # use. Someone talking to the pill does not want the
                            # full window thrown over their screen mid-sentence;
                            # that is the whole point of the compact UI. The
                            # island reports its own visibility through
                            # api.floating_state, so this is a real check rather
                            # than a guess.
                            if not getattr(host, "_speech_raise_done", False):
                                host._speech_raise_done = True
                                ui = getattr(host, "ui", None)
                                if (ui is not None and hasattr(ui, "bring_to_front")
                                        and not _island_is_active(ui)):
                                    import threading as _th
                                    _th.Thread(target=ui.bring_to_front, daemon=True).start()
                            # Let the mind know the user is talking, so its
                            # unprompted speech holds back instead of landing
                            # mid-question (see core/mind/self_initiate.py).
                            try:
                                if host._mind is not None:
                                    host._mind.note_user_speech()
                            except Exception:
                                pass

                    if sc.turn_complete:
                        if host._turn_done_event:
                            host._turn_done_event.set()
                        # Re-arm the "speech raises the HUD" latch: the next
                        # utterance should bring the window up again, even if
                        # this one was answered while the HUD was hidden.
                        host._speech_raise_done = False

                        # If this turn_complete ends an interrupted response, clear the
                        # flag and skip all further processing for that turn.
                        if host._interrupted:
                            host._interrupted = False
                            in_buf  = []
                            out_buf = []
                            turn_had_audio = False
                            continue

                        full_in = " ".join(in_buf).strip()
                        if full_in:
                            host.ui.write_log(f"You: {full_in}")
                            host._session_log.append(f"User: {full_in}")
                            if host._dashboard:
                                asyncio.create_task(host._dashboard.broadcast({
                                    "type": "log", "speaker": "user",
                                    "text": full_in,
                                    "ts": datetime.now().isoformat(),
                                }))
                        in_buf = []

                        full_out = " ".join(out_buf).strip()
                        if full_out:
                            host.ui.write_log(f"{host._asst_name}: {full_out}")
                            host._session_log.append(f"{host._asst_name}: {full_out}")
                            if host._dashboard:
                                asyncio.create_task(host._dashboard.broadcast({
                                    "type": "log", "speaker": "jarvis",
                                    "text": full_out,
                                    "ts": datetime.now().isoformat(),
                                }))
                        out_buf = []

                        # Realtime can accept the microphone turn but occasionally
                        # finish without audio/text (quota, transient provider error).
                        # Never leave a recognized utterance with no acknowledgement.
                        if full_in and not full_out and not turn_had_audio \
                                and not host._pending_vision:
                            if not host._try_local_fallback(full_in):
                                host.ui.write_log(
                                    "ERR: I heard you, but the AI returned no reply. "
                                    "Check the provider connection and try again."
                                )
                                host._speak_local(
                                    "I heard you, but could not get a reply. "
                                    "Please check my AI connection."
                                )
                        elif full_out and not turn_had_audio:
                            # Text arrived, but the configured realtime voice did not.
                            host._speak_local(full_out)
                        turn_had_audio = False

                        # Vision injection: model finished tool-response turn → now send the image
                        if host._pending_vision and host.session:
                            import base64 as _b64
                            img_b, mime_t, question, angle = host._pending_vision
                            host._pending_vision = None
                            b64 = _b64.b64encode(img_b).decode("ascii")
                            print(f"[Vision] 📤 {len(img_b):,} bytes (angle={angle}) → main session")
                            await host.session.send_client_content(
                                turns={"role": "user", "parts": [
                                    {"inline_data": {"mime_type": mime_t, "data": b64}},
                                    {"text": question},
                                ]},
                                turn_complete=True,
                            )
                            # Mark next turn_complete behaviour depending on angle
                            if host._vision_cam_active:
                                # Camera: keep busy until JARVIS finishes speaking the answer
                                host._vision_cam_active    = False
                                host._vision_close_pending = True
                            else:
                                # Screen: the screenshot is now shown in the panel
                                # (see the screen branch above), so it must be hidden
                                # again after the answer just as the camera is.
                                # Still release the busy flag immediately — there is
                                # no live device held open, only a static image.
                                host._vision_busy          = False
                                host._vision_close_pending = True
                        elif host._vision_close_pending:
                            # This turn_complete IS the vision answer — close camera + release busy flag
                            host._vision_close_pending = False
                            host._vision_busy = False
                            async def _cam_close():
                                # A screenshot is a still image the user wants to
                                # look at, so it is held longer than the camera
                                # feed; the camera panel closes faster because the
                                # live device is the more intrusive of the two.
                                await asyncio.sleep(6.0 if host._vision_hold_is_screen else 2.0)
                                host.ui.stop_camera_stream()
                            asyncio.create_task(_cam_close())

                if response.tool_call:
                    fn_responses = []
                    for fc in response.tool_call.function_calls:
                        print(f"[JARVIS] 📞 {fc.name}")
                        fr = await host._execute_tool(fc)
                        fn_responses.append(fr)
                    await host.session.send_tool_response(
                        function_responses=fn_responses
                    )
    except Exception as e:
        # A provider can drop the live stream after recognizing the user but
        # before it sends turn_complete. Preserve that transcript and give a
        # clear spoken fallback instead of losing the whole utterance during
        # reconnect. This path is only used when we actually captured speech.
        interrupted_input = " ".join(in_buf).strip()
        if interrupted_input and not host._pending_vision:
            host.ui.write_log(
                "SYS: AI stream ended before replying; trying the offline model."
            )
            if not host._try_local_fallback(interrupted_input):
                host._speak_local(
                    "I heard you, but my AI connection ended before I could answer. "
                    "Please try again in a moment."
                )
        # A dropped Live session is normal and the loop reconnects on its own.
        # Dumping a Traceback plus the TaskGroup's ExceptionGroup for every
        # drop buries the lines that do matter under an identical 40-line wall.
        print(f"[JARVIS] ❌ Recv: {e}")
        if not _is_transient_disconnect(e):
            traceback.print_exc()
        raise

async def play_audio(host):
    print("[JARVIS] 🔊 Play started")

    _spk_name = get_output_device()
    _spk_dev  = audio_devices.resolve(_spk_name, "output")
    if _spk_dev is not None:
        print(f"[JARVIS] 🔊 Output device: {_spk_name}")

    def _open_spk(dev):
        st = sd.RawOutputStream(
            samplerate=RECEIVE_SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            blocksize=CHUNK_SIZE,
            device=dev,
        )
        st.start()
        return st

    try:
        stream = _open_spk(_spk_dev)
    except Exception as _e:
        # A chosen output that the host API accepts by name but refuses to
        # open (exclusive mode, wrong sample rate, device asleep) must not
        # cost the user their voice. Fall back to the default and say so.
        if _spk_dev is None:
            raise
        print(f"[JARVIS] ⚠️  Output device '{_spk_name}' failed: {_e} — using default")
        host.ui.write_log(f"SYS: Speaker '{_spk_name}' unavailable — using system default.")
        stream = _open_spk(None)
    host._speaker_stream = stream

    try:
        while True:
            try:
                chunk = await asyncio.wait_for(
                    host.audio_in_queue.get(),
                    timeout=0.1
                )
            except asyncio.TimeoutError:
                if (
                    host._turn_done_event
                    and host._turn_done_event.is_set()
                    and host.audio_in_queue.empty()
                ):
                    host.set_speaking(False)
                    host._turn_done_event.clear()
                continue

            host.set_speaking(True)

            # Batch all immediately-available chunks into one write to reduce
            # thread-pool round-trips (was one asyncio.to_thread per 50ms slice).
            # Cap at ~200 ms so interrupt() still stops audio within ~200 ms.
            batch = bytearray(chunk)
            while len(batch) < 9600:   # 9600 bytes ≈ 200 ms at 24 kHz / 16-bit mono
                try:
                    batch.extend(host.audio_in_queue.get_nowait())
                except asyncio.QueueEmpty:
                    break

            # Drive the HUD waveform from JARVIS's own voice while speaking.
            try:
                host.ui.set_audio_level(_pcm_level(
                    np.frombuffer(bytes(batch), dtype=np.int16)))
            except Exception:
                pass

            try:
                await asyncio.to_thread(stream.write, bytes(batch))
            except (RuntimeError, asyncio.CancelledError):
                break   # executor shutting down — exit cleanly
            except Exception:
                if host._interrupted:
                    break   # close/interrupt aborted the output stream
                raise
    except Exception as e:
        print(f"[JARVIS] ❌ Play: {e}")
        raise
    finally:
        host._speaker_stream = None
        host.set_speaking(False)
        stream.stop()
        stream.close()
