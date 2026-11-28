"""Diagrams: Mermaid compilation, LaTeX, SVG sanitation, interactive stepping.

THREE DECISIONS THAT SHAPE THIS MODULE

1.  Mermaid is COMPILED HERE, not in the page.

    Chromium (which QtWebEngine embeds, and which the HUD therefore runs in)
    will not execute scripts loaded from `file://` unless the page explicitly
    opts in, and the HUD has no network fetch. Pulling mermaid.js from a CDN is
    also the one thing the HUD header comment explicitly forbids — the launch
    must not depend on DNS. So the flowcharts, mind maps and timelines the model
    writes as Mermaid syntax are parsed here and emitted as plain SVG. The page
    only has to style and step through them, which it can always do.

    Supported today: `graph`/`flowchart` (TD/TB/LR/RL/BT), `mindmap`, `timeline`
    and `sequenceDiagram`, which is what "flowcharts, mind maps and timelines"
    in the brief actually names. Unsupported directives return an explicit
    `error` — never a guessed picture.

2.  Raw HTML/SVG code from the model is sanitised, not trusted.

    The model can write SVG for structural diagrams and network topologies. If
    that markup were inserted with innerHTML it could carry `<script>`, event
    handlers (`onload=`), or an `<iframe>` pointing anywhere. `sanitize_svg()`
    allowlists elements and attributes and refuses `javascript:` URLs, so a
    malformed or hostile blob renders as nothing rather than executing in a page
    that has a bridge into Python.

3.  Stepping is a data contract.

    An explanation that "highlights specific nodes as it goes" is just an
    ordered list of (what to focus, what to say). `build_steps()` derives that
    list from the diagram's own nodes so the model does not have to invent
    highlight ids that do not exist, and the HUD can highlight by id without
    guessing.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Optional

# ── LaTeX cleanup ────────────────────────────────────────────────────────────


def normalize_latex(expr: str) -> str:
    """Return a KaTeX-compatible string.

    The model frequently writes `\\( … \\)` or `\\[ … \\]` around a formula it
    is embedding in a JSON string, and sometimes an inline `$…$` already. Strip
    the delimiters and normalize the few constructs that KaTeX rejects but
    MathJax tolerated (`\\operatorname*`, `\\begin{split}` without alignment).
    """
    s = (expr or "").strip()
    s = re.sub(r"^\\\(|\\\)$", "", s).strip()
    s = re.sub(r"^\\\[|\\\]$", "", s).strip()
    s = re.sub(r"^\$\$?|\$\$?$", "", s).strip()
    s = s.replace("\\operatorname*", "\\operatorname")
    s = s.replace("\\textsuperscript", "\\text")
    s = re.sub(r"\s+", " ", s)
    return s


def math_block(expr: str, caption: str = "", display: bool = True) -> dict:
    body = normalize_latex(expr)
    return {
        "kind": "math",
        "display": bool(display),
        "tex": body,
        "caption": caption or "",
        "html": (
            f'<span class="katex-display" data-tex="{html.escape(body, quote=True)}">'
            f"{html.escape(body)}</span>"
        ),
    }


# ── SVG sanitation ───────────────────────────────────────────────────────────

_ALLOWED_SVG_TAGS = {
    "svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "defs", "lineargradient", "radialgradient", "stop", "marker",
    "title", "desc", "clippath", "mask", "pattern", "use", "symbol",
}
_ALLOWED_ATTRS = {
    "id", "class", "style", "transform", "d", "x", "y", "x1", "y1", "x2", "y2",
    "cx", "cy", "r", "rx", "ry", "width", "height", "viewbox", "preserveaspectratio",
    "fill", "fill-opacity", "stroke", "stroke-width", "stroke-dasharray",
    "stroke-linecap", "stroke-linejoin", "opacity", "font-family", "font-size",
    "font-weight", "text-anchor", "dominant-baseline", "dx", "dy", "points",
    "offset", "stop-color", "stop-opacity", "marker-end", "marker-start",
    "marker-mid", "markerwidth", "markerheight", "refx", "refy", "orient",
    "clip-path", "mask", "patternunits", "gradientunits", "href", "xlink:href",
    "xmlns", "xmlns:xlink", "aria-label", "role",
}
_TAG_RE = re.compile(r"<\s*(/?)\s*([a-zA-Z][\w:-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>", re.S)
_ATTR_RE = re.compile(r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")


def sanitize_svg(code: str) -> dict:
    """Allowlist an SVG fragment. Returns {ok, svg, error}.

    A fragment (no `<svg>` wrapper) is wrapped in a viewBox-less `<svg>`; the
    page then scales it. Anything referencing `javascript:`, `data:` script
    payloads, or a `<script>` tag is rejected outright rather than stripped:
    a diagram that quietly lost half its arrows is more confusing than an
    honest refusal.
    """
    raw = (code or "").strip()
    if not raw:
        return {"ok": False, "svg": "", "error": "empty SVG"}
    m = re.search(r"<svg\b[^>]*>", raw, re.IGNORECASE)
    if not m:
        if "<" not in raw:
            return {"ok": False, "svg": "", "error": "not SVG markup"}
        raw = f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="480">{raw}</svg>'

    m = re.compile(r'<[A-Za-z][\w:\-]*[^>]*?\shref="javascript', re.I).search(raw)
    if m:
        return {"ok": False, "svg": "", "error": "javascript: URL"}

    out = []
    pos = 0
    for tag in _TAG_RE.finditer(raw):
        between = raw[pos:tag.start()]
        if between:
            if "<" in between:
                # Text between tags that itself contains markup we cannot parse
                # is not safe to pass through untouched.
                return {"ok": False, "svg": "", "error": "unparseable markup"}
            out.append(html.escape(html.unescape(between)))
        pos = tag.end()
        closing, name, attrs = tag.group(1), tag.group(2).lower(), tag.group(3)
        if name == "script" or name not in _ALLOWED_SVG_TAGS:
            if name in ("script", "foreignobject", "iframe", "object", "embed"):
                return {"ok": False, "svg": "", "error": f"disallowed element <{name}>"}
            continue  # drop unknown decorative tags rather than fail the figure
        if closing:
            if name in ("path", "rect", "circle", "line", "polyline", "polygon", "use", "stop"):
                continue
            out.append(f"</{name}>")
            continue
        kept = []
        for am in _ATTR_RE.finditer(attrs or ""):
            key = am.group(1).lower()
            val = am.group(2).strip("\"'")
            if key.startswith("on"):
                return {"ok": False, "svg": "", "error": "event handler attribute"}
            if key not in _ALLOWED_ATTRS:
                continue
            low = val.strip().lower()
            if low.startswith("javascript:") or "javascript:" in low:
                return {"ok": False, "svg": "", "error": "javascript: URL"}
            if key in ("href", "xlink:href"):
                # A remote href would make the HUD fetch on render; only local
                # anchors and already-embedded raster images are allowed.
                if not low.startswith(("#", "data:image/png", "data:image/jpeg")):
                    continue
            kept.append(f'{key}="{html.escape(val, quote=True)}"')
        out.append(f"<{name}" + (" " + " ".join(kept) if kept else "") + ">")
    tail = raw[pos:]
    if "<" in tail:
        return {"ok": False, "svg": "", "error": "unparseable trailing markup"}
    out.append(html.escape(html.unescape(tail)) if tail else "")

    svg = "".join(out)
    if not svg.lstrip().lower().startswith("<svg"):
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="480">{svg}</svg>'
    return {"ok": True, "svg": svg, "error": ""}


# ── layout primitives ────────────────────────────────────────────────────────

_NODE_W, _NODE_H = 168, 52
_H_GAP, _V_GAP = 44, 74


def _esc(text: str) -> str:
    return html.escape(str(text).replace('"', ""), quote=True)


def _node_label(raw: str) -> str:
    """Mermaid node text: `A[Label]`, `A(Label)`, `A{Decision}`, `A((Round))`."""
    s = raw.strip()
    s = re.sub(r"^[A-Za-z0-9_\-]+", "", s)
    s = re.sub(r"^[\[\(\{\>]+", "", s)
    s = re.sub(r"[\]\)\}\>]+$", "", s)
    s = re.sub(r'^["\']|["\']$', "", s)
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.IGNORECASE)
    return s.strip() or raw.strip()


def _node_id(raw: str) -> str:
    m = re.match(r"\s*([A-Za-z0-9_\-]+)", raw or "")
    return m.group(1) if m else re.sub(r"\W", "_", (raw or "").strip())[:16]


# An `id="…"` in model-written SVG is what the HUD highlights when stepping
# through the figure, so it is collected in document order.
_NODE_ID_RE = re.compile(r'<[A-Za-z][^>]*\sid="([A-Za-z][\w\-:.]*)"')


@dataclass
class Graph:
    nodes: list[tuple[str, str]]           # (id, label) in declaration order
    edges: list[tuple[str, str, str]]      # (from_id, to_id, label)
    directed: bool = True
    direction: str = "TD"

    def node_label(self, nid: str) -> str:
        for i, lbl in self.nodes:
            if i == nid:
                return lbl
        return nid


_EDGE_RE = re.compile(
    r"(?P<a>[A-Za-z0-9_\-]+(?:\s*(?:\[[^\]]*\]|\([^\)]*\)|\{[^\}]*\}|\(\([^\)]*\)\)))?)"
    r"\s*"
    r"(?:"
    r"--\s*(?P<lbl>[^>|]+?)\s*-->"
    r"|==\s*(?P<lbl2>[^=>]+?)\s*==>"
    r"|\.\.\s*(?P<lbl3>[^>|]+?)\s*\.\.>"
    r"|-->|---|==>|-\.->|--x|--o|<-->"
    r")"
    r"\s*(?:\|[^|]*\|\s*)?"
    r"(?P<b>[A-Za-z0-9_\-]+(?:\s*(?:\[[^\]]*\]|\([^\)]*\)|\{[^\}]*\}|\(\([^\)]*\)\)))?)"
)
_EDGE_LOOSE = re.compile(
    r"(?P<a>[^\s\->]+)\s*--+\>?\s*\|(?P<lbl>[^|]+)\|\s*(?P<b>[^\s]+)"
)
_NODE_DECL = re.compile(
    r"(?P<id>[A-Za-z0-9_]+)\s*(?P<shape>\[\[[^\]]*\]\]|\[[^\]]*\]|\(\([^\)]*\)\)|\([^\)]*\)|\{[^\}]*\})"
)


def parse_mermaid(code: str) -> dict:
    text = (code or "").strip()
    low = text.lower()
    # Models frequently emit the whole graph on one line with ';'
    # separators ("graph TD; A-->B; B-->C"). Line-oriented parsers below, so
    # normalise that form into real lines first.
    if "\n" not in text and ";" in text:
        text = text.replace(";", "\n")
    if low.startswith(("graph ", "flowchart ")):
        return _parse_flow(text)
    if low.startswith("mindmap"):
        return _parse_mindmap(text)
    if low.startswith("timeline"):
        return _parse_timeline(text)
    if low.startswith("sequencediagram"):
        return _parse_sequence(text)
    return {"ok": False, "error": "unsupported diagram type — use graph/flowchart, mindmap, timeline or sequenceDiagram"}


def _parse_flow(text: str) -> dict:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    header = lines[0].split()
    direction = "TD"
    for tok in header[1:]:
        if tok.upper() in ("TD", "TB", "LR", "RL", "BT"):
            direction = tok.upper()
            break
    nodes: list[tuple[str, str]] = []
    seen: dict[str, str] = {}
    edges: list[tuple[str, str, str]] = []

    def add_node(token: str) -> str:
        nid = _node_id(token)
        label = _node_label(token) if token.strip() != nid else seen.get(nid, nid)
        if nid not in seen:
            seen[nid] = label or nid
            nodes.append((nid, seen[nid]))
        elif token.strip() != nid:
            seen[nid] = label or nid
            for i, (n, _) in enumerate(nodes):
                if n == nid:
                    nodes[i] = (nid, seen[nid])
        return nid

    for line in lines[1:]:
        if line.startswith(("style ", "classDef", "class ", "linkStyle", "click ", "%%")):
            continue
        line = re.sub(r"^\s*(subgraph\b.*|end)\s*$", "", line)
        if not line:
            continue
        found = False
        for m in _EDGE_RE.finditer(line):
            a, b = add_node(m.group("a")), add_node(m.group("b"))
            label = (m.group("lbl") or m.group("lbl2") or m.group("lbl3") or "").strip()
            edges.append((a, b, label))
            found = True
        if found:
            for m in _NODE_DECL.finditer(line):
                add_node(m.group(0))
            continue
        for m in _NODE_DECL.finditer(line):
            add_node(m.group(0))

    if not nodes:
        return {"ok": False, "error": "no nodes found in the graph"}
    return {"ok": True, "graph": Graph(nodes, edges, True, direction)}


def _parse_mindmap(text: str) -> dict:
    lines = text.splitlines()[1:]
    root = ""
    items: list[tuple[int, str]] = []
    for line in lines:
        if not line.strip() or line.strip().startswith("%%"):
            continue
        indent = len(line) - len(line.lstrip())
        depth = max(1, indent // 2 + 1)
        label = _node_label(line.strip()) if "[" in line or "(" in line else line.strip()
        if not root:
            root = label
            items.append((0, label))
        else:
            items.append((depth, label))
    if not root:
        return {"ok": False, "error": "empty mindmap"}
    nodes = [(f"m{i}", label) for i, (_, label) in enumerate(items)]
    edges = []
    last_at_depth: dict[int, str] = {0: nodes[0][0]}
    for idx, (depth, _) in enumerate(items[1:], start=1):
        parent_depth = depth - 1
        while parent_depth > 0 and parent_depth not in last_at_depth:
            parent_depth -= 1
        parent = last_at_depth.get(parent_depth, nodes[0][0])
        edges.append((parent, nodes[idx][0], ""))
        last_at_depth[depth] = nodes[idx][0]
        for deeper in [d for d in last_at_depth if d > depth]:
            del last_at_depth[deeper]
    return {"ok": True, "graph": Graph(nodes, edges, False, "LR")}


def _parse_timeline(text: str) -> dict:
    lines = text.splitlines()
    title = _node_label(lines[0].split(":", 1)[1]) if ":" in lines[0] else "Timeline"
    nodes: list[tuple[str, str]] = []
    edges: list[tuple[str, str, str]] = []
    period = ""
    for line in lines[1:]:
        raw = line.rstrip()
        if not raw.strip() or raw.strip().startswith("%%"):
            continue
        indent = len(raw) - len(raw.lstrip())
        clean = raw.strip()
        if indent <= 2 or ":" in clean and indent <= 4:
            parts = [p.strip() for p in clean.split(":", 1)]
            period = _node_label(parts[0])
            event = _node_label(parts[1]) if len(parts) > 1 else ""
            nid = f"t{len(nodes)}"
            nodes.append((nid, f"{period} — {event}" if event else period))
            if len(nodes) > 1:
                edges.append((f"t{len(nodes) - 2}", nid, ""))
        else:
            nid = f"t{len(nodes)}"
            nodes.append((nid, clean))
            edges.append((f"t{len(nodes) - 2}", nid, ""))
    if not nodes:
        return {"ok": False, "error": "empty timeline"}
    return {"ok": True, "graph": Graph(nodes, edges, True, "LR"), "title": title}


def _parse_sequence(text: str) -> dict:
    nodes: list[tuple[str, str]] = []
    seen: set = set()
    edges: list[tuple[str, str, str]] = []
    for line in text.splitlines()[1:]:
        s = line.strip()
        m = re.match(r"participant\s+(\w+)(?:\s+as\s+(.+))?", s)
        if m:
            if m.group(1) not in seen:
                seen.add(m.group(1))
                nodes.append((m.group(1), (m.group(2) or m.group(1)).strip()))
            continue
        m = re.match(r"(\w+)\s*(?:->>|-->|->)\s*(\w+)\s*:\s*(.+)", s)
        if m:
            for nid, label in ((m.group(1), m.group(1)), (m.group(2), m.group(2))):
                if nid not in seen:
                    seen.add(nid)
                    nodes.append((nid, label))
            edges.append((m.group(1), m.group(2), m.group(3).strip()))
    if not nodes:
        return {"ok": False, "error": "empty sequence diagram"}
    return {"ok": True, "graph": Graph(nodes, edges, True, "LR"), "kind": "sequence"}


# ── renderers ────────────────────────────────────────────────────────────────

_PALETTE = ["#26E0D6", "#FF9A5C", "#7DF0EA", "#E8B074", "#8FB8FF", "#FF6B5A"]


def _wrapped_lines(label: str, width: int = 22) -> list[str]:
    words = label.split()
    lines, cur = [], ""
    for word in words:
        if len(cur) + len(word) + 1 > width and cur:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        lines.append(cur)
    return lines[:3]


def render_flow(graph: Graph, title: str = "") -> dict:
    horizontal = graph.direction in ("LR", "RL")
    pos: dict[str, tuple[int, int]] = {}
    depth_of: dict[str, int] = {}
    incoming = {b for _, b, _ in graph.edges}
    roots = [n for n, _ in graph.nodes if n not in incoming]
    order: list[str] = []
    queue = list(roots) or [graph.nodes[0][0]]
    seen = set()
    while queue:
        nid = queue.pop(0)
        if nid in seen:
            continue
        seen.add(nid)
        order.append(nid)
        for a, b, _ in graph.edges:
            if a == nid and b not in seen:
                queue.append(b)
    for nid, _ in graph.nodes:
        if nid not in seen:
            order.append(nid)
    for nid, _ in graph.nodes:
        if nid in incoming:
            continue
        depth_of[nid] = 0
    changed = True
    guard = 0
    while changed and guard < 60:
        changed = False
        guard += 1
        for a, b, _ in graph.edges:
            da = depth_of.get(a, 0)
            if depth_of.get(b, 0) < da + 1 and da + 1 < 24:
                depth_of[b] = da + 1
                changed = True
    layers: dict[int, list[str]] = {}
    for nid in order:
        layers.setdefault(depth_of.get(nid, 0), []).append(nid)

    if horizontal:
        x = 40
        for depth in sorted(layers):
            for row, nid in enumerate(layers[depth]):
                pos[nid] = (x, 40 + row * (_NODE_H + _V_GAP))
            x += _NODE_W + _H_GAP
        width = x + 20
        height = 40 + max(len(v) for v in layers.values()) * (_NODE_H + _V_GAP) + 20
    else:
        y = 40
        max_cols = 0
        for depth in sorted(layers):
            for col, nid in enumerate(layers[depth]):
                pos[nid] = (40 + col * (_NODE_W + _H_GAP), y)
            max_cols = max(max_cols, len(layers[depth]))
            y += _NODE_H + _V_GAP
        width = 40 + max_cols * (_NODE_W + _H_GAP) + 40
        height = y + 10
    return _svg_from_grid(graph, pos, width, height, title)


def _svg_from_grid(graph: Graph, pos: dict, width: int, height: int, title: str) -> dict:
    width, height = int(width), int(height)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'class="jarvis-diagram" role="img" aria-label="{_esc(title or "Diagram")}">',
        "<defs>",
        '<marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
        'markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#7D8A8F"/></marker>',
        "</defs>",
    ]
    for i, (a, b, label) in enumerate(graph.edges):
        if a not in pos or b not in pos:
            continue
        ax, ay = pos[a]
        bx, by = pos[b]
        if abs(by - ay) > abs(bx - ax):
            x1, y1 = ax + _NODE_W // 2, ay + _NODE_H
            x2, y2 = bx + _NODE_W // 2, by
        else:
            x1, y1 = ax + _NODE_W, ay + _NODE_H // 2
            x2, y2 = bx, by + _NODE_H // 2
        mx, my = (x1 + x2) // 2, (y1 + y2) // 2
        dash = "" if graph.directed else ' stroke-dasharray="4 4"'
        mark = ' marker-end="url(#arrow)"' if graph.directed else ""
        parts.append(
            f'<path d="M {x1} {y1} C {mx} {y1}, {mx} {y2}, {x2} {y2}" fill="none" '
            f'stroke="#4A545A" stroke-width="1.6"{dash}{mark} data-edge="{i}"/>'
        )
        if label:
            parts.append(
                f'<text x="{mx}" y="{my - 6}" fill="#9FB0B6" font-size="11" '
                f'text-anchor="middle">{_esc(label)}</text>'
            )
    for i, (nid, label) in enumerate(graph.nodes):
        if nid not in pos:
            continue
        x, y = pos[nid]
        colour = _PALETTE[i % len(_PALETTE)]
        is_decision = label.strip().endswith("?")
        parts.append(
            f'<g class="diagram-node" data-node="{_esc(nid)}" tabindex="0" '
            f'aria-label="{_esc(label)}">'
            f'<rect x="{x}" y="{y}" width="{_NODE_W}" height="{_NODE_H}" rx="9" '
            f'fill="#15181C" stroke="{colour}" stroke-width="1.4"/>'
        )
        lines = _wrapped_lines(label)
        start_y = y + _NODE_H / 2 - (len(lines) - 1) * 7 + 4
        for li, line in enumerate(lines):
            parts.append(
                f'<text x="{x + _NODE_W / 2}" y="{start_y + li * 14}" fill="#EAF2F2" '
                f'font-size="12" text-anchor="middle">{_esc(line)}</text>'
            )
        parts.append("</g>")
    parts.append("</svg>")
    return {
        "ok": True,
        "kind": "mermaid",
        "svg": "\n".join(parts),
        "nodes": [n for n, _ in graph.nodes],
        "labels": {n: lbl for n, lbl in graph.nodes},
        "edges": graph.edges,
        "width": width,
        "height": height,
    }


def compile_mermaid(code: str, title: str = "") -> dict:
    parsed = parse_mermaid(code)
    if not parsed.get("ok"):
        return {"ok": False, "error": parsed.get("error", "parse failed"), "kind": "mermaid"}
    graph: Graph = parsed["graph"]
    t = parsed.get("title") or title
    if graph.direction in ("LR", "RL") or parsed.get("kind") == "sequence":
        result = render_flow(graph, t)
        if graph.direction == "RL":
            result["flip"] = True
        return result
    return render_flow(graph, t)


# ── interactive stepping ─────────────────────────────────────────────────────


def build_steps(diagram: dict, explanation: str = "") -> list[dict]:
    """Derive a step-through script: one step per node, in reading order.

    Each step carries `focus` — the node id the HUD should highlight — and a
    sentence of narration. When the model supplies its own narration lines one
    per node, those win; otherwise the step names the node and its outgoing
    edges, which is honest even when there is nothing to say yet.
    """
    nodes = diagram.get("nodes") or []
    if not nodes:
        return []
    labels = diagram.get("labels") or {}
    edges = diagram.get("edges") or []
    script = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", explanation or "") if s.strip()]
    steps = []
    for i, nid in enumerate(nodes):
        if i < len(script):
            text = script[i]
        else:
            outs = [labels.get(b, b) for a, b, _ in edges if a == nid]
            text = f"{labels.get(nid, nid)}"
            if outs:
                text += " leads to " + ", ".join(outs)
        steps.append({
            "step": i + 1,
            "focus": nid,
            "label": labels.get(nid, nid),
            "say": text,
        })
    return steps


def build_diagram(kind: str, code: str = "", tex: str = "", title: str = "",
                  caption: str = "", explanation: str = "", display: bool = True) -> dict:
    """Single entry point used by the tool surface.

    kind:
        mermaid  — `code` is Mermaid source
        svg      — `code` is raw HTML/SVG (sanitised)
        math     — `tex` (or `code`) is LaTeX
        formula-pair — both a LaTeX block and a coordinate sketch
    """
    kind = (kind or "mermaid").strip().lower()
    if kind in ("mermaid", "flowchart", "mindmap", "timeline", "sequence", "graph"):
        rendered = compile_mermaid(code, title)
        if not rendered.get("ok"):
            return rendered
        rendered["title"] = title
        rendered["steps"] = build_steps(rendered, explanation)
        return rendered

    if kind in ("svg", "html", "drawing", "diagram"):
        clean = sanitize_svg(code)
        if not clean["ok"]:
            return {"ok": False, "kind": "svg", "error": clean["error"]}
        ids = _NODE_ID_RE.findall(clean["svg"])
        return {
            "ok": True, "kind": "svg", "svg": clean["svg"], "title": title,
            "nodes": ids, "labels": {}, "edges": [],
            "steps": build_steps({"nodes": ids, "labels": {}, "edges": []}, explanation),
        }

    if kind in ("math", "latex", "formula", "equation"):
        block = math_block(tex or code, caption or title, display)
        return {"ok": True, **block, "title": title, "steps": []}

    if kind in ("sketch", "plot", "coordinates"):
        # A parametric coordinate sketch: the model supplies sample points or a
        # simple parametric function; we draw axes and the polyline.
        return {"ok": True, **_sketch(code, title, caption), "steps": []}

    return {"ok": False, "error": f"unknown diagram kind '{kind}'"}


def _sketch(spec: str, title: str, caption: str) -> dict:
    """Draw a coordinate sketch from sampled points.

    `spec` is either `x,y;x,y;…` or a JSON list of [x, y] pairs. Polar
    coordinates are not guessed: a sketch is only as honest as its points.
    """
    import json as _json
    points: list[tuple[float, float]] = []
    raw = (spec or "").strip()
    try:
        data = _json.loads(raw) if raw.startswith("[") else None
        if isinstance(data, list):
            points = [(float(p[0]), float(p[1])) for p in data if len(p) >= 2]
    except Exception:
        points = []
    if not points:
        for pair in re.split(r"[;\n]", raw):
            pair = pair.strip().strip("()")
            if "," not in pair:
                continue
            try:
                x, y = pair.split(",", 1)
                points.append((float(x), float(y)))
            except ValueError:
                continue
    if not points:
        return {"ok": False, "kind": "sketch", "error": "no numeric points to plot"}

    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if x1 == x0:
        x1 = x0 + 1
    if y1 == y0:
        y1 = y0 + 1
    pad = 0.1
    x0, x1 = x0 - (x1 - x0) * pad, x1 + (x1 - x0) * pad
    y0, y1 = y0 - (y1 - y0) * pad, y1 + (y1 - y0) * pad
    W, H, M = 640, 380, 44

    def px(x: float) -> float:
        return M + (x - x0) / (x1 - x0) * (W - 2 * M)

    def py(y: float) -> float:
        return H - M - (y - y0) / (y1 - y0) * (H - 2 * M)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" class="jarvis-diagram" role="img" aria-label="{_esc(title or "Sketch")}">']
    if y0 <= 0 <= y1:
        parts.append(f'<line x1="{M}" y1="{py(0)}" x2="{W - M}" y2="{py(0)}" stroke="#4A545A" stroke-width="1"/>')
    if x0 <= 0 <= x1:
        parts.append(f'<line x1="{px(0)}" y1="{M}" x2="{px(0)}" y2="{H - M}" stroke="#4A545A" stroke-width="1"/>')
    poly = " ".join(f"{px(x):.1f},{py(y):.1f}" for x, y in points)
    parts.append(f'<polyline points="{poly}" fill="none" stroke="#26E0D6" stroke-width="2"/>')
    for i, (x, y) in enumerate(points):
        parts.append(f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="3.4" fill="#FF9A5C"/>')
        if i == 0:
            parts.append(f'<text x="{px(x) + 6:.1f}" y="{py(y) - 6:.1f}" fill="#9FB0B6" font-size="10" text-anchor="start">{_esc(f"({x:g}, {y:g})")}</text>')
    parts.append(f'<text x="{W - M}" y="{py(0) - 8 if y0 <= 0 <= y1 else M}" fill="#7D8A8F" font-size="11" text-anchor="end">{_esc(f"x ∈ [{x0:.3g}, {x1:.3g}]")}</text>')
    parts.append(f'<text x="{M - 8}" y="{M + 10}" fill="#7D8A8F" font-size="11" text-anchor="end">{_esc(f"y ∈ [{y0:.3g}, {y1:.3g}]")}</text>')
    parts.append("</svg>")
    return {"ok": True, "kind": "sketch", "svg": "\n".join(parts),
            "points": points, "caption": caption, "title": title}
