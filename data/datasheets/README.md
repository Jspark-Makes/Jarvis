# Verified Datasheet Index

This directory holds **human-curated, verified** pinout/electrical facts for parts
JARVIS is allowed to give wiring advice about.

`actions/identify_component.py` looks here *after* it has confidently identified a
component. If a matching `<slug>.json` file exists, JARVIS may state pinouts,
voltages and wiring. If it does not exist, JARVIS must say:

> "I do not have a verified datasheet for it, so I will not guess its pinout."

That refusal is the whole point of this folder. **Never add an entry from an
unverified source**, and never let the vision model fill this in at runtime.

## File format

One JSON file per part. The filename must be the part name lower-cased with all
non-alphanumeric runs collapsed to a single underscore (`_load_datasheet` does
this via regex). Examples:

| Part name           | Filename                       |
|---------------------|--------------------------------|
| `ESP32-WROOM-32`    | `esp32_wroom_32.json`          |
| `1N4007`            | `1n4007.json`                  |
| `220 ohm resistor`  | `220_ohm_resistor.json`        |

```json
{
  "name": "ESP32-WROOM-32",
  "source": "https://www.espressif.com/sites/default/files/documentation/esp32-wroom-32_datasheet_en.pdf",
  "verified": "2026-01-01",
  "pins": {
    "GPIO2": {"function": "GPIO / boot strap", "voltage": "3.3V logic", "notes": "..."}
  },
  "electrical": {
    "supply_min_v": 3.0,
    "supply_max_v": 3.6,
    "logic_v": 3.3
  }
}
```

`pins` must be non-empty or the entry is treated as "no datasheet" (it is not
used). Only populate fields you can cite to `source`.
