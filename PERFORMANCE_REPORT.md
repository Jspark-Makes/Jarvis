# Launcher Performance Report

## Gesture stability update — 2026-11-28

- Point coordinates now use a light exponential smoother and non-point gesture
  transitions require two matching frames. Swipe detection uses a bounded
  movement window and a fixed anchor, avoiding per-frame AI requests and
  reducing false or missed transitions.
- Camera frames remain 320×240 and are processed only while the user has
  explicitly enabled gesture mode. No new polling service or model was added.
- Automated gesture and panel tests passed (52 passed, 1 skipped). Live
  recognition latency and CPU usage were not measured on a physical webcam.

## Measurements

- Radial widget show path, Qt offscreen smoke benchmark: **3.85 ms median**, **6.13 ms p95**, **19.17 ms max** across 30 show/process/close iterations.
- Launcher conversion operations use a single worker at a time. Image and FFmpeg work does not run on the UI thread.
- Application discovery runs in a background worker and reads Start Menu shortcuts plus Windows App Paths registrations.
- No model is initialized for direct discovered-app launch or the supported local conversion voice intent.

## Limits of this measurement

The timing above measures the Qt offscreen show path, not a live desktop frame rate or end-to-end Windows input-hook latency. F8/F9 registration, Shift+right-click delivery, multi-monitor DPI behavior, and perceived animation smoothness still need a manual desktop check. No CPU/RAM load test was performed on large real user files.

## Resource behavior

- One file job at a time; batch files are processed sequentially.
- Optional heavy utilities are detected and not loaded at startup.
- The radial window has no idle redraw timer and its fade animation runs only when shown.
- FFmpeg has a five-minute timeout and cancellation support.
- Hand tracking is idle and opens no camera unless the user enables it. When enabled, the optional worker processes one 320×240 frame stream and never saves frames; runtime speed was not measured because MediaPipe is absent here.
- The launcher does not start another model or background service.
