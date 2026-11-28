"""Validated scene data and model routing for the NEXUS 3D Explain workspace."""

from __future__ import annotations

import json
import math
import re
from typing import Any


GEOMETRIES = frozenset({"sphere", "box", "cylinder", "torus", "gear"})
MAX_OBJECTS = 48
_ID = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _part(
    part_id: str,
    name: str,
    geometry: str,
    position: tuple[float, float, float],
    scale: tuple[float, float, float],
    color: str,
    description: str,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "id": part_id,
        "name": name,
        "geometry": geometry,
        "position": list(position),
        "scale": list(scale),
        "color": color,
        "description": description,
        **extra,
    }


_DEMOS: dict[str, dict[str, Any]] = {
    "plant-cell": {
        "topic": "Plant cell",
        "objective": "Identify major plant-cell structures and relate their shapes to their roles.",
        "notes": "Simplified educational model; organelle sizes and positions are not to scale.",
        "narration": "Explore the main structures in a simplified plant cell.",
        "objects": [
            _part("cell-wall", "Cell wall", "sphere", (0, 0, 0), (3.4, 2.25, 1.15), "#56b78a",
                  "The rigid cellulose-rich outer layer supports and protects the plant cell.", opacity=0.16),
            _part("membrane", "Cell membrane", "sphere", (0, 0, 0), (3.18, 2.03, 1.02), "#42d5dc",
                  "A selectively permeable boundary that regulates movement into and out of the cell.", opacity=0.18),
            _part("cytoplasm", "Cytoplasm", "sphere", (0, 0, 0), (2.92, 1.78, 0.88), "#6f9ed6",
                  "The watery interior where organelles are suspended and many reactions take place.", opacity=0.12),
            _part("nucleus", "Nucleus", "sphere", (-0.65, 0.25, 0.06), (0.78, 0.68, 0.54), "#a27cff",
                  "Houses most of the cell's DNA and helps regulate gene expression."),
            _part("nucleolus", "Nucleolus", "sphere", (-0.42, 0.28, 0.5), (0.22, 0.2, 0.18), "#f0d477",
                  "A region inside the nucleus where ribosomal components are assembled."),
            _part("vacuole", "Central vacuole", "sphere", (0.7, -0.15, -0.12), (1.15, 0.94, 0.58), "#3cbdcc",
                  "A large fluid-filled compartment that stores materials and helps maintain turgor pressure.", opacity=0.38),
            _part("chloroplast-1", "Chloroplast", "sphere", (-1.88, 0.63, 0.12), (0.48, 0.25, 0.24), "#4dcb81",
                  "Converts light energy into chemical energy during photosynthesis."),
            _part("chloroplast-2", "Chloroplast", "sphere", (1.92, 0.68, 0.1), (0.48, 0.25, 0.24), "#4dcb81",
                  "Chloroplasts contain chlorophyll and are the main sites of photosynthesis."),
            _part("chloroplast-3", "Chloroplast", "sphere", (-1.95, -0.78, 0.05), (0.44, 0.24, 0.22), "#4dcb81",
                  "This simplified chloroplast shows its approximate location in the cell."),
            _part("mitochondrion-1", "Mitochondrion", "sphere", (1.95, -0.62, 0.18), (0.5, 0.27, 0.24), "#e58c60",
                  "Produces much of the cell's usable ATP through cellular respiration."),
            _part("mitochondrion-2", "Mitochondrion", "sphere", (-1.15, -1.08, 0.14), (0.42, 0.24, 0.2), "#e58c60",
                  "Mitochondria convert energy from nutrients into ATP."),
            _part("golgi", "Golgi apparatus", "torus", (0.1, 1.2, 0.2), (0.58, 0.3, 0.2), "#e4a654",
                  "Modifies, sorts and packages proteins and lipids for transport."),
            _part("ribosome", "Ribosome", "sphere", (1.18, 0.98, 0.34), (0.11, 0.11, 0.11), "#f1e7a4",
                  "Ribosomes build proteins by translating messenger RNA."),
        ],
        "steps": [
            {"title": "Protective boundary", "text": "The cell wall gives the plant cell support. Just inside it, the membrane controls exchange with the surroundings.", "focus": "cell-wall", "camera": [0, 0, 10]},
            {"title": "Control center", "text": "The nucleus stores most of the genetic instructions. The nucleolus inside it assembles ribosomal components.", "focus": "nucleus", "camera": [-1, 1, 8]},
            {"title": "Energy and storage", "text": "Chloroplasts capture light energy; mitochondria release energy from nutrients; the large vacuole stores fluid and supports the cell.", "focus": "chloroplast-1", "camera": [0, 0, 9]},
        ],
    },
    "cpu-architecture": {
        "topic": "CPU architecture",
        "objective": "Trace how a processor fetches, decodes and executes instructions.",
        "notes": "Simplified conceptual block diagram; internal layouts vary by processor family.",
        "narration": "Follow a simplified instruction path through a processor.",
        "objects": [
            _part("package", "Processor package", "box", (0, 0, -0.65), (4.4, 2.8, 0.35), "#25374a",
                  "The package protects the silicon die and connects it to the motherboard."),
            _part("alu", "Arithmetic logic unit", "box", (-1.35, 0.35, 0.1), (1.15, 0.72, 0.4), "#36b9d1",
                  "The ALU performs integer arithmetic and logical operations.",
                  pulse_speed=0.55, pulse_phase=0.5),
            _part("control-unit", "Control unit", "box", (0, 0.65, 0.1), (1.0, 0.62, 0.4), "#6688ff",
                  "Decodes instructions and coordinates data movement and execution.",
                  pulse_speed=0.55, pulse_phase=0.25),
            _part("registers", "Registers", "box", (1.36, 0.35, 0.1), (1.0, 0.72, 0.4), "#ab80e6",
                  "Very small, fast storage locations hold operands and intermediate results.",
                  pulse_speed=0.55, pulse_phase=0.75),
            _part("cache", "Cache", "box", (-1.35, -0.82, 0.1), (1.3, 0.52, 0.38), "#4ebd81",
                  "Small, fast memory keeps frequently used instructions and data near the CPU.",
                  pulse_speed=0.55, pulse_phase=0),
            _part("clock", "Clock", "cylinder", (0, -0.83, 0.1), (0.36, 0.36, 0.35), "#efb85b",
                  "A timing signal helps synchronize processor operations."),
            _part("memory-interface", "Memory interface", "box", (1.36, -0.82, 0.1), (1.18, 0.52, 0.38), "#df806f",
                  "Moves data and instructions between the processor and system memory.",
                  pulse_speed=0.55, pulse_phase=0.9),
            _part("instruction-flow", "Instruction flow", "torus", (0, 0, 0.5), (2.0, 0.95, 0.05), "#7ae7ee",
                  "The fetch-decode-execute cycle repeatedly moves instructions through coordinated CPU units.", opacity=0.5),
        ],
        "steps": [
            {"title": "Fetch", "text": "The processor fetches an instruction, often from cache, using its current instruction address.", "focus": "cache", "camera": [-2, 1, 8]},
            {"title": "Decode", "text": "The control unit interprets the instruction and determines which data and operation are needed.", "focus": "control-unit", "camera": [0, 1, 8]},
            {"title": "Execute", "text": "Registers supply operands, the ALU performs the operation, and results can be written back or sent to memory.", "focus": "alu", "camera": [1, 0, 8]},
        ],
    },
    "gear-train": {
        "topic": "Gear train",
        "objective": "Observe how meshing gears transmit rotation and change direction and speed.",
        "notes": "Idealized spur gears with tooth counts shown conceptually; friction and backlash are omitted.",
        "narration": "Watch three meshing gears transmit motion.",
        "objects": [
            _part("driver", "Driver gear · 16 teeth", "gear", (-2.25, 0, 0), (1, 1, 0.26), "#39c9db",
                  "The input gear drives the train. Its angular speed is the reference speed.", teeth=16, radius=1.0, rotation_speed=0.7),
            _part("idler", "Idler gear · 8 teeth", "gear", (-0.75, 0, 0), (0.5, 0.5, 0.26), "#f0b65f",
                  "The smaller idler reverses rotation at each mesh; an idler does not change the overall ratio between the end gears.", teeth=8, radius=0.5, rotation_speed=-1.4),
            _part("driven", "Driven gear · 16 teeth", "gear", (0.75, 0, 0), (1, 1, 0.26), "#a783ec",
                  "The output gear rotates in the same direction as the driver because motion passes through two external meshes.", teeth=16, radius=1.0, rotation_speed=0.7),
            _part("input-shaft", "Input shaft", "cylinder", (-2.25, 0, -0.32), (0.1, 0.1, 0.7), "#b3c5d2",
                  "The input shaft supplies rotation to the driver gear."),
            _part("output-shaft", "Output shaft", "cylinder", (0.75, 0, -0.32), (0.1, 0.1, 0.7), "#b3c5d2",
                  "The output shaft carries the driven gear's rotation to another mechanism."),
        ],
        "steps": [
            {"title": "Input", "text": "The driver gear supplies the motion. Its 16 teeth engage the 8-tooth idler.", "focus": "driver", "camera": [-2, 1, 8]},
            {"title": "Direction and speed", "text": "Each external gear mesh reverses direction. The smaller idler turns twice as fast as the driver.", "focus": "idler", "camera": [-0.75, 1, 7]},
            {"title": "Output", "text": "After two reversals, the output turns in the same direction as the driver. Because the end gears have equal tooth counts, their speeds match.", "focus": "driven", "camera": [1, 0, 8]},
        ],
    },
}


def validate_scene(value: Any) -> dict[str, Any]:
    """Validate bounded, data-only scene input before it reaches the renderer."""
    if not isinstance(value, dict):
        raise ValueError("Scene must be a JSON object")
    required = {"topic", "objective", "notes", "narration", "objects", "steps"}
    if set(value) != required:
        raise ValueError("Scene must contain exactly topic, objective, notes, narration, objects and steps")

    scene = dict(value)
    for key, limit in (("topic", 160), ("objective", 400), ("notes", 400), ("narration", 800)):
        text = scene[key]
        if not isinstance(text, str) or not text.strip() or len(text) > limit:
            raise ValueError(f"Invalid scene field: {key}")

    objects = scene["objects"]
    if not isinstance(objects, list) or not 1 <= len(objects) <= MAX_OBJECTS:
        raise ValueError(f"Scene must contain between 1 and {MAX_OBJECTS} objects")
    ids: set[str] = set()
    accepted = {"id", "name", "geometry", "position", "scale", "color", "description",
                "opacity", "teeth", "radius", "rotation_speed", "pulse_speed", "pulse_phase"}
    for obj in objects:
        if not isinstance(obj, dict) or not {
            "id", "name", "geometry", "position", "scale", "color", "description"
        }.issubset(obj) or set(obj) - accepted:
            raise ValueError("Each component must use the supported scene fields")
        if not isinstance(obj["id"], str) or not _ID.fullmatch(obj["id"]) or obj["id"] in ids:
            raise ValueError("Component ids must be unique, short lowercase identifiers")
        ids.add(obj["id"])
        if not isinstance(obj["name"], str) or not obj["name"].strip() or len(obj["name"]) > 80:
            raise ValueError("Component names must be 1–80 characters")
        if not isinstance(obj["geometry"], str) or obj["geometry"] not in GEOMETRIES:
            raise ValueError(f"Unsupported geometry: {obj['geometry']!r}")
        if not isinstance(obj["description"], str) or not obj["description"].strip() or len(obj["description"]) > 500:
            raise ValueError(f"Invalid component description for {obj['id']}")
        if not isinstance(obj["color"], str) or not _COLOR.fullmatch(obj["color"]):
            raise ValueError(f"Invalid component color for {obj['id']}")
        for field in ("position", "scale"):
            vector = obj[field]
            if not isinstance(vector, list) or len(vector) != 3:
                raise ValueError(f"{field} for {obj['id']} must contain 3 numbers")
            if any(type(n) not in (int, float) or not math.isfinite(n) or abs(n) > 20 for n in vector):
                raise ValueError(f"{field} for {obj['id']} contains an invalid value")
            if field == "scale" and any(n <= 0 for n in vector):
                raise ValueError(f"scale for {obj['id']} must be positive")
        if "opacity" in obj and (type(obj["opacity"]) not in (int, float)
                                 or not math.isfinite(obj["opacity"])
                                 or not 0.08 <= obj["opacity"] <= 1):
            raise ValueError(f"Invalid opacity for {obj['id']}")
        if "pulse_speed" in obj and (type(obj["pulse_speed"]) not in (int, float)
                                     or not math.isfinite(obj["pulse_speed"])
                                     or not 0.1 <= obj["pulse_speed"] <= 2):
            raise ValueError(f"Invalid pulse speed for {obj['id']}")
        if "pulse_phase" in obj and (type(obj["pulse_phase"]) not in (int, float)
                                     or not math.isfinite(obj["pulse_phase"])
                                     or not 0 <= obj["pulse_phase"] <= 1):
            raise ValueError(f"Invalid pulse phase for {obj['id']}")
        if obj["geometry"] == "gear":
            teeth = obj.get("teeth")
            radius = obj.get("radius")
            speed = obj.get("rotation_speed")
            if type(teeth) is not int or not 6 <= teeth <= 64:
                raise ValueError(f"Invalid gear tooth count for {obj['id']}")
            if type(radius) not in (int, float) or not math.isfinite(radius) or not 0.2 <= radius <= 3:
                raise ValueError(f"Invalid gear radius for {obj['id']}")
            if type(speed) not in (int, float) or not math.isfinite(speed) or abs(speed) > 4:
                raise ValueError(f"Invalid gear rotation speed for {obj['id']}")

    steps = scene["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 8:
        raise ValueError("Scene must contain between 1 and 8 explanation steps")
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"title", "text", "focus", "camera"}:
            raise ValueError("Each explanation step must have title, text, focus and camera")
        if not isinstance(step["title"], str) or not step["title"].strip() or len(step["title"]) > 80:
            raise ValueError("Invalid explanation step title")
        if not isinstance(step["text"], str) or not step["text"].strip() or len(step["text"]) > 500:
            raise ValueError("Invalid explanation step text")
        if not isinstance(step["focus"], str):
            raise ValueError("Explanation step focus must be a component id or empty string")
        if step["focus"] and step["focus"] not in ids:
            raise ValueError("Explanation step references an unknown component")
        camera = step["camera"]
        if not isinstance(camera, list) or len(camera) != 3 or any(
            type(n) not in (int, float) or not math.isfinite(n) or abs(n) > 20 for n in camera
        ):
            raise ValueError("Explanation camera must contain 3 finite coordinates")
    return scene


def demo_scene(name: str) -> dict[str, Any]:
    """Return a fresh copy of one of the three deterministic, reviewed demos."""
    try:
        value = json.loads(json.dumps(_DEMOS[name]))
    except KeyError as exc:
        raise ValueError(f"Unknown 3D demonstration: {name}") from exc
    return validate_scene(value)


def _decode_scene(text: str) -> dict[str, Any]:
    source = text.strip()
    if source.startswith("```"):
        source = re.sub(r"^```(?:json)?\s*|\s*```$", "", source, flags=re.IGNORECASE)
    start = source.find("{")
    if start < 0:
        raise ValueError("The model did not return a JSON scene")
    decoder = json.JSONDecoder(parse_constant=lambda x: (_ for _ in ()).throw(
        ValueError(f"Invalid JSON number: {x}")))
    value, _ = decoder.raw_decode(source[start:])
    return validate_scene(_normalize_scene(value))


def _normalize_scene(value: Any) -> dict[str, Any]:
    """Canonicalize common small-model JSON variations, then validate strictly."""
    if not isinstance(value, dict):
        raise ValueError("The model scene must be a JSON object")

    raw = {str(key).strip().lower().replace("-", "_"): item for key, item in value.items()}
    objects = raw.get("objects", raw.get("object", raw.get("components", raw.get("parts"))))
    if isinstance(objects, dict):
        objects = [objects]
    if not isinstance(objects, list):
        raise ValueError("The model scene must include an objects array")

    palette = {
        "blue": "#4b9ee8", "light blue": "#70bde8", "red": "#e87866",
        "green": "#55c78f", "purple": "#a682e8", "orange": "#e99b5b",
        "yellow": "#e6c45f", "cyan": "#48d2dc", "white": "#e7edf2",
        "gray": "#91a4b2", "grey": "#91a4b2", "pink": "#df83b4",
        "gold": "#e6b958", "brown": "#aa8060",
    }

    def vector(item: Any, label: str) -> list[float]:
        if isinstance(item, dict) and all(axis in item for axis in ("x", "y", "z")):
            item = [item["x"], item["y"], item["z"]]
        if type(item) in (int, float):
            item = [item, item, item] if label == "scale" else None
        if not isinstance(item, list) or len(item) != 3:
            raise ValueError(f"The model returned an invalid {label} vector")
        if any(type(number) not in (int, float) or not math.isfinite(number) for number in item):
            raise ValueError(f"The model returned a non-finite {label} vector")
        return list(item)

    normalized_objects: list[dict[str, Any]] = []
    id_aliases: dict[str, str] = {}
    used_ids: set[str] = set()
    for index, item in enumerate(objects):
        if not isinstance(item, dict):
            raise ValueError("The model returned a non-object component")
        part = {str(key).strip().lower().replace("-", "_"): entry for key, entry in item.items()}
        name = str(part.get("name") or part.get("label") or "").strip()
        if not name:
            raise ValueError("The model returned a component without a name")
        raw_id = str(part.get("id") or name).lower()
        part_id = re.sub(r"[^a-z0-9_-]+", "-", raw_id).strip("-_")
        if not part_id or not part_id[0].isalpha():
            part_id = f"part-{part_id or index + 1}"
        if not part_id[0].islower():
            part_id = part_id[0].lower() + part_id[1:]
        base_id = part_id[:40]
        suffix = 2
        while part_id in used_ids:
            tail = f"-{suffix}"
            part_id = base_id[:40 - len(tail)] + tail
            suffix += 1
        used_ids.add(part_id)
        id_aliases[raw_id] = part_id
        id_aliases[name.lower()] = part_id

        geometry = str(part.get("geometry") or part.get("shape") or "").strip().lower()
        geometry = {"cube": "box", "ring": "torus"}.get(geometry, geometry)
        color = str(part.get("color") or "").strip().lower()
        color = palette.get(color, color)
        normalized = {
            "id": part_id,
            "name": name,
            "geometry": geometry,
            "position": vector(part.get("position"), "position"),
            "scale": vector(part.get("scale", 1), "scale"),
            "color": color,
            "description": str(part.get("description") or part.get("explanation") or
                               f"{name}, shown as part of {raw.get('topic') or 'this educational model'}."),
        }
        for field in ("opacity", "teeth", "radius", "rotation_speed",
                      "pulse_speed", "pulse_phase"):
            if field in part:
                normalized[field] = part[field]
        normalized_objects.append(normalized)

    def focus_id(value: Any) -> str:
        focus = str(value or "").strip()
        if focus in id_aliases:
            return id_aliases[focus]
        focus_slug = re.sub(r"[^a-z0-9]+", "-", focus.lower()).strip("-")
        if focus_slug in used_ids:
            return focus_slug
        focus_tokens = {token.rstrip("s") for token in focus_slug.split("-") if token}
        matches = [
            part["id"] for part in normalized_objects
            if focus_tokens and focus_tokens.issubset({
                token.rstrip("s") for token in re.sub(
                    r"[^a-z0-9]+", "-", part["name"].lower()).strip("-").split("-")
            })
        ]
        return matches[0] if len(matches) == 1 else ""

    camera_presets = {
        "wide": [0, 0, 10], "front": [0, 0, 9], "close-up": [0, 0, 7],
        "closeup": [0, 0, 7], "isometric": [6, 5, 9], "top": [0, 9, 0],
        "side": [9, 0, 0],
    }
    raw_steps = raw.get("steps", raw.get("explanation_steps", []))
    if not isinstance(raw_steps, list):
        raise ValueError("The model returned an invalid explanation steps array")
    steps = []
    for item in raw_steps:
        if not isinstance(item, dict):
            raise ValueError("The model returned an invalid explanation step")
        step = {str(key).strip().lower().replace("-", "_"): entry for key, entry in item.items()}
        camera = step.get("camera", [0, 0, 9])
        if isinstance(camera, str):
            camera = camera_presets.get(camera.strip().lower())
            if camera is None:
                raise ValueError("The model returned an unsupported camera preset")
        steps.append({
            "title": step.get("title"),
            "text": step.get("text") or step.get("explanation"),
            "focus": focus_id(step.get("focus")),
            "camera": vector(camera, "camera"),
        })

    topic = str(raw.get("topic") or raw.get("title") or "").strip()
    objective = str(raw.get("objective") or
                    f"Identify the main parts of {topic} and understand how they relate.").strip()
    notes = str(raw.get("notes") or raw.get("accuracy_notes") or
                "Simplified educational model; geometry and scale may not match the real object.").strip()
    narration = str(raw.get("narration") or f"This scene introduces {topic}.").strip()
    return {
        "topic": topic,
        "objective": objective,
        "notes": notes,
        "narration": narration,
        "objects": normalized_objects,
        "steps": steps,
    }


def generate_scene(topic: str, router=None) -> dict[str, Any]:
    """Ask the configured router for bounded scene JSON, preferring local models."""
    topic = str(topic or "").strip()
    if not topic or len(topic) > 500:
        raise ValueError("Ask a question between 1 and 500 characters long")
    if router is None:
        from intelligence.router import ModelRouter
        router = ModelRouter()
    from intelligence.types import ChatRequest, Message

    request = ChatRequest(
        system=(
            "You are an educational visualization planner. Return one JSON object only, "
            "with exactly these fields: topic, objective, notes, narration, objects, steps. "
            "Each object has id, name, geometry, position, scale, color, description; geometry "
            "must be sphere, box, cylinder, torus or gear. A gear also needs integer teeth (6-64), "
            "radius (0.2-3), rotation_speed (-4 to 4). Position and scale are 3-number arrays; "
            "scale values are positive and <=20. Color is #RRGGBB. Optional opacity is 0.08-1, "
            "pulse_speed is 0.1-2, and pulse_phase is 0-1. "
            "Use 4-14 purposeful objects and 3-6 progressive teaching steps. Each step has "
            "title, text, focus (an object id or empty string), camera (3 finite numbers). "
            "Describe how parts connect or cause the next event, use concrete scale/direction "
            "cues, and avoid duplicate decorative parts. Keep names and explanations educational. "
            "No markdown, code, HTML, scripts or extra fields. Clearly label simplifications."
        ),
        messages=(Message(role="user", content=f"Create an accurate, simple 3D teaching scene for: {topic}"),),
        temperature=0.15,
        max_tokens=3000,
        needs=frozenset({"chat"}),
        privacy="prefer_local",
        complexity="medium",
    )
    result = router.complete(request)
    try:
        scene = _decode_scene(result.text)
    except ValueError as first_error:
        # Local models can stop mid-object or drift from the schema. Ask once
        # for a smaller, valid replacement instead of sending malformed JSON
        # to the UI. Keep this bounded so a broken model cannot cause a retry
        # loop or an unnecessarily long wait.
        repair_request = ChatRequest(
            system=(request.system + " Return a compact result with exactly 4 objects and 3 steps. "
                    "Ensure every JSON string and array is closed; output JSON only."),
            messages=(Message(
                role="user",
                content=(f"The previous scene for {topic!r} was incomplete or invalid. "
                         "Generate a concise valid replacement. Do not explain the error."),
            ),),
            temperature=0.1,
            max_tokens=1800,
            needs=request.needs,
            privacy=request.privacy,
            complexity=request.complexity,
        )
        try:
            result = router.complete(repair_request)
            scene = _decode_scene(result.text)
        except ValueError as second_error:
            raise ValueError(
                "The model returned incomplete or invalid 3D scene data twice. "
                "Try the reviewed demo or make the topic shorter."
            ) from second_error
    return {"ok": True, "scene": scene, "provider": result.provider,
            "model": result.model, "latency_s": result.latency_s}


def answer_component(topic: str, component: str, description: str, question: str,
                     router=None) -> dict[str, Any]:
    """Answer a focused follow-up through the shared model router."""
    topic = str(topic or "")[:160]
    component = str(component or "")[:80]
    description = str(description or "")[:500]
    question = str(question or "").strip()
    if not question or len(question) > 500:
        raise ValueError("Ask a question between 1 and 500 characters long")
    if router is None:
        from intelligence.router import ModelRouter
        router = ModelRouter()
    from intelligence.types import ChatRequest, Message

    result = router.complete(ChatRequest(
        system="Answer as a concise, accurate science and technology tutor. If a model is simplified, say so.",
        messages=(Message(
            role="user",
            content=f"Topic: {topic}\nSelected component: {component}\nKnown explanation: {description}\nQuestion: {question}",
        ),),
        temperature=0.25,
        max_tokens=600,
        privacy="prefer_local",
        complexity="low",
    ))
    return {"ok": True, "answer": result.text, "provider": result.provider,
            "model": result.model, "latency_s": result.latency_s}
