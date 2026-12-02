# NEO Dynamic Bar feature parity

This checklist separates real Windows behavior from features that still need
implementation or device testing. NEO now opens the supplied dashboard and
floating companion HTML designs in separate native PySide6 windows, connected
to one shared local backend through Qt WebChannel. No DynamicBar source code is
copied into the app.

| Feature | Status | Test performed and result | Windows limitation | Remaining work |
|---|---|---|---|---|
| Supplied dashboard and floating companion layouts | PARTIALLY COMPLETE | JavaScript parse, Python compile and focused UI contract tests; native visual run still required | WebEngine fonts, blur and transparency depend on Windows compositor and graphics driver | Validate both windows on Windows 11 hardware |
| NEO chat, voice, telemetry and existing backend | PARTIALLY COMPLETE | Chat and telemetry route through the existing desktop API; voice starts the existing local Vosk/Ollama path; live provider and microphone test not run | Cloud replies depend on user credentials/network; offline speech depends on local model setup | Verify live chat, speech and device readings end to end |
| Now Playing: VYNEX / Spotify controls | PARTIALLY COMPLETE | Reuses existing VYNEX API and Spotify desktop command routes; no live player session tested | Spotify desktop mode cannot confirm track state/artwork/progress; browsers are not exposed through GSMTC here | Add a Windows media-session adapter for all compatible apps, artwork, progress, seek and favorites |
| Smart drop tray | PARTIALLY COMPLETE | Drop handling and local reference actions are implemented; actual Explorer drag/drop was not available in this run | File references only; no automatic file copying | Test supported drag sources; add thumbnails/previews and paging/swipe |
| Volume adjustment | PARTIALLY COMPLETE | Route validates 0–100 and delegates to the existing Windows volume helper; hardware readback not exercised | Requires Windows audio endpoint and the installed pycaw/comtypes stack | Verify external changes and show temporary system-volume indicator |
| Brightness adjustment | PARTIALLY COMPLETE | Route validates 0–100 and delegates to the existing Windows monitor helper; display readback not exercised | Many external monitors do not expose WMI brightness controls | Test laptop panel and report unsupported monitors without simulating a value |
| Battery and charger | PARTIALLY COMPLETE | Uses actual psutil battery percent and plugged-in state when available | Some desktops and drivers expose no battery data | Add event-driven charging indicator and verify on a laptop |
| Windows lock/unlock events | PARTIALLY COMPLETE | WTS session notification registration and event handling added; not exercised on a locked workstation | Windows secure desktop covers the app during lock; animation can only resume after unlock | Verify lock/unlock messages and reconnect behavior on Windows 11 |
| Settings with live previews | PARTIALLY COMPLETE | Accent, glass/solid appearance, tint, reduced motion, hover expansion, topmost, position, media, notifications, local provider routing and existing settings APIs are connected; service tests are user-triggered | No native appearance controls for Windows compositor blur; miniature setting previews are not yet present | Verify effects on Windows 11 hardware; add event-based appearance previews |
| AI provider selection and tests | PARTIALLY COMPLETE | Added Gemini, NVIDIA NIM and Ollama settings controls; credential status only is displayed, saved keys remain masked; provider tests run only after button click | Cloud tests require valid key/network; Ollama test requires a running local server | Exercise configured providers on target PC and verify routing end-to-end |
| Add-on framework (`manifest.json`, `main.js`, widgets/actions/permissions) | NOT IMPLEMENTED | No add-on loader or runtime test | Add-ons must be isolated and permission-gated before executing code | Design a constrained add-on host and per-permission API before enabling scripts |
| File tray copy/open/remove/drag-out | PARTIALLY COMPLETE | Implemented against explicitly dropped local references; image/text preview supported; no desktop drag-out test | A website-only interface cannot safely access arbitrary files; native Qt handles OS drag operations | Verify Explorer round-trip and add thumbnail support for remaining file types |
| Battery, notification, lock and media event animations | PARTIALLY COMPLETE | Assistant states and audio level use real runtime events; other status animation paths are not fully wired | Some OS events are unavailable through current dependencies | Add event sources and integration tests instead of timer-generated events |

The status vocabulary above is deliberately strict: a visible control is not
evidence that its operating-system behavior works. No feature in this table is
marked COMPLETE until its integration is exercised on Windows hardware.
