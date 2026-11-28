# JARVIS Feature Matrix

Status meanings:

- **Tested** — automated test exists and passes.
- **Implemented** — code is wired and available.
- **Connected** — a real adapter exists but credentials, hardware or live service access is required.
- **Partial** — code exists but an advertised workflow is incomplete.
- **Planned** — not yet implemented or not yet wired.

| Department | Status | Current implementation |
|---|---|---|
| 1. AI Assistant | Implemented | Existing live chat plus Ollama-native streaming and Gemini fallback |
| 2. Screen Intelligence | Partial | Existing capture/vision tools; Core V1 service pending explicit-region screen module |
| 3. PC Health Centre | Implemented | CPU, RAM, drives, battery, uptime and hardware report tools |
| 4. Disk Analyzer | Implemented | Folder/drive scan and largest-file tools |
| 5. Duplicate Finder | Implemented | SHA-256 exact duplicate scanner; deletion remains prohibited |
| 6. Smart Cleanup | Partial | Read-only preview and safety policy; UI confirmation workflow remains |
| 7. Startup Manager | Implemented | Registry, startup-folder and Task Scheduler discovery |
| 8. Performance Monitor | Implemented | CPU, RAM, GPU, disk, network and process sampling |
| 9. Security Centre | Implemented | Defender, firewall and Windows security reporting; no silent changes |
| 10. Repair Engine | Partial | Existing diagnostics and self-check; approved staged workflow remains |
| 11. Developer Intelligence | Partial | Existing code and OpenCode integrations |
| 12. Multi-Agent Intelligence | Planned | Specialist agent package is not yet implemented |
| 13. Hybrid Model Manager | Implemented | Gemini, OpenAI, Anthropic, OpenRouter, Ollama, LM Studio and custom providers |
| 14. Memory and Knowledge | Implemented | SQLite core memory, redaction, search and deletion APIs |
| 15. Automation Engine | Partial | Existing task runner and undo; visual workflows remain planned |
| 16. Browser and Internet | Implemented | Existing web, browser and research integrations |
| 17. Voice Intelligence | Connected | Existing Gemini Live/STT/TTS plus offline options |
| 18. Flight Tracker | Implemented | Existing Cesium and live aircraft integration |
| 19. Notifications | Partial | Existing desktop and remote notification paths |
| 20. Settings and Administration | Partial | Existing settings UI and independent registry/memory work continues |
| 21. Desktop Companion | Tested | Mini, pill and compact-chat states; draggable corner placement, remembered position, topmost toggle and Win+J |
| 22. 3D Explain | Tested | Validated plant-cell, CPU and gear-train scenes rendered with local Three.js and SwiftShader |
| 23. Hand Gestures | Tested | Opt-in 320×240 MediaPipe worker, smoothed pointer, debounced gestures, bounded swipe detection and an off switch; live camera behavior still needs hardware verification |

No fake live data or decorative-only control is used to mark a department complete.
