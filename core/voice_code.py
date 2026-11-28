"""Turn a spoken, rambling dictation into clean code.

WHY THIS IS ITS OWN MODULE
    `code_helper` already writes code from a description, but its prompt assumes
    the description is already tidy ("Write clean code for the description
    below"). A VOICE transcript is not tidy: it contains filler, stutters,
    mid-sentence corrections ("wait, no, make it async"), and spoken shortcuts
    ("if x equals five", "loop over the items"). Feeding that to a generic
    prompt produces code that follows the false starts.

    So the dictation gets its own prompt, and the rules are explicit: strip the
    noise, resolve the backtracking, translate spoken forms into syntax, and
    return ONLY code.

TWO MODES
    "compile"  - short, conversational instruction -> one code block.
                 Best for pasting a rough sentence into a side panel.
    "architect"- long brain-dump of a feature -> complete, modular
                 implementation with error handling and edge cases.

    The difference is not cosmetic. A compile request wants the smallest correct
    answer; an architect request wants structure, types and failure handling the
    speaker never mentioned. One prompt cannot do both well.

WHAT THIS MODULE DOES NOT DO
    It never writes a file and never runs anything. It returns text. Saving is
    the caller's decision, so a misheard transcript cannot silently overwrite
    code - the user sees the result first.
"""
from __future__ import annotations

import re

# ── Prompts ─────────────────────────────────────────────────────────────────
# Kept as module constants so tests can assert on the rules that matter
# (no markdown, no commentary, strip filler) without calling a model.

COMPILE_PROMPT = """You are a voice-coding compiler. Your task is to take a raw, \
dictated voice transcript of programming instructions and convert it into clean, \
idiomatic, syntactically correct code.

Follow these strict rules:
1. Strip out all verbal filler, stutters, hesitations, and conversational remarks \
(e.g., "uh," "um," "let's see," "wait, no").
2. Translate spoken language shortcuts into their proper programming equivalents \
(e.g., "if x equals five" -> "if (x === 5)" or "loop over items" -> \
"items.forEach(item => ...)").
3. Infer the most appropriate variable names, loops, and data structures based on \
the programming context and language conventions.
4. If a specific programming language is not named, default to the language \
context provided below, or use standard JavaScript/Python as appropriate.
5. Output ONLY the resulting code block. Do not include markdown commentary, chat \
filler, explanations, or "Here is your code."

Language context: {language}

TRANSCRIPT TO COMPILE:
{transcript}"""

ARCHITECT_PROMPT = """You are an expert software architect and pair programmer. \
I am going to provide a raw, unedited voice transcript where I verbally brain-dump \
the logic, requirements, and edge cases for a new feature.

Your goal is to parse this chaotic transcript and generate the full code \
implementation.

Execution Steps:
1. Filter out all conversational noise, internal backtracking, corrections, and \
filler words.
2. Structure the logic into modular, clean, and well-documented functions or \
components.
3. Handle standard edge cases, error catching, and type safety, even if I did not \
explicitly mention them in the speech.
4. Use standard design patterns appropriate for this specific framework/language.
5. Provide the complete code implementation. You may include concise inline \
comments explaining complex blocks, but skip any conversational pleasantries \
before or after the code blocks.

Language context: {language}

VOICE BRAIN-DUMP TRANSCRIPT:
{transcript}"""

PROMPTS = {"compile": COMPILE_PROMPT, "architect": ARCHITECT_PROMPT}

# ── Filler removal ──────────────────────────────────────────────────────────
# A cheap local pass BEFORE the model sees the text. It is not a substitute for
# the prompt - the model still has to resolve meaning - but it removes the
# obvious noise so the transcript is shorter and the instruction is clearer.
_FILLERS = (
    "uh", "uhh", "um", "umm", "er", "erm", "ah", "eh", "hmm", "hm",
    "like", "you know", "i mean", "sort of", "kind of", "basically",
    "actually", "literally", "just", "okay so", "ok so", "so yeah",
    "let's see", "lets see", "right", "well",
)
_FILLER_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(re.escape(f) for f in _FILLERS) + r")(?![\w-])",
    re.IGNORECASE,
)

# Spoken punctuation. People say "comma" and "new line" when dictating; leaving
# them in makes the model treat them as identifiers.
_SPOKEN_PUNCT = {
    "comma": ",", "period": ".", "full stop": ".", "semicolon": ";",
    "colon": ":", "open paren": "(", "close paren": ")",
    "open parenthesis": "(", "close parenthesis": ")",
    "new line": "\n", "newline": "\n", "open brace": "{", "close brace": "}",
    "open bracket": "[", "close bracket": "]",
}


def strip_filler(text: str) -> str:
    """Remove filler words and spoken punctuation from a transcript.

    Deliberately conservative: it only removes whole words, never substrings, so
    an identifier like `like_count` or `actually_valid` is untouched.
    """
    out = str(text or "")
    for spoken, symbol in _SPOKEN_PUNCT.items():
        out = re.sub(rf"(?<![\w-]){re.escape(spoken)}(?![\w-])", symbol, out,
                     flags=re.IGNORECASE)
    out = _FILLER_RE.sub("", out)
    # Removing a filler leaves its punctuation behind: "uh, so" -> ", so" and
    # "that, um, takes" -> "that,, takes". Tidy those up, or the transcript the
    # model sees is littered with stray commas.
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\s+([,.;:])", r"\1", out)      # space before punctuation
    out = re.sub(r"([,.;:])\1+", r"\1", out)      # doubled punctuation
    out = re.sub(r"^[\s,.;:]+|[\s,.;:]+$", "", out)  # leading/trailing junk
    out = re.sub(r"([,.;:])(?=\s*[,.;:])", "", out)
    return out.strip()


def build_prompt(transcript: str, *, mode: str = "compile",
                 language: str = "") -> str:
    """The full prompt for one dictation.

    `mode` is "compile" (one code block) or "architect" (full implementation).
    An unknown mode falls back to "compile" rather than raising: a misheard
    word should not lose the user's dictation.
    """
    template = PROMPTS.get(str(mode or "").strip().lower(), COMPILE_PROMPT)
    lang = (language or "").strip() or "infer from the transcript"
    return template.format(language=lang, transcript=str(transcript or "").strip())


def clean_output(text: str) -> str:
    """Strip markdown fences and any commentary around the code.

    The prompt asks for code only, but models still wrap it in ``` fences or
    open with "Here is your code:". Both would be pasted into a file verbatim,
    so they are removed here rather than trusted to the prompt.
    """
    out = str(text or "").strip()
    fence = re.search(r"```[a-zA-Z0-9_+-]*\s*\n(.*?)```", out, re.DOTALL)
    if fence:
        out = fence.group(1).strip()
    else:
        out = re.sub(r"^```[a-zA-Z0-9_+-]*\s*", "", out)
        out = re.sub(r"```\s*$", "", out)
    # Drop a leading conversational line ("Here is your code:", "Sure!").
    lines = out.splitlines()
    while lines and re.match(
            r"^\s*(here('| i)s|sure|certainly|of course|below is|this is)\b",
            lines[0], re.IGNORECASE):
        lines.pop(0)
    return "\n".join(lines).strip()
