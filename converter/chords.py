"""Normalización de acordes a notación ChordPro estándar.

Admite notación estándar (C, Am, F#m7...) y notación latina
(Do, do, Dom, Sol#7...), donde el caso indica mayor/minor:
    Do / DO  -> C     (mayor)
    do       -> Cm    (menor)
    Dom      -> Cm    (menor explícito)
    Do7      -> C7
    do7      -> Cm7
Los sostenidos usan # y los bemoles b. La salida siempre es
notación ChordPro estándar.
"""

from __future__ import annotations

import re

LATIN_TO_NOTE = {
    "do": "C",
    "re": "D",
    "mi": "E",
    "fa": "F",
    "sol": "G",
    "so": "G",
    "la": "A",
    "si": "B",
}

STANDARD_CHORD_RE = re.compile(
    r"^[A-G](?:#|b)?"
    r"(?:maj|min|m|dim|aug|sus|M|ma|°|ø)?"
    r"(?:(?:maj7|maj9|maj11|maj13|mmaj7|m7b5|dim7|aug7|6/9|sus2|sus4|add2|add4|add9|add11|6|7|9|11|13|5|2|4|b5|#5|b9|#9|#11|alt))*"
    r"(?:/[A-G](?:#|b)?)?$"
)

_LATIN_RE = re.compile(
    r"^(?P<note>do|re|mi|fa|sol|so|la|si)(?P<acc>[#b]?)(?P<rest>.*)$",
    re.IGNORECASE,
)

_LATIN_BASS_RE = re.compile(
    r"^(?P<note>do|re|mi|fa|sol|so|la|si)(?P<acc>[#b]?)$",
    re.IGNORECASE,
)

EXTENSION_RE = re.compile(r"^\+?(\d+)$")


def is_extension_token(text: str) -> bool:
    """True para tokens de extensión tipo '+7' o dígito pelado '7'."""
    return bool(EXTENSION_RE.match(text.strip()))


def _normalize_bass(bass: str) -> str:
    bass = bass.strip()
    m = _LATIN_BASS_RE.match(bass)
    if m:
        return LATIN_TO_NOTE[m.group("note").lower()] + (m.group("acc") or "")
    return bass


def normalize_chord(token: str) -> str | None:
    """Normaliza un acorde a notación ChordPro estándar.

    Devuelve el acorde normalizado, o ``None`` si no es un acorde reconocido.
    La lógica original se mantiene sin generar warnings; cualquier manejo
    especial (p.ej. eliminación de paréntesis o corrección de sostenidos imposibles)
    se hace en la capa de alineación donde disponemos de la lista de warnings.
    """
    token = token.strip()
    if not token:
        return None

    if STANDARD_CHORD_RE.match(token):
        return token

    m = _LATIN_RE.match(token)
    if not m:
        return None

    note = m.group("note")
    acc = m.group("acc")
    rest = m.group("rest")
    root = LATIN_TO_NOTE[note.lower()]
    rest_lower = rest.lower()

    if rest.startswith("+"):
        rest = rest[1:]
        rest_lower = rest_lower[1:]
        if not rest:
            rest = "aug"
            rest_lower = "aug"

    minor = False
    normalized_rest = rest

    if rest_lower.startswith("maj"):
        normalized_rest = "maj" + rest[3:]
    elif rest_lower.startswith("ma"):
        pass
    elif rest_lower.startswith("m"):
        minor = True
        if rest_lower.startswith("min"):
            normalized_rest = "m" + rest[3:]
        else:
            normalized_rest = "m" + rest[1:]
    elif not rest:
        minor = note.islower()
    else:
        minor = note.islower()

    if "/" in normalized_rest:
        main, bass = normalized_rest.split("/", 1)
        normalized_rest = f"{main}/{_normalize_bass(bass)}"

    if minor and not normalized_rest[:1].lower() == "m":
        normalized_rest = "m" + normalized_rest

    return f"{root}{acc}{normalized_rest}"


def is_chord_token(text: str) -> bool:
    """Return True if *text* can be interpreted as a chord.

    Parenthesised annotations (e.g. "(La)" or "La(Si)") are stripped before
    checking, because they are later handled in the alignment stage where a
    warning is emitted and the bare chord is used.
    """
    cleaned = text
    # Strip surrounding parentheses that wrap the whole token, e.g. "(La)" → "La"
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1]
    # Remove any parenthetical suffixes inside the token, e.g. "La(Si)" → "La"
    cleaned = re.sub(r"\([^)]*\)", "", cleaned).strip()
    return normalize_chord(cleaned) is not None
