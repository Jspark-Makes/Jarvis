"""
core/tool_declarations.py — the schema of every tool the model may call.

WHY THIS IS ITS OWN MODULE
    These declarations were a 997-line literal sitting in the middle of main.py,
    which is the single largest reason main.py tripped the project's own
    HUGE_FILE_LINES (2000) self-check. They are pure data — a list of dicts read
    by exactly two callers (the Live session config and the local fallback) — so
    they move here with no logic and no behaviour change.

    Nothing here imports the app, and the app imports nothing from here except
    the list itself, so this module has no dependencies and cannot create a
    cycle. Keeping it separate also makes the schema reviewable on its own: the
    model reads these `description` strings to decide which tool to call, and
    they are worth reading without 3300 lines of session code around them.

    The declarations are the English (language-neutral) contract; the dispatch
    that honours them lives in core/tools_dispatch.py.
"""

TOOL_DECLARATIONS = [
    {
        "name": "assistant_intro",
        "description": (
            "Introduce yourself and give the user a short sample of your capabilities. "
            "Use when asked to introduce yourself, demonstrate what you can do, or "
            "introduce yourself to another person. If the user provides a person's "
            "name, pass it exactly in name so you address them. This only presents "
            "examples; it does not run the example actions."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "name": {
                    "type": "STRING",
                    "description": "Optional name of the person you are introducing yourself to",
                }
            },
        },
    },
    {
        "name": "open_app",
        "description": (
            "Opens an APPLICATION installed on the computer (Chrome, Spotify, "
            "WhatsApp, a game, a program). Use only when the user wants to launch "
            "real software. Do NOT use this for JARVIS's own on-screen panels "
            "(tasks, memory, globe, weather, system status, games library, etc.) "
            "— those come from the open_panel tool. Always call this tool — never "
            "just say you opened it."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {
                    "type": "STRING",
                    "description": "Exact name of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify')"
                }
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "control_vynex",
        "description": (
            "Controls the independent VYNEX music player over its authenticated "
            "localhost API. Use for play or search requests, playlist playback, "
            "pause/resume, stop, previous/next, volume, current track, or opening VYNEX. "
            "Never claim playback succeeded unless VYNEX returns confirmed status."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "enum": [
                    "open", "play", "pause", "resume", "stop", "next",
                    "previous", "volume", "current", "playlist"
                ]},
                "query": {"type": "STRING", "description": "Song, artist, album or playlist name"},
                "volume_percent": {"type": "INTEGER", "description": "Volume from 0 to 100"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "web_search",
        "description": (
            "Searches the web. Use for ANY question about current facts, events, prices, "
            "or topics — always prefer this over guessing. "
            "Modes: 'search' (default), 'news' (latest headlines on a topic), "
            "'research' (deep comprehensive answer), 'price' (product cost lookup), "
            "'compare' (side-by-side comparison of items), "
            "'flight' (live aircraft / flight tracking). "
            "Use mode='flight' for ANY request about planes overhead, aircraft in "
            "the area, or tracking a specific flight number ('what planes are "
            "above me', 'aircraft near Kuwait', 'track flight KU101'). "
            "A named flight number is looked up in the authenticated global feed, "
            "so it works wherever the aircraft is; a location question uses the "
            "user's own position. Report live values as live and say when a field "
            "is unknown — never infer a destination, gate or schedule, which this "
            "feed does not carry."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query":  {"type": "STRING", "description": "Search query or topic"},
                "mode":   {"type": "STRING", "description": "search | news | research | price | compare | flight"},
                "items":  {"type": "ARRAY",  "items": {"type": "STRING"}, "description": "Items to compare (compare mode)"},
                "aspect": {"type": "STRING", "description": "Comparison aspect: price | specs | reviews | features"},
            },
            "required": ["query"]
        }
    },
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU model and usage, RAM, GPU model and load, "
            "CPU/GPU temperature when exposed by the hardware or sensor provider, uptime, "
            "and process count. Use for performance, temperature, or hardware questions. "
            "Unavailable sensor readings are reported as N/A, never guessed."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "agent_task",
        "description": (
            "Plan and carry out a complex user-requested task using available JARVIS tools. "
            "Long-running plans start automatically in the background and report an approximate "
            "completion estimate; simple tasks still use their direct tool. "
            "Use only when the goal needs multiple distinct tool calls; for a simple action, "
            "call its tool directly. Provide a short goal and an ordered list of at most six "
            "steps. Each step names an existing tool and supplies its arguments as a JSON "
            "object string. Steps run sequentially, stop on failure or background work, and "
            "each step is subject to the normal permission and confirmation checks."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "goal": {
                    "type": "STRING",
                    "description": "The user's concise end goal"
                },
                "steps": {
                    "type": "ARRAY",
                    "description": "Ordered steps; maximum six",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "tool": {
                                "type": "STRING",
                                "description": "Name of an available JARVIS tool"
                            },
                            "arguments": {
                                "type": "STRING",
                                "description": "JSON object containing that tool's arguments"
                            }
                        },
                        "required": ["tool", "arguments"]
                    }
                }
            },
            "required": ["goal", "steps"]
        }
    },
    {
        "name": "background_task",
        "description": (
            "Runs a job in the BACKGROUND while JARVIS keeps talking. Long-running "
            "operations are moved to the background automatically; use this tool "
            "when the user explicitly asks to start, list, or cancel background work. "
            "Returns a task id and estimated duration; JARVIS is notified when it finishes. Actions: "
            "'run' (start a job: disk_scan | net_scan | weather), 'list' "
            "(status of all tasks), 'cancel' (stop one)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":  {"type": "STRING", "description": "run | list | cancel"},
                "job":     {"type": "STRING", "description": "disk_scan | net_scan | weather (for 'run')"},
                "drive":   {"type": "STRING", "description": "Drive for disk_scan, e.g. 'C:\\'"},
                "city":    {"type": "STRING", "description": "City for the weather job"},
                "estimated_minutes": {
                    "type": "INTEGER",
                    "description": "Optional estimated duration in minutes; defaults to the job's estimate.",
                },
                "task_id": {"type": "STRING", "description": "Task id for 'cancel'"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "net_radar",
        "description": (
            "Local network scanner and monitor. Use when the user asks about "
            "their WiFi/LAN: who is on my network, unknown devices, network "
            "traffic, or blocking a device. Actions: 'open' (show the network "
            "radar panel), 'status', 'hosts' (list devices), 'unknown' (find "
            "unrecognized devices), 'connections' (busiest streams), "
            "'port_scan' (ONE local device only), 'sniff_start'/'sniff_stop' "
            "(packet header capture — confirm-gated, never records content), "
            "'block'/'unblock' (firewall a local device — confirm-gated), "
            "'trust' (mark a device trusted — confirm-gated). Local subnet "
            "only; public IPs are refused by design."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "open | status | hosts | unknown | connections | port_scan | sniff_start | sniff_stop | block | unblock | trust"},
                "ip":     {"type": "STRING", "description": "Local IP for port_scan/block/unblock/trust"},
                "filter": {"type": "STRING", "description": "Optional capture filter, e.g. 'tcp port 443'"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "disk_map",
        "description": (
            "Disk usage analysis for a drive. Use when the user asks about disk "
            "space, storage, what's taking up room, biggest files, file types, or "
            "cleaning fixed temporary locations. Actions: 'open' (show the disk "
            "map panel), 'scan'/'refresh' (start a background index update), "
            "'largest' (top N biggest files), 'types' (space per file type), "
            "'find' (glob-search indexed names), 'summary' (drive totals), "
            "'reveal'/'open_folder' (show an allow-listed path), 'clean' "
            "(temp/cache/logs/thumbs cleanup), or 'empty_recycle_bin'. Cleanup "
            "always goes through the user's on-screen confirmation; never confirm "
            "on the user's behalf. Never pass a user-selected cleanup path."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "open | scan | refresh | largest | types | find | summary | reveal | open_folder | clean | empty_recycle_bin"},
                "drive":  {"type": "STRING", "description": "Drive or directory to index; defaults to C:\\ on Windows or the home folder elsewhere"},
                "target": {"type": "STRING", "description": "Glob pattern for 'find'; allow-listed path for 'reveal'/'open_folder'; temp|cache|logs|thumbs for 'clean'"},
                "pattern":{"type": "STRING", "description": "Case-insensitive glob for indexed file names"},
                "n":      {"type": "NUMBER", "description": "Number of results for 'largest' (default 50)"},
                "limit":  {"type": "NUMBER", "description": "Maximum find results (default 200)"},
                "top":    {"type": "NUMBER", "description": "Number of file-type groups (default 20)"},
                "min_size_mb": {"type": "NUMBER", "description": "Minimum file size for largest results"},
                "force":  {"type": "BOOLEAN", "description": "Force an asynchronous re-scan"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "open_panel",
        "description": (
            "Opens a JARVIS HUD panel in the UI. Call this whenever the user asks to "
            "open, show, or see any of the HUD panels: 'open system status', "
            "'show my tasks', 'open memory', 'open the mind journal', 'show calls', "
            "'open games', 'open the globe' or 'show earthquakes' (the 3D Earth "
            "panel), 'open calendar', 'open the plugin manager', 'open projects', "
            "'open settings', 'show activity', 'open reflection', 'open disk map', "
            "'open network radar', 'open chat'. "
            "IMPORTANT: these are JARVIS's OWN internal panels, NOT computer "
            "applications — use this tool, never open_app, when the user asks for "
            "one of them. Never just describe a panel; call this tool so it "
            "actually appears on screen. If the user asks to open the floating "
            "companion, floating console, or mini JARVIS window, call this tool "
            "with view='floating'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "view": {
                    "type": "STRING",
                    "description": (
                        "Panel name: chat | tasks | memory | mind | calls | games | "
                        "quakes | weather | integrations | social | projects | calendar | "
                        "character | monitor | system | reflection | activity | diskmap | "
                        "netradar | floating"
                    )
                }
            },
            "required": ["view"]
        }
    },
    {
        "name": "weather_report",
        "description": (
            "Gives a live weather report. Fetches real forecast data and displays it "
            "on the JARVIS weather panel (current conditions + a 3-day outlook), "
            "then speaks a summary. Use for ANY weather question — never just open "
            "a web search."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "city": {"type": "STRING", "description": "City name"},
                "time": {"type": "STRING", "description": "today | tomorrow | week (default today)"}
            },
            "required": ["city"]
        }
    },
    {
        "name": "send_message",
        "description": "Sends a text message via Telegram, Signal, Discord, Instagram, or Messenger.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "receiver":     {"type": "STRING", "description": "Recipient contact name"},
                "message_text": {"type": "STRING", "description": "The message to send"},
                "platform":     {"type": "STRING", "description": "Platform: Telegram, Signal, Discord, Instagram, or Messenger."}
            },
            "required": ["receiver", "message_text", "platform"]
        }
    },
    {
        "name": "set_wallpaper",
        "description": (
            "Changes the desktop wallpaper. Use when the user says 'change my wallpaper to X', "
            "'set my background to X', 'put a picture of X on my desktop'. "
            "Also handles 'rotate wallpaper every N hours' and 'stop rotating wallpaper'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {"type": "STRING", "description": "Description of the image, e.g. 'cyberpunk city at night'"},
                "action": {"type": "STRING", "description": "change (default) | rotate_on | rotate_off"},
                "hours": {"type": "NUMBER", "description": "Rotation interval in hours"}
            },
            "required": []
        }
    },
    {
        "name": "python_eval",
        "description": (
            "Runs a short Python program in a locked-down sandbox to compute, parse "
            "or transform data. Use for arithmetic over many values, statistics, "
            "text parsing, JSON/CSV handling, date maths, or any calculation that "
            "would be tedious by hand. "
            "Imports are limited to pure-computation modules (math, statistics, json, "
            "csv, re, datetime, collections, itertools, hashlib, base64 and similar). "
            "The script CANNOT open files, use the network, or import os/sys/subprocess. "
            "Pass data in as a string literal and print the result."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "code": {"type": "STRING", "description": "The complete Python program. Must print its result."},
                "timeout": {"type": "INTEGER", "description": "Seconds before it is killed (default 10, max 30)"}
            },
            "required": ["code"]
        }
    },
    {
        "name": "opencode_run",
        "description": (
            "Delegates a coding task to OpenCode, which can edit files and execute "
            "commands in the selected working directory. Use this tool ONLY when "
            "the user explicitly asks to use OpenCode or names OpenCode. For all "
            "other coding requests, use JARVIS's normal coding tools instead. "
            "This action always requires the user's confirmation before it runs."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "prompt": {
                    "type": "STRING",
                    "description": "The coding task or question for OpenCode."
                },
                "dir": {
                    "type": "STRING",
                    "description": "Optional working directory; defaults to the JARVIS project."
                },
            },
            "required": ["prompt"]
        }
    },
    {
        "name": "games",
        "description": (
            "Finds and launches games installed on this machine across Steam, Epic, GOG, "
            "Xbox and local shortcuts. Use when the user says 'play X', 'launch X', "
            "'start X', or asks what games they have."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "play | list"},
                "name": {"type": "STRING", "description": "Game name (partial match is fine)"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "calls_auto_reply",
        "description": (
            "Controls the auto-reply system for incoming phone calls. "
            "Actions: set (enable with a message), stop (disable), status (show current rule), "
            "schedule (only certain hours), whitelist/blacklist (per-number rules). "
            "Use when the user says 'if a call comes say X', 'tell callers X', "
            "'stop auto-reply', 'answer calls normally', or asks about call rules."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "set | stop | status | schedule | whitelist | blacklist"},
                "message": {"type": "STRING", "description": "Message to send to callers (for set)"},
                "number": {"type": "STRING", "description": "Phone number for whitelist/blacklist"},
                "start_hour": {"type": "INTEGER", "description": "24h start hour for schedule"},
                "end_hour": {"type": "INTEGER", "description": "24h end hour for schedule"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "reminder",
        "description": "Sets a timed reminder using Task Scheduler.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "date":    {"type": "STRING", "description": "Date in YYYY-MM-DD format"},
                "time":    {"type": "STRING", "description": "Time in HH:MM format (24h)"},
                "message": {"type": "STRING", "description": "Reminder message text"}
            },
            "required": ["date", "time", "message"]
        }
    },
    {
        "name": "youtube_video",
        "description": (
            "Controls YouTube ONLY: playing a YouTube video, summarizing a video's "
            "content, getting video info, or showing trending videos. Do NOT use this "
            "for FILMS or TV SHOWS (movies/series) — those go to the movie_streamer "
            "tool. Use this for music videos, clips, tutorials, trailers, and general "
            "YouTube content."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "play | summarize | get_info | trending (default: play)"},
                "query":  {"type": "STRING", "description": "Search query for play action"},
                "save":   {"type": "BOOLEAN", "description": "Save summary to Notepad (summarize only)"},
                "region": {"type": "STRING", "description": "Country code for trending e.g. TR, US"},
                "url":    {"type": "STRING", "description": "Video URL for get_info action"},
            },
            "required": []
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the screen or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen, what you see, "
            "look at camera, analyze my screen, etc. "
            "You have NO visual ability without this tool. "
            "After the image is captured it is sent directly to you — describe what you see and answer the user's question. "
            "The captured image is also shown on screen so the user can see it too. "
            "When using camera: the view closes on its own after you answer; the user can also call close_camera early."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when user says: close camera, stop camera, turn off camera, "
            "shut the camera off, creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "identify_component",
        "description": (
            "Looks at an electronic component through the webcam and identifies it "
            "(resistor, ESP32, relay, etc.). Call when the user asks 'what is this', "
            "'identify this component', 'what am I holding'. This is READ-ONLY and "
            "advisory: it only names parts it is confident about, and it never states "
            "pinouts, voltages, or wiring unless a verified datasheet exists. "
            "It returns the part name and confidence; relay the result honestly."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "question": {"type": "STRING", "description": "What the user asked about the component (optional context)"}
            },
            "required": []
        }
    },
    {
        "name": "draw_schematic",
        "description": (
            "Draws a real circuit schematic and shows it on screen. Use ONLY with "
            "components and connections that are already known/verified — this tool "
            "renders what you give it and never invents wiring. "
            "Provide a list of component objects (each with 'type' and 'label') and a "
            "list of connection strings. Use when the user says 'draw me a diagram / "
            "schematic' for a circuit whose parts and wiring are established."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "components": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "type": {
                                "type": "STRING",
                                "description": (
                                    "Component kind, e.g. 'resistor', 'capacitor', 'diode', "
                                    "'led', 'inductor', 'switch', 'battery', 'ground', "
                                    "'vcc', 'source'. An unlisted kind is drawn as a "
                                    "labelled box rather than guessed."
                                ),
                            },
                            "label": {
                                "type": "STRING",
                                "description": "Text to draw on the symbol, e.g. '220R', 'LED red', '3V3'",
                            },
                        },
                        "required": ["type"],
                    },
                    "description": "Components to draw, e.g. [{'type': 'resistor', 'label': '220R'}, {'type': 'led'}]"
                },
                "connections": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"},
                    "description": "Connections, e.g. 'ESP32.GPIO2 -> 220R', '220R -> LED anode'",
                },
                "title": {"type": "STRING", "description": "Caption for the diagram"},
            },
            "required": ["components"]
        }
    },
    {
        "name": "python_check",
        "description": (
            "Runs the project's Python health check and shows the full report on screen. "
            "Use when the user says 'check my python', 'run check_py', 'is my code healthy', "
            "'scan the project for errors'. Reports syntax errors, import failures, oversized "
            "files, missing docstrings, orphans and TODO/FIXME markers. "
            "Optionally limit to a file or folder via 'target'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "target": {"type": "STRING", "description": "File or folder to check, e.g. 'actions' or 'main.py'. Omit for the whole project."},
                "strict": {"type": "BOOLEAN", "description": "Also flag TODO/FIXME and docstring issues."},
            },
            "required": []
        }
    },
    {
        "name": "computer_settings",
        "description": (
            "Controls the computer: volume, brightness, window management, keyboard shortcuts, "
            "typing text on screen, closing apps, fullscreen, dark mode, WiFi, restart, shutdown, "
            "scrolling, tab management, zoom, screenshots, lock screen, refresh/reload page. "
            "Use for ANY single computer control command. "
            "restart, shutdown and toggle_wifi put a confirmation on the user's screen "
            "and do NOT happen until they press it — never claim they are done. "
            "Volume, brightness and dark mode can be reversed with the `undo` tool."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                # The exact vocabulary, spelled out.
                #
                # This used to say only "The action to perform", so the model
                # usually filled `description` instead — and computer_settings
                # then made a SECOND Gemini call, inside the tool, purely to
                # translate that sentence into one of these names. Every
                # "turn the volume down" cost two model round trips.
                "action": {
                    "type": "STRING",
                    "description": (
                        "The exact action. Prefer this over `description` — pick one of: "
                        "volume_up | volume_down | volume_set | mute | "
                        "brightness_up | brightness_down | sleep_display | "
                        "pause_video | close_app | close_window | full_screen | "
                        "minimize | maximize | snap_left | snap_right | "
                        "switch_window | show_desktop | task_manager | focus_search | "
                        "refresh_page | close_tab | new_tab | next_tab | prev_tab | "
                        "go_back | go_forward | zoom_in | zoom_out | zoom_reset | "
                        "find_on_page | scroll_up | scroll_down | scroll_top | "
                        "scroll_bottom | page_up | page_down | copy | paste | cut | "
                        "undo | redo | select_all | save | enter | escape | press_key | "
                        "type_text | screenshot | lock_screen | open_settings | "
                        "file_explorer | open_run | dark_mode | toggle_wifi | "
                        "restart | shutdown"
                    ),
                },
                "description": {
                    "type": "STRING",
                    "description": (
                        "Fallback only, when no action name above fits. "
                        "Resolved locally — no extra model call."
                    ),
                },
                "value":       {"type": "STRING", "description": "Optional value: volume level 0-100, text to type, key name, etc."}
            },
            "required": []
        }
    },
    {
        "name": "browser_control",
        "description": (
            "Controls any web browser. Use for: opening websites, searching the web, "
            "clicking elements, filling forms, scrolling, screenshots, navigation, any web-based task. "
            "Simple open/search requests launch the user's own browser normally (their real profile "
            "and logged-in accounts); interactive actions (click, type, fill_form...) attach an "
            "automation browser. "
            "Always pass the 'browser' parameter when the user specifies a browser (e.g. 'open in Edge', "
            "'use Firefox', 'open Chrome'). Multiple browsers can run simultaneously."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "go_to | search | click | type | scroll | fill_form | smart_click | smart_type | get_text | get_url | press | new_tab | close_tab | screenshot | back | forward | reload | switch | list_browsers | close | close_all"},
                "browser":     {"type": "STRING", "description": "Target browser: chrome | edge | firefox | opera | operagx | brave | vivaldi | safari. Omit to use the currently active browser."},
                "url":         {"type": "STRING", "description": "URL for go_to / new_tab action"},
                "query":       {"type": "STRING", "description": "Search query for search action"},
                "engine":      {"type": "STRING", "description": "Search engine: google | bing | duckduckgo | yandex (default: google)"},
                "selector":    {"type": "STRING", "description": "CSS selector for click/type"},
                "text":        {"type": "STRING", "description": "Text to click or type"},
                "description": {"type": "STRING", "description": "Element description for smart_click/smart_type"},
                "direction":   {"type": "STRING", "description": "up | down for scroll"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount in pixels (default: 500)"},
                "key":         {"type": "STRING", "description": "Key name for press action (e.g. Enter, Escape, F5)"},
                "path":        {"type": "STRING", "description": "Save path for screenshot"},
                "incognito":   {"type": "BOOLEAN", "description": "Open in private/incognito mode"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "file_controller",
        "description": "Manages files and folders: list, create, delete, move, copy, rename, read, write, find, disk usage.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "list | create_file | create_folder | delete | move | copy | rename | read | write | find | largest | disk_usage | organize_desktop | info"},
                "path":        {"type": "STRING", "description": "File/folder path or shortcut: desktop, downloads, documents, home"},
                "destination": {"type": "STRING", "description": "Destination path for move/copy"},
                "new_name":    {"type": "STRING", "description": "New name for rename"},
                "content":     {"type": "STRING", "description": "Content for create_file/write"},
                "name":        {"type": "STRING", "description": "File name to search for"},
                "extension":   {"type": "STRING", "description": "File extension to search (e.g. .pdf)"},
                "count":       {"type": "INTEGER", "description": "Number of results for largest"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "desktop_control",
        "description": "Controls the desktop: wallpaper, organize, clean, list, stats.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "wallpaper | wallpaper_url | organize | clean | list | stats | task"},
                "path":   {"type": "STRING", "description": "Image path for wallpaper"},
                "url":    {"type": "STRING", "description": "Image URL for wallpaper_url"},
                "mode":   {"type": "STRING", "description": "by_type or by_date for organize"},
                "task":   {"type": "STRING", "description": "Natural language desktop task"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "code_helper",
        "description": (
            "JARVIS's normal tool for writing, editing, explaining, running, or "
            "building code files. Use this for coding requests unless the user "
            "explicitly asks to use OpenCode."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "write | edit | explain | run | build | dictate | auto (default: auto)"},
                "description": {"type": "STRING", "description": "What the code should do or what change to make"},
                "language":    {"type": "STRING", "description": "Programming language (default: python)"},
                "output_path": {"type": "STRING", "description": "Where to save the file"},
                "file_path":   {"type": "STRING", "description": "Path to existing file for edit/explain/run/build"},
                "code":        {"type": "STRING", "description": "Raw code string for explain"},
                "transcript":  {"type": "STRING", "description": "For dictate: the user's raw spoken words, verbatim, including filler and self-corrections. Do not tidy it up first."},
                "mode":        {"type": "STRING", "description": "For dictate: compile (one code block from a short instruction) or architect (full implementation from a long brain-dump). Default: compile"},
                "args":        {"type": "STRING", "description": "CLI arguments for run/build"},
                "timeout":     {"type": "INTEGER", "description": "Execution timeout in seconds (default: 30)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "dev_agent",
        "description": (
            "JARVIS's normal tool for building complete multi-file projects from "
            "scratch: plans, writes files, installs deps, opens VSCode, runs and "
            "fixes errors. Use unless the user explicitly asks to use OpenCode."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "description":  {"type": "STRING", "description": "What the project should do"},
                "language":     {"type": "STRING", "description": "Programming language (default: python)"},
                "project_name": {"type": "STRING", "description": "Optional project folder name"},
                "timeout":      {"type": "INTEGER", "description": "Run timeout in seconds (default: 30)"},
            },
            "required": ["description"]
        }
    },
    {
        "name": "computer_control",
        "description": "Direct computer control: type, click, hotkeys, scroll, move mouse, screenshots, find elements on screen.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "type | smart_type | click | double_click | right_click | hotkey | press | scroll | move | copy | paste | screenshot | wait | clear_field | focus_window | screen_find | screen_click | random_data | user_data"},
                "text":        {"type": "STRING", "description": "Text to type or paste"},
                "x":           {"type": "INTEGER", "description": "X coordinate"},
                "y":           {"type": "INTEGER", "description": "Y coordinate"},
                "keys":        {"type": "STRING", "description": "Key combination e.g. 'ctrl+c'"},
                "key":         {"type": "STRING", "description": "Single key e.g. 'enter'"},
                "direction":   {"type": "STRING", "description": "up | down | left | right"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount (default: 3)"},
                "seconds":     {"type": "NUMBER",  "description": "Seconds to wait"},
                "title":       {"type": "STRING",  "description": "Window title for focus_window"},
                "description": {"type": "STRING",  "description": "Element description for screen_find/screen_click"},
                "type":        {"type": "STRING",  "description": "Data type for random_data"},
                "field":       {"type": "STRING",  "description": "Field for user_data: name|email|city"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
                "path":        {"type": "STRING",  "description": "Save path for screenshot"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "game_updater",
        "description": (
            "THE ONLY tool for ANY Steam or Epic Games request. "
            "Use for: installing, downloading, updating games, listing installed games, "
            "checking download status, scheduling updates. "
            "ALWAYS call directly for any Steam/Epic/game request. "
            "NEVER use browser_control or web_search for Steam/Epic."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":    {"type": "STRING",  "description": "update | install | list | download_status | schedule | cancel_schedule | schedule_status (default: update)"},
                "platform":  {"type": "STRING",  "description": "steam | epic | both (default: both)"},
                "game_name": {"type": "STRING",  "description": "Game name (partial match supported)"},
                "app_id":    {"type": "STRING",  "description": "Steam AppID for install (optional)"},
                "hour":      {"type": "INTEGER", "description": "Hour for scheduled update 0-23 (default: 3)"},
                "minute":    {"type": "INTEGER", "description": "Minute for scheduled update 0-59 (default: 0)"},
                "shutdown_when_done": {"type": "BOOLEAN", "description": "Shut down PC when download finishes"},
            },
            "required": []
        }
    },
    {
        "name": "flight_finder",
        "description": "Searches Google Flights and speaks the best options.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "origin":      {"type": "STRING",  "description": "Departure city or airport code"},
                "destination": {"type": "STRING",  "description": "Arrival city or airport code"},
                "date":        {"type": "STRING",  "description": "Departure date (any format)"},
                "return_date": {"type": "STRING",  "description": "Return date for round trips"},
                "passengers":  {"type": "INTEGER", "description": "Number of passengers (default: 1)"},
                "cabin":       {"type": "STRING",  "description": "economy | premium | business | first"},
                "save":        {"type": "BOOLEAN", "description": "Save results to Notepad"},
            },
            "required": ["origin", "destination", "date"]
        }
    },
    {
        "name": "show_flight_route",
        "description": (
            "Draws a flight route as an arc on the globe in the HUD, and brings the "
            "globe forward so it is visible immediately. Use when the user says "
            "'show me the route', 'draw that flight on the globe', 'show the path "
            "from X to Y', or after a flight search when they want to SEE where it "
            "goes rather than just hear the options. "
            "Works offline from a built-in city/airport table (IATA codes and city "
            "names both work). If a place is not in the table nothing is drawn and "
            "I say which end I could not place — I never guess a location."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "origin":      {"type": "STRING",  "description": "Departure city or airport code"},
                "destination": {"type": "STRING",  "description": "Arrival city or airport code"},
                "label":       {"type": "STRING",  "description": "Optional text drawn beside the arc"},
                "clear":       {"type": "BOOLEAN", "description": "True removes all routes from the globe"},
            },
            "required": ["origin", "destination"]
        }
    },
    {
        "name": "globe_manager",
        "description": (
            "Controls the HUD globe. Use action='zoom' when the user asks to zoom, "
            "fly, focus, or locate a place on the globe (for example 'zoom to Tokyo'). "
            "Use action='clear' to clear route lines or action='show' to open the globe. "
            "The globe displays routes without quake or city markers."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "show | zoom | clear"},
                "place": {"type": "STRING", "description": "Known city, country, or airport to focus, e.g. Istanbul or Tokyo"},
                "height": {"type": "NUMBER", "description": "Optional camera distance in metres when zooming"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "JARVIS checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "noise_control",
        "description": (
            "Controls background-noise filtering and always-listening. "
            "Noise filtering runs LOCALLY: it learns the room's noise floor and "
            "drops non-speech frames (fans, traffic, TV, chatter) so they are "
            "never sent to the model. "
            "Use action='enable'/'disable' when the user says 'ignore background "
            "noise', 'stop listening to the TV', 'filter noise', or 'turn noise "
            "filtering off'. "
            "Use action='set_level' with level 0.0-1.0 to make filtering more "
            "aggressive (1.0) or more permissive (0.0) when the user says 'it's "
            "too sensitive' or 'it's cutting me off'. "
            "Use action='always_on' when the user says 'always listen' or 'keep "
            "listening' — continuous mic with noise filtering. "
            "Use action='status' to report current settings."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "enable | disable | set_level | always_on | status",
                },
                "level": {
                    "type": "NUMBER",
                    "description": "Filter strength 0.0 (permissive) to 1.0 (strict) for set_level",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_jarvis",
        "description": (
            "Shuts down the assistant completely. "
            "Call this when the user expresses intent to end the conversation, "
            "close the assistant, say goodbye, or stop Jarvis. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "image_creator",
        "description": (
            "Create a new image from a text prompt, or edit/reimagine a reference photo "
            "using the prompt. Use the user's attached image as reference_image when they "
            "say 'use this photo', 'based on this image', or similar. Output is saved in "
            "Pictures/JARVIS Generated and previewed in the HUD. Supported references: "
            "JPEG, PNG, WebP, up to 20 MB. Only use an image the user supplied or has "
            "permission to use."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "prompt": {
                    "type": "STRING",
                    "description": "Detailed description or edit instructions; maximum 4000 characters"
                },
                "reference_image": {
                    "type": "STRING",
                    "description": (
                        "Optional full local path to the user's reference image. "
                        "An attached image is inferred only when the prompt refers to it."
                    )
                }
            },
            "required": ["prompt"]
        }
    },
    {
        "name": "video_creator",
        "description": (
            "Submit a five-second composed video render to JSON2Video, using an "
            "HTTPS background image and the user's text as an overlay. This is "
            "image-and-text composition, not generative video synthesis. Use only "
            "when the user requests video creation. Requires user confirmation "
            "because it may consume paid quota. Returns a project ID; rendering "
            "continues asynchronously."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "prompt": {
                    "type": "STRING",
                    "description": "Text overlay for the five-second composition; maximum 4000 characters"
                },
                "resolution": {
                    "type": "STRING",
                    "description": "full-hd (default), hd, or sd"
                }
            },
            "required": ["prompt"]
        }
    },
    {
    "name": "file_processor",
    "description": (
        "Processes any file that the user has uploaded or dropped onto the interface. "
        "Use this when the user refers to an uploaded file and wants an action on it. "
        "Supports: images (describe/ocr/resize/compress/convert), "
        "PDFs (summarize/extract_text/to_word), "
        "Word docs & text files (summarize/fix/reformat/translate), "
        "CSV/Excel (analyze/stats/filter/sort/convert), "
        "JSON/XML (validate/format/analyze), "
        "code files (explain/review/fix/optimize/run/document/test), "
        "audio (transcribe/trim/convert/info), "
        "video (trim/extract_audio/extract_frame/compress/transcribe/info), "
        "archives (list/extract), "
        "presentations (summarize/extract_text). "
        "ALWAYS call this tool when a file has been uploaded and the user gives a command about it. "
        "If the user's command is ambiguous, pick the most logical action for that file type."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "file_path": {
                "type": "STRING",
                "description": "Full path to the uploaded file. Leave empty to use the currently uploaded file."
            },
            "action": {
                "type": "STRING",
                "description": (
                    "What to do with the file. Examples by type:\n"
                    "image: describe | ocr | resize | compress | convert | info\n"
                    "pdf: summarize | extract_text | to_word | info\n"
                    "docx/txt: summarize | fix | reformat | translate_hint | word_count | to_bullet\n"
                    "csv/excel: analyze | stats | filter | sort | convert | info\n"
                    "json: validate | format | analyze | to_csv\n"
                    "code: explain | review | fix | optimize | run | document | test\n"
                    "audio: transcribe | trim | convert | info\n"
                    "video: trim | extract_audio | extract_frame | compress | transcribe | info | convert\n"
                    "archive: list | extract\n"
                    "pptx: summarize | extract_text | analyze"
                )
            },
            "instruction": {
                "type": "STRING",
                "description": "Free-form instruction if action doesn't cover it. E.g. 'translate this to Turkish', 'find all email addresses'"
            },
            "format": {
                "type": "STRING",
                "description": "Target format for conversion. E.g. 'mp3', 'pdf', 'csv', 'png'"
            },
            "width":     {"type": "INTEGER", "description": "Target width for image resize"},
            "height":    {"type": "INTEGER", "description": "Target height for image resize"},
            "scale":     {"type": "NUMBER",  "description": "Scale factor for image resize (e.g. 0.5)"},
            "quality":   {"type": "INTEGER", "description": "Quality 1-100 for image/video compress"},
            "start":     {"type": "STRING",  "description": "Start time for trim: seconds or HH:MM:SS"},
            "end":       {"type": "STRING",  "description": "End time for trim: seconds or HH:MM:SS"},
            "timestamp": {"type": "STRING",  "description": "Timestamp for video frame extraction HH:MM:SS"},
            "column":    {"type": "STRING",  "description": "Column name for CSV filter/sort"},
            "value":     {"type": "STRING",  "description": "Filter value for CSV filter"},
            "condition": {"type": "STRING",  "description": "Filter condition: equals|contains|gt|lt"},
            "ascending": {"type": "BOOLEAN", "description": "Sort order for CSV sort (default: true)"},
            "save":      {"type": "BOOLEAN", "description": "Save result to file (default: true)"},
            "destination": {"type": "STRING", "description": "Output folder for archive extract"},
        },
        "required": []
    }
},
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. pizza, older sister, a person's name)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "recall_memory",
        "description": (
            "Look up a fact you have stored about the user but which is NOT in "
            "the memory block of your system prompt. "
            "The prompt lists the keys it did not have room for under "
            "'[ALSO REMEMBERED]' — if the user asks about anything named there, "
            "call this FIRST. "
            "Also call it before saying you do not know something personal, and "
            "when the user asks what you remember about them (leave query empty "
            "for everything). "
            "This is a local file search: it is instant and costs nothing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Keyword to search for — a name, a topic, a category "
                        "(e.g. 'ayse', 'coffee', 'projects'). "
                        "Leave empty to list everything stored."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "undo",
        "description": (
            "Reverse the last change YOU made to this computer — a file you "
            "moved, renamed, created or wrote, or a setting you changed such as "
            "volume, brightness, dark mode or WiFi. "
            "Call this whenever the user says undo, revert, take it back, put it "
            "back, cancel that, or tells you that you did the wrong thing, in ANY "
            "language. "
            "Use action='list' when they ask what can be undone. "
            "This only covers your own actions — it is not the Ctrl+Z of whatever "
            "application is on screen (that is computer_settings with action 'undo')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "undo (default) — reverse the last change | list — show what can be undone",
                },
            },
            "required": [],
        },
    },
    {
        "name": "record_skill",
        "description": (
            "Save a reusable step-by-step PROCEDURE you just worked out, so future "
            "sessions follow it directly instead of rediscovering it. "
            "Use this only after completing a genuinely multi-step task whose steps "
            "were NOT obvious — an unusual file layout, an order of operations that "
            "matters, or a workaround you found. "
            "Do NOT use it for one-off requests, for anything you already do in a "
            "single tool call, or for personal facts about the user (that is "
            "save_memory). "
            "Do NOT use it to record preferences, names or personal details. "
            "Say one short sentence that you have noted the procedure — do not read "
            "the steps back aloud."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "name": {
                    "type": "STRING",
                    "description": "Short snake_case identifier, e.g. 'deploy_static_site'",
                },
                "description": {
                    "type": "STRING",
                    "description": "One line describing when this procedure applies.",
                },
                "instructions": {
                    "type": "STRING",
                    "description": (
                        "The procedure as short numbered or bulleted steps. Name the "
                        "actual tools to call and the order to call them in. Keep it "
                        "tight — a few hundred characters, not an essay."
                    ),
                },
                "triggers": {
                    "type": "STRING",
                    "description": "Comma-separated words that should bring this procedure to mind.",
                },
                "overwrite": {
                    "type": "BOOLEAN",
                    "description": (
                        "Set true ONLY when the user explicitly asked to replace an "
                        "existing skill of the same name. Leave false otherwise."
                    ),
                },
            },
            "required": ["name", "instructions"],
        },
    },
    {
        "name": "run_macro",
        "description": (
            "Runs a stored sequence of tools in one call — a saved 'morning "
            "routine', 'wind down', or a custom one the user defined. "
            "First call action='list' to see what macros exist, then action='run' "
            "with the name. Use this instead of firing the same several tools "
            "one after another when the user names a routine."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "list — show available macros | run — execute one | save — define a new one",
                },
                "name": {
                    "type": "STRING",
                    "description": "The macro name (e.g. 'morning').",
                },
                "steps": {
                    "type": "STRING",
                    "description": (
                        "For save: the steps as lines of 'tool|arg=value,arg=value'. "
                        "Example: 'weather_report|city=auto'."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "replay_session",
        "description": (
            "Shows a past conversation turn-by-turn in the content panel, read-only, "
            "so the user can see what was said or what the assistant did. Use for "
            "'what did we talk about', 'show me the last session', 'replay what you "
            "did earlier'. This makes NO changes — it only displays history."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "session_id": {
                    "type": "STRING",
                    "description": "Which session to show. Omit for the most recent.",
                },
                "from_turn": {
                    "type": "INTEGER",
                    "description": "Start at this turn number (default 1).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "permissions",
        "description": (
            "Shows or changes what the assistant is allowed to do on THIS machine. "
            "Use for 'what are you allowed to do', 'let me approve app launches', "
            "'block file deletion', 'who can use this'. Profiles: auto (just do it), "
            "confirm (ask me first), deny (never)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "list — show current permissions | set — change one",
                },
                "tool": {
                    "type": "STRING",
                    "description": "Tool name to set, e.g. 'dev_agent', 'send_message'.",
                },
                "profile": {
                    "type": "STRING",
                    "description": "auto | confirm | deny",
                },
            },
            "required": [],
        },
    },
    {
        "name": "wake_word",
        "description": (
            "Controls the wake-word privacy gate: when on, no microphone audio "
            "leaves the machine until the user says the wake phrase. Use for "
            "'turn on the wake word', 'only listen after I say Jarvis', 'privacy "
            "mode', 'stop using the wake word'. This is a privacy setting, not a "
            "routine action."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "enable | disable | status",
                },
                "phrase": {
                    "type": "STRING",
                    "description": "Optional wake phrase (default 'jarvis').",
                },
            },
            "required": [],
        },
    },
    {
        "name": "player_fullscreen",
        "description": "Toggle fullscreen for the currently open JARVIS video player.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "player_pause",
        "description": "Toggle play or pause for the currently open JARVIS video player.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "player_next_server",
        "description": "Switch the currently open JARVIS video player to its next stream server.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "selfcheck_scan",
        "description": (
            "Scan JARVIS's own source code for problems: syntax errors, broken imports, "
            "oversized files and functions, stale TODO/FIXME markers, and dead (never-"
            "imported) modules. Read-only - changes nothing. Use when the user asks "
            "JARVIS to check, inspect, or report on its own code or health."
        ),
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "selfcheck_repair",
        "description": (
            "Run a fast self-check and stage fixes only for deterministic, "
            "pre-validated Python syntax repairs. It never edits source by itself. "
            "Report unfixable findings for diagnosis; preview staged changes and "
            "get explicit user approval before calling selfcheck_apply. Use when "
            "the user asks JARVIS to find and fix its own errors."
        ),
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "selfcheck_list",
        "description": (
            "List staged self-repair proposals awaiting approval, and any source "
            "snapshots that can be restored. Read-only."
        ),
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "selfcheck_stage",
        "description": (
            "Propose a fix for a known, deterministic problem and write it to a staging "
            "area - it does NOT modify source. Currently supported: proposal_kind "
            "'syntax_docstring_quote' for a file whose header was written with one "
            "quote instead of three. Returns a proposal id that the user can preview "
            "and approve."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "proposal_kind": {"type": "STRING", "description": "syntax_docstring_quote"},
                "path": {"type": "STRING", "description": "Project-relative path of the file to fix"},
            },
            "required": ["proposal_kind", "path"],
        },
    },
    {
        "name": "selfcheck_preview",
        "description": (
            "Show the exact diff a staged self-repair proposal would apply, without "
            "applying anything. Read-only."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {"proposal_id": {"type": "STRING", "description": "Proposal id from selfcheck_stage"}},
            "required": ["proposal_id"],
        },
    },
    {
        "name": "selfcheck_apply",
        "description": (
            "Apply a staged self-repair proposal to source. This rewrites JARVIS's own "
            "code, so it requires explicit user confirmation; a snapshot is taken "
            "first and it can be undone."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {"proposal_id": {"type": "STRING", "description": "Proposal id to apply"}},
            "required": ["proposal_id"],
        },
    },
    {
        "name": "selfcheck_rollback",
        "description": (
            "Undo an applied self-repair by restoring a source snapshot. Use when the "
            "user asks to undo or revert a code change JARVIS made to itself."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {"snapshot": {"type": "STRING", "description": "Snapshot file name (see selfcheck_list)"}},
            "required": ["snapshot"],
        },
    },
    {
        "name": "define_word",
        "description": (
            "Looks up a dictionary definition, part of speech, pronunciation and "
            "example for an English word. Use when the user asks what a word "
            "means or how it is used."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {"word": {"type": "STRING", "description": "The word to define"}},
            "required": ["word"],
        },
    },
    {
        "name": "unit_convert",
        "description": (
            "Converts a value between units of the same dimension: length, mass, "
            "temperature, speed, data size, time, area, volume. Use for 'convert "
            "5 miles to km' style requests. Refuses cross-dimension conversions."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "value":    {"type": "NUMBER", "description": "The numeric value to convert"},
                "from_unit": {"type": "STRING", "description": "Source unit, e.g. 'mi', 'kg', 'c'"},
                "to_unit":   {"type": "STRING", "description": "Target unit, e.g. 'km', 'lb', 'f'"},
            },
            "required": ["value", "from_unit", "to_unit"],
        },
    },
    {
        "name": "focus_timer",
        "description": (
            "A Pomodoro-style focus timer. Use for 'start a 25 minute focus "
            "timer', 'pause the timer', 'how long is left', or to cancel it. "
            "Action: start (default) | pause | resume | status | cancel."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":  {"type": "STRING", "description": "start | pause | resume | status | cancel"},
                "minutes": {"type": "NUMBER", "description": "Duration in minutes (start action, default 25)"},
                "label":   {"type": "STRING", "description": "What the session is for, e.g. 'writing'"},
            },
            "required": [],
        },
    },
    {
        "name": "network_check",
        "description": (
            "Diagnoses internet connectivity layer by layer: raw IP reachability, "
            "DNS resolution, HTTPS reachability. Use when the user says the "
            "internet is down, a site will not load, or Wi-Fi seems broken."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "battery_report",
        "description": (
            "Reports battery percentage, charging state and estimated runtime. "
            "Use for 'how much battery do I have' or 'am I plugged in'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
]

TOOL_DECLARATIONS += [
    {
        "name": "studying",
        "description": (
            "Studying Mode: a Socratic tutor working from the user's own PDFs. "
            "Open a textbook or paper, then teach it one digestible idea at a time, "
            "each followed by ONE check-in question, with a page citation on every "
            "factual sentence. Also draws diagrams and exports flashcards and quizzes.\n"
            "ACTIONS:\n"
            "  open (pdf_path) — ingest a PDF: text, scanned pages via OCR, figures, "
            "tables and semantic passages. Do this first; every other action needs it.\n"
            "  open_document (document) — reopen an already-ingested document.\n"
            "  library — list ingested documents.\n"
            "  teach (topic?) — THE MAIN ACTION. Reads a passage and returns a "
            "STUDY BRIEF: a source excerpt, the register to use, the citation to "
            "attach, and the check-in question to ask. Expand the brief in your own "
            "voice, then STOP and wait for the answer. No topic = continue at the "
            "current position where the student is at.\n"
            "  next — advance one passage, then teach it.\n"
            "  grade (answer, topic?, model_score?) — after the student answers, "
            "score it. Returns a brief telling you to confirm, patch a gap, or "
            "re-explain one level lower. Updates the weak-spot profile.\n"
            "  difficulty (1-5) — 1 ELI5, 2 foundation, 3 undergraduate, "
            "4 graduate, 5 postgraduate. Usually automatic; use on request.\n"
            "  position (page? | direction=next|prev | chunks) — move through the book.\n"
            "  search (query) — find passages in the document.\n"
            "  outline — detected section headings with pages.\n"
            "  quote (page? | chunk_id?) — exact passage text with its citation.\n"
            "  figures (query?, page?) / show_figure (figure_id? | page?) — catalogue "
            "and display images, tables and diagrams extracted from the PDF.\n"
            "  draw (kind, code|tex, title?, explanation?) — kind='mermaid' for "
            "flowcharts/mind maps/timelines/sequence diagrams, kind='svg' for custom "
            "HTML/SVG structural drawings, kind='math' or 'latex' for typeset "
            "formulas, kind='sketch' for a coordinate plot from 'x,y;x,y;…' points. "
            "The result renders on the HUD canvas.\n"
            "  steps — walk through the last diagram node by node, highlighting each.\n"
            "  sketch_change (code, kind?) — redraw with the user's spoken change.\n"
            "  cards (cards=[{q,a,topic?,page?}]) — save flashcards; also exports "
            "Markdown and an Anki-importable CSV.\n"
            "  quiz (questions=[{q,options?,answer,topic?,page?}]) — set a quiz, or "
            "  quiz_answer (answers) — grade it and record the result.\n"
            "  export (what=session|cards|anki), save (note?), resume, status, "
            "dashboard.\n"
            "RULES: cite every factual sentence as [p.N] or [p.N › Section]. Never "
            "state something the brief's excerpt does not support. One idea and one "
            "question per turn — never a wall of text. Never invent figures or page "
            "numbers. Use this tool whenever the user is studying, revising, or asks "
            "about material from a document they uploaded."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": (
                        "open | open_document | library | teach | next | grade | difficulty | "
                        "position | search | outline | quote | figures | show_figure | draw | "
                        "steps | sketch_change | cards | quiz | quiz_answer | export | save | "
                        "resume | status | dashboard"
                    ),
                },
                "pdf_path": {"type": "STRING", "description": "Full path to the PDF (open)."},
                "document": {"type": "STRING", "description": "doc_id, title or filename of an ingested document."},
                "topic": {"type": "STRING", "description": "Concept to teach or check."},
                "mode": {"type": "STRING", "description": "Teach mode: 'next' advances a passage."},
                "answer": {"type": "STRING", "description": "The student's answer, verbatim."},
                "model_score": {"type": "NUMBER", "description": "Optional 0–1 judgement of the answer; blended with the heuristic."},
                "difficulty": {"type": "INTEGER", "description": "1 (ELI5) to 5 (postgraduate)."},
                "query": {"type": "STRING", "description": "Search text (search, figures)."},
                "page": {"type": "INTEGER", "description": "Page number."},
                "direction": {"type": "STRING", "description": "next or prev."},
                "chunks": {"type": "INTEGER", "description": "How many passages to move."},
                "chunk_id": {"type": "STRING", "description": "Passage id, e.g. c0042."},
                "limit": {"type": "INTEGER", "description": "Maximum results (search)."},
                "kind": {"type": "STRING", "description": "mermaid | svg | math | sketch."},
                "code": {"type": "STRING", "description": "Mermaid source, SVG markup, or 'x,y;x,y;…' points."},
                "tex": {"type": "STRING", "description": "LaTeX source for kind='math'."},
                "title": {"type": "STRING", "description": "Figure title."},
                "caption": {"type": "STRING", "description": "Figure caption."},
                "explanation": {"type": "STRING", "description": "Narration lines, one per node, for steps."},
                "display": {"type": "BOOLEAN", "description": "Display math (true) or inline (false)."},
                "diagram_id": {"type": "STRING", "description": "Diagram to step through."},
                "figure_id": {"type": "STRING", "description": "Asset id from figures."},
                "cards": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "q": {"type": "STRING"},
                            "a": {"type": "STRING"},
                            "topic": {"type": "STRING"},
                            "page": {"type": "INTEGER"},
                        },
                        "required": ["q", "a"],
                    },
                    "description": "Flashcards to save.",
                },
                "questions": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "q": {"type": "STRING"},
                            "options": {"type": "ARRAY", "items": {"type": "STRING"}},
                            "answer": {"type": "STRING"},
                            "topic": {"type": "STRING"},
                            "page": {"type": "INTEGER"},
                        },
                        "required": ["q", "answer"],
                    },
                    "description": "Quiz questions.",
                },
                "answers": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"},
                    "description": "The student's answers, in quiz order.",
                },
                "what": {"type": "STRING", "description": "Export target: session | cards | anki."},
                "format": {"type": "STRING", "description": "Flashcard export: markdown | anki | both."},
                "note": {"type": "STRING", "description": "Bookmark note (save)."},
                "start_page": {"type": "INTEGER", "description": "Open at this page."},
            },
            "required": ["action"],
        },
    },
]

TOOL_DECLARATIONS += [
    {
        "name": "desktop_use",
        "description": (
            "Operate a visible Windows app for an explicitly requested desktop task. "
            "Uses the Windows accessibility tree and localhost Ollama only. If the "
            "selected local model supports vision, it also sees a compact screenshot; "
            "screen data is never sent to cloud services. It refreshes "
            "the active window and accessibility controls before and after each single action, "
            "stops repeated no-change actions, and shows its immediate plan and verification. "
            "It can use the existing folder-sandboxed shell for a single command. It asks on "
            "the JARVIS approval banner before sending, purchasing, deleting, installing, "
            "bypassing a warning, or other consequential actions, and never types credentials. "
            "Use this for requests such as 'use my computer to open Settings and find sound' "
            "or 'on my screen click the Downloads tab'. Do not use for file organization; "
            "that belongs to computer_use."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "task": {"type": "STRING", "description": "Specific desktop task requested by the user"},
                "window": {"type": "STRING", "description": "Optional visible window title fragment"},
            },
            "required": ["task"],
        },
    },
    {
        "name": "computer_use",
        "description": (
            "Computer Use: act on the user's own files by planning, then running "
            "real local commands and scripts. Use this for multi-step local work "
            "expressed as one request — 'find all receipts in Downloads, name them "
            "by date, and move them to an Invoice folder', 'organise my photos by "
            "year', 'which files here changed today' — instead of issuing a "
            "step-by-step list of tool calls.\n"
            "HOW IT WORKS: a planner writes an ordered plan, an executor runs one "
            "step at a time, and a critic checks each result before continuing. "
            "Writes and machine changes are ALWAYS approved by the human on screen "
            "first; you never hold that approval.\n"
            "ACTION 'run' WITH NO dry_run EXECUTES. Without the user clearly asking "
            "you to do the work, use action='plan' and show them the plan first.\n"
            "Boundaries: it can only touch folders the user has shared, and it "
            "refuses drive-level or system-directory changes, privilege escalation, "
            "credential reads and destructive disk operations. Deleting is never "
            "proposed unless the user asked for deletion.\n"
            "ACTIONS: folders (list shared folders), share (path), unshare (path), "
            "plan (request), run (request, dry_run?), status."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "folders | share | unshare | plan | run | status",
                },
                "request": {
                    "type": "STRING",
                    "description": (
                        "The work to do, in the user's own words. Include every "
                        "detail they gave: which folder, which file type, how to "
                        "name things, where they should end up."
                    ),
                },
                "path": {
                    "type": "STRING",
                    "description": "Absolute folder path (share / unshare).",
                },
                "dry_run": {
                    "type": "BOOLEAN",
                    "description": "With action='run', only build and show the plan.",
                },
            },
            "required": ["action"],
        },
    },
]
