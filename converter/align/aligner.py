"""Alineación de acordes sobre la letra en dos fases.

Fase 1 (``converter.align.structure``): clasificación léxica de cada línea y
análisis estructural del documento (título, versos, estribillos etiquetados,
referencias). Fase 2 (este módulo): emparejamiento de líneas de acordes con
su letra y colocación carácter a carácter.

Cuando la pasada de estructura no encuentra señal tipográfica (modo
"fallback") se aplica la heurística clásica: estrofas por líneas vacías,
huecos verticales y marcadores de sección; los marcadores de repetición
("…") señalan el estribillo; si no hay marcadores, la primera estrofa con
acordes es el estribillo y las posteriores, versos.
"""

from __future__ import annotations

import difflib
import re
import warnings as _warnings
from collections import defaultdict
from dataclasses import dataclass, field

from ..chords import EXTENSION_RE, is_chord_token, normalize_chord
from ..io import AlignedLine, AlignedSong, ChordPlacement, Layout, Line
from .structure import (
    CHORD_GAP_FACTOR,
    DIRECTIVE_RE,
    KEY_VALUE_RE,
    MARKER_RATIO,
    MARKER_SUFFIX_RE,
    StructurePlan,
    _looks_like_title,
    _normalize_words,
    _section_label,
    _stanza_gap_breaks,
    analyze_structure,
    classify_line,
)

# Reexportaciones para compatibilidad (los tests importan estos símbolos
# desde este módulo).
__all__ = [
    "CHORD_GAP_FACTOR",
    "StructurePlan",
    "align",
    "classify_line",
    "is_chord_token",
]

# Hueco horizontal máximo (pt) para que dos acordes consecutivos se
# consideren un mismo grupo y compartan posición.
CHORD_MERGE_GAP = 10.0

KEY_MAP = {
    "title": "title",
    "título": "title",
    "titulo": "title",
    "t": "title",
    "subtitle": "subtitle",
    "st": "subtitle",
    "artist": "artist",
    "artista": "artist",
    "author": "artist",
    "autor": "artist",
    "composer": "artist",
    "compositor": "artist",
    "key": "key",
    "tono": "key",
    "tonalidad": "key",
    "capo": "capo",
    "tempo": "tempo",
    "time": "time",
    "compás": "time",
    "compas": "time",
    "album": "album",
    "disco": "album",
    "year": "year",
    "año": "year",
}


@dataclass
class _Stanza:
    lines: list[int] = field(default_factory=list)
    explicit: str = ""
    has_chords: bool = False
    section: str = ""


def _stanzaize(
    ordered: list[Line], kinds: list[str], skip: int | None = None
) -> list[_Stanza]:
    """Agrupa las líneas en estrofas: 'empty', 'section' y huecos grandes cierran la actual.

    Las líneas 'empty' iniciales/trailing no abren estrofa vacía; un marcador
    de sección cierra la estrofa actual y abre una nueva con su etiqueta.
    El índice ``skip`` (el título) no entra en ninguna estrofa: si formara
    una propia, los marcadores de repetición podrían referenciarla.
    """
    gap_breaks = _stanza_gap_breaks(ordered)
    stanzas: list[_Stanza] = []
    current: _Stanza | None = None
    last_lyric_raw = ""

    for i, kind in enumerate(kinds):
        if skip is not None and i == skip:
            continue
        if i in gap_breaks and current is not None and current.lines:
            current = None
        if kind == "empty":
            # Un vacío cierra estrofa salvo que la letra termine en
            # dos puntos: la frase continúa y la hoja solo dejó aire de
            # más ('sonríe de orgullo y cariño:').
            if not last_lyric_raw.rstrip().endswith(":"):
                current = None
        elif kind == "section":
            current = _Stanza(explicit=_section_label(ordered[i].raw.strip()))
            stanzas.append(current)
        else:
            if current is None:
                current = _Stanza()
                stanzas.append(current)
            current.lines.append(i)
            if kind == "chord":
                current.has_chords = True
            elif kind == "lyric":
                last_lyric_raw = ordered[i].raw

    return [st for st in stanzas if st.lines]


def _repeat_marker_refs(
    stanzas: list[_Stanza], ordered: list[Line], kinds: list[str]
) -> dict[int, int]:
    """Estrofas-marcador de repetición → índice de la estrofa que referencian.

    Un marcador es una estrofa de una sola línea de letra (sin acordes) que
    termina en '…', '...' o 'etc.'. Referencia la estrofa anterior más
    parecida (texto normalizado sin el sufijo, comparado contra el prefijo
    de cada línea con el mismo número de palabras y contra la línea completa,
    ratio >= MARKER_RATIO).
    """
    refs: dict[int, int] = {}
    for idx, stanza in enumerate(stanzas):
        lyric_lines = [i for i in stanza.lines if kinds[i] == "lyric"]
        if stanza.has_chords or len(lyric_lines) != 1:
            continue
        text = ordered[lyric_lines[0]].raw.strip()
        if not MARKER_SUFFIX_RE.search(text):
            continue
        marker_norm = _normalize_words(MARKER_SUFFIX_RE.sub("", text))
        if not marker_norm:
            continue
        n_words = len(marker_norm.split())
        best_idx, best_ratio = None, 0.0
        for j in range(idx):
            target_lines = [i for i in stanzas[j].lines if kinds[i] == "lyric"]
            if not target_lines:
                continue
            candidates = [_normalize_words(ordered[li].raw) for li in target_lines]
            ratios = []
            for candidate in candidates:
                prefix = " ".join(candidate.split()[:n_words])
                ratios.append(difflib.SequenceMatcher(None, marker_norm, prefix).ratio())
                ratios.append(difflib.SequenceMatcher(None, marker_norm, candidate).ratio())
            ratio = max(ratios)
            if ratio > best_ratio:
                best_idx, best_ratio = j, ratio
        if best_idx is not None and best_ratio >= MARKER_RATIO:
            refs[idx] = best_idx
    return refs


def _infer_sections(stanzas: list[_Stanza], marker_refs: dict[int, int]) -> None:
    """Infiere chorus/verse solo en estrofas sin etiqueta explícita.

    Cada marcador de repetición señala la estrofa que se repite, que pasa a
    ser el chorus; el resto de estrofas sin etiqueta que no son marcadores
    pasan a verse. Si no hay marcadores, la primera estrofa sin etiqueta con
    acordes solo se promueve a chorus cuando hay evidencia de que ese bloque
    inicial es especial: o no queda ninguna estrofa sin etiqueta por detrás,
    o alguna estrofa posterior carece de acordes (asimetría típica del
    estribillo escrito con acordes frente a coplas escritas sin ellos).
    Cuando todas las estrofas son coplas paralelas con acordes se etiquetan
    todas como verse. Las etiquetas explícitas se respetan siempre.
    """
    for _marker_idx, target_idx in marker_refs.items():
        if not stanzas[target_idx].explicit:
            stanzas[target_idx].section = "chorus"
    if marker_refs:
        marker_stanzas = set(marker_refs)
        for idx, stanza in enumerate(stanzas):
            if idx not in marker_stanzas and not stanza.explicit and not stanza.section:
                stanza.section = "verse"
        return
    unlabeled = [st for st in stanzas if not st.explicit]
    first_idx = next((i for i, st in enumerate(unlabeled) if st.has_chords), None)
    # Only mark a stanza as chorus automatically when there is more than one stanza.
    if (
        len(stanzas) >= 2
        and first_idx is not None
        and not any(st.section or st.explicit == "chorus" for st in stanzas)
    ):
        rest = unlabeled[first_idx + 1 :]
        if not rest or any(not st.has_chords for st in rest):
            unlabeled[first_idx].section = "chorus"
            for st in rest:
                st.section = "verse"
        else:
            for st in unlabeled:
                st.section = "verse"


def _line_text_with_positions(line: Line) -> tuple[str, list[tuple[float, float, int, int]]]:
    """Devuelve (texto reconstruido, [(x0, x1, índice char inicio, longitud)])."""
    parts: list[str] = []
    positions: list[tuple[float, float, int, int]] = []
    offset = 0
    for token in line.tokens:
        if parts:
            parts.append(" ")
            offset += 1
        positions.append((token.x0, token.x1, offset, len(token.text)))
        parts.append(token.text)
        offset += len(token.text)
    return "".join(parts), positions


def _char_positions(
    words: list[tuple[float, float, int, int]],
) -> list[tuple[int, float]]:
    """Inicio horizontal (x) de cada carácter de la línea.

    Dentro de cada token, los caracteres se reparten proporcionalmente al
    ancho del token. Devuelve pares (índice de carácter, x) ordenados.
    """
    positions: list[tuple[int, float]] = []
    for x0, x1, idx, length in words:
        if length <= 0 or x1 <= x0:
            continue
        width = x1 - x0
        for c in range(length):
            positions.append((idx + c, x0 + c * width / length))
    positions.sort(key=lambda p: p[0])
    return positions


def _chord_position(
    chord_x0: float,
    positions: list[tuple[int, float]],
    line_end: float,
    text_len: int,
    left_edge: bool = False,
) -> int:
    """Asigna el acorde al carácter situado justo debajo de su inicio.

    Se elige el inicio de carácter más cercano al x0 del acorde; si el acorde
    queda exactamente entre dos caracteres (o desplazado hacia uno de los
    lados), se elige el carácter de ese lado y, en el empate exacto, el
    siguiente (el más avanzado). Antes del inicio de la línea de letra va al
    inicio; más allá del final de la línea, al final.

    Con ``left_edge`` (dígitos de extensión escritos sueltos, p. ej.
    'Re -7') el ancla es el último carácter cuyo inicio precede al símbolo:
    el número cuelga hacia la derecha desde la letra bajo su borde
    izquierdo ('regal-7os' → 'm-7ás' → 'acen-7to').
    """
    if not positions:
        return text_len
    if chord_x0 < positions[0][1]:
        return 0
    if chord_x0 >= line_end:
        return text_len
    if left_edge:
        candidates = [p for p in positions if p[1] <= chord_x0]
        if candidates:
            return max(candidates, key=lambda p: (p[1], p[0]))[0]
        return 0
    nearest = min(positions, key=lambda p: (abs(p[1] - chord_x0), -p[0]))
    return nearest[0]


def _parse_metadata(raw: str) -> tuple[str, str] | None:
    m = DIRECTIVE_RE.match(raw)
    if m:
        return KEY_MAP.get(m.group("key").lower(), m.group("key").lower()), m.group("value").strip()
    m = KEY_VALUE_RE.match(raw)
    if m:
        key = m.group("key").lower()
        value = m.group("value").strip()
        mapped = KEY_MAP.get(key, key)
        if mapped == "key" and key in ("tono", "tonalidad"):
            normalized = normalize_chord(value)
            if normalized is not None:
                value = normalized
        return mapped, value
    return None


def _split_extension_token(text: str) -> tuple[str, str] | None:
    """'SOL+7' sin espacio → ('SOL', '7') si la parte anterior es un acorde válido."""
    m = re.match(r"^(?P<base>.+)\+(?P<num>\d+)$", text)
    if m and normalize_chord(m.group("base")) is not None:
        return m.group("base"), m.group("num")
    return None


_CHORD_PAIR_RE = re.compile(r"^(?P<left>[A-Za-z#b0-9]+)[-\/](?P<right>[A-Za-z#b0-9]+)$")


def _split_chord_pair(text: str) -> tuple[str, str] | None:
    """'Re-La' sin espacio → ('Re', 'La') si ambas mitades son acordes.

    Algunas hojas escriben dos acordes simultáneos con un guion y sin
    espacio; pdfplumber los entrega como una única palabra. Solo se parte
    si las dos mitades se reconocen como acordes, de modo que cualquier
    guion legítimo en un nombre no toque el camino de acorde único.
    """
    m = _CHORD_PAIR_RE.match(text.strip())
    if not m:
        return None
    if (
        normalize_chord(m.group("left")) is not None
        and normalize_chord(m.group("right")) is not None
    ):
        return m.group("left"), m.group("right")
    return None


def _resolve_chord_groups(
    line: Line,
    last_chord_raw: str | None,
    warnings: list[str],
    context_raw: str,
) -> tuple[list[tuple[str, float, float]], str | None, frozenset[float]]:
    """Resolve chord groups in a chord line.

    Extension tokens ('+N' o dígito pelado 'N', p. ej. 'LA 7') are resolved
    against the previous chord (the last chord on the same line, or the last
    chord of the previous line when they appear at the start of a line) and
    keep their own position. A token 'X+N' without a space (e.g. 'SOL+7') is
    split into two chords 'X' and 'X+N' that share the same position. A bare
    '-N' token (e.g. 'Re -7', séptima escrita con un guion despegado en la
    hoja) también es extensión del acorde anterior y conserva su propia
    posición; los dígitos pelados ('7') se anclan como el '-N', por su borde
    izquierdo. Parentheses are stripped from chord tokens; if any are stripped
    a warning is emitted. Returns the list of groups (raw text, x0, x1), the
    last raw chord token seen and the x0 de los dígitos sueltos ('7' o '-N'),
    que se anclan por su borde izquierdo (ver ``_chord_position``); los '+N'
    siguen anclándose al carácter más cercano.
    """
    groups: list[tuple[str, float, float]] = []
    loose_extensions: set[float] = set()
    for token in line.tokens:
        original_text = token.text.strip()
        # Strip parenthetical annotations, e.g. "La(Si)" -> "La"
        cleaned = re.sub(r"\([^)]*\)", "", original_text)
        if cleaned != original_text:
            warnings.append(
                f"Paréntesis en el acorde '{original_text}' ignorado en la línea: {context_raw}"
            )
        text = cleaned
        em = EXTENSION_RE.match(text)
        if em:
            if groups:
                base = groups[-1][0]
            elif last_chord_raw:
                base = last_chord_raw
            else:
                warnings.append(f"Extensión '+{em.group(1)}' sin acorde anterior: {context_raw}")
                continue
            groups.append((f"{base}{em.group(1)}", token.x0, token.x1))
            if not text.startswith("+"):
                # Dígito pelado ('7'): anclado por su borde izquierdo.
                loose_extensions.add(token.x0)
            continue
        dm = re.match(r"^-(\d+)$", text)
        if dm and (groups or last_chord_raw):
            base = groups[-1][0] if groups else last_chord_raw
            groups.append((f"{base}{dm.group(1)}", token.x0, token.x1))
            loose_extensions.add(token.x0)
            continue
        split = _split_extension_token(text)
        if split is not None:
            base, num = split
            groups.append((base, token.x0, token.x1))
            groups.append((f"{base}{num}", token.x0, token.x1))
            continue
        pair = _split_chord_pair(text)
        if pair is not None:
            left, right = pair
            # Dos acordes simultáneos escritos con guion o barra comparten posición.
            groups.append((left, token.x0, token.x1))
            groups.append((right, token.x0, token.x1))
            continue
        groups.append((text, token.x0, token.x1))
    last = groups[-1][0] if groups else last_chord_raw
    return groups, last, frozenset(loose_extensions)


def _place_chords(
    raw_groups: list[tuple[str, float, float]],
    positions: list[tuple[float, float, int, int]],
    lyrics: str,
    warnings: list[str],
    context_raw: str,
    extension_x0s: frozenset[float] = frozenset(),
) -> tuple[list[ChordPlacement], int]:
    """Convert chord groups into ``ChordPlacement`` objects.

    Consecutive chords (x0 close together) share a position: the first chord is
    aligned, the rest are placed on the same character. Returns a tuple with
    the number of chords that fell after the end of the lyric line.
    """
    placements: list[ChordPlacement] = []
    missing_lyric = 0
    runs: list[list[tuple[str, float, float]]] = []
    for group in sorted(raw_groups, key=lambda g: g[1]):
        if runs and group[1] - runs[-1][-1][1] <= CHORD_MERGE_GAP:
            runs[-1].append(group)
        else:
            runs.append([group])
    valid = [(x0, x1, idx, length) for x0, x1, idx, length in positions if length > 0 and x1 > x0]
    char_positions = _char_positions(valid)
    line_end = max((x1 for _, x1, _, _ in valid), default=0.0)
    text_len = len(lyrics)
    for run in runs:
        raw_text, x0, x1 = run[0]
        pos = _chord_position(
            x0,
            char_positions,
            line_end,
            text_len,
            left_edge=x0 in extension_x0s,
        )
        for raw_text, _, _ in run:
            # Handle impossible sharps (e.g., Si# or Mi#) before normalisation.
            # Detect both English (B#, E#) and Spanish (Si#, Mi#) equivalents.
            if raw_text.endswith("#"):
                # 1️⃣ English-style note detection.
                eng_match = re.match(r"^([A-Ga-g])#(.*)", raw_text)
                if eng_match:
                    base_note = eng_match.group(1).upper()
                    suffix = eng_match.group(2)
                    if base_note in ("B", "E"):
                        cleaned = base_note + suffix
                        warnings.append(
                            f"Acorde imposible '{raw_text}' convertido a "
                            f"'{cleaned}' en la línea: {context_raw}"
                        )
                        raw_text = cleaned
                else:
                    # 2️⃣ Spanish-style note detection (Si#, Mi#)
                    # Using case‑insensitive match for the Latin note name.
                    spa_match = re.match(r"(?i)^(do|re|mi|fa|sol|so|la|si)#(.*)", raw_text)
                    if spa_match:
                        latin_note = spa_match.group(1).lower()
                        suffix = spa_match.group(2)
                        if latin_note in ("si", "mi"):
                            cleaned_latin = latin_note.capitalize()
                            cleaned = cleaned_latin + suffix
                            warnings.append(
                                f"Acorde imposible '{raw_text}' convertido a "
                                f"'{cleaned}' en la línea: {context_raw}"
                            )
                            raw_text = cleaned
            chord = normalize_chord(raw_text)
            if chord is None:
                warnings.append(f"Acorde no reconocido: '{raw_text}'")
                continue
            # If the chord position is beyond the lyric text, emit a warning.
            if pos >= text_len:
                warnings.append(f"Acorde '{raw_text}' cae tras el final de la línea: {context_raw}")
                missing_lyric += 1
            placements.append(ChordPlacement(chord=chord, position=pos))
    return placements, missing_lyric


def _compute_confidence(
    lyric_count: int,
    chord_lines_without_lyric: int,
    warnings: list[str],
    base: float,
) -> float:
    if lyric_count == 0:
        warnings.append("No se detectó ninguna línea de letra.")
        return 0.0
    confidence = base - 0.05 * min(chord_lines_without_lyric, 10)
    confidence -= 0.05 * min(len([w for w in warnings if "sin acordes" in w]), 10)
    return max(0.0, min(1.0, confidence))


def align(layout: Layout) -> AlignedSong:
    song = AlignedSong(source_path=layout.source_path)
    warnings = song.warnings
    base_confidence = 1.0 - 0.3 * len(layout.notes)

    if layout.notes:
        warnings.extend(layout.notes)

    pages: dict[int, list[Line]] = defaultdict(list)
    for line in layout.lines:
        pages[line.page].append(line)

    pending_chord: Line | None = None
    last_chord_raw: str | None = None
    lyric_count = 0
    chord_lines_without_lyric = 0

    ordered: list[Line] = []
    for page in sorted(pages):
        ordered.extend(pages[page])

    # Fase 1: estructura (roles, grupos y etiquetas por línea).
    plan: StructurePlan = analyze_structure(ordered)
    kinds = plan.kinds
    for note in plan.notes:
        warnings.append(note)
        _warnings.warn(note, stacklevel=2)

    stanza_sections: dict[int, str] = {}
    stanza_of_line: dict[int, int] = {}
    marker_lines: set[int] = set()
    ref_labels: dict[int, str] = {}
    ref_sections: dict[int, str] = {}
    line_labels: dict[int, str] = {}
    title_index: int | None = None

    if plan.mode == "fallback":
        stanzas = _stanzaize(ordered, kinds, skip=plan.title_index)
        marker_refs = _repeat_marker_refs(stanzas, ordered, kinds)
        _infer_sections(stanzas, marker_refs)
        for stanza_index, stanza in enumerate(stanzas):
            section = stanza.explicit or stanza.section
            if stanza_index in marker_refs:
                section = ""
                marker_lines.update(stanza.lines)
            for line_index in stanza.lines:
                stanza_sections[line_index] = section
                stanza_of_line[line_index] = stanza_index
    else:
        stanza_sections = dict(plan.section_of_line)
        stanza_of_line = dict(plan.stanza_of_line)
        marker_lines = set(plan.ref_lines)
        ref_labels = {i: plan.labels_of_line.get(i, "") for i in marker_lines}
        ref_sections = {i: plan.section_of_line.get(i, "") for i in marker_lines}
        line_labels = dict(plan.labels_of_line)
        title_index = plan.title_index

    first_lyric_seen = False

    for i, line in enumerate(ordered):
        kind = kinds[i]
        raw = line.raw.strip()

        if title_index is not None and i == title_index:
            if "title" not in song.metadata:
                song.metadata["title"] = raw
            continue

        if i in marker_lines:
            if pending_chord is not None:
                # Acordes justo antes de una referencia: el estribillo
                # repetido ya lleva los suyos, se descartan sin aviso.
                pending_chord = None
            song.lines.append(
                AlignedLine(
                    lyrics="",
                    section=ref_sections.get(i, ""),
                    kind="chorus",
                    stanza=stanza_of_line.get(i, 0),
                    label=ref_labels.get(i, ""),
                )
            )
            continue

        if kind == "empty":
            continue

        if kind == "metadata":
            parsed = _parse_metadata(raw)
            if parsed:
                song.metadata[parsed[0]] = parsed[1]
            continue

        if kind == "section":
            if pending_chord:
                warnings.append(f"Línea de acordes sin letra tras: {raw}")
                chord_lines_without_lyric += 1
                pending_chord = None
            continue

        if kind == "chord":
            if pending_chord is not None:
                warnings.append(
                    "Dos líneas de acordes seguidas; "
                    f"se ignora la primera: {pending_chord.raw.strip()}"
                )
            pending_chord = line
            continue

        if kind == "lyric":
            if title_index is None and not first_lyric_seen:
                first_lyric_seen = True
                if "title" not in song.metadata and _looks_like_title(line, ordered[i + 1 :]):
                    song.metadata["title"] = raw
                    continue
            lyric_count += 1
            lyrics, positions = _line_text_with_positions(line)
            chords: list[ChordPlacement] = []

            if pending_chord is not None:
                raw_groups, last_chord_raw, extension_x0s = _resolve_chord_groups(
                    pending_chord, last_chord_raw, warnings, raw
                )
                chords, missing = _place_chords(
                    raw_groups,
                    positions,
                    lyrics,
                    warnings,
                    raw,
                    extension_x0s,
                )
                chord_lines_without_lyric += missing
                pending_chord = None
            else:
                warnings.append(f"Línea de letra sin acordes: {raw}")

            song.lines.append(
                AlignedLine(
                    lyrics=lyrics,
                    chords=chords,
                    section=stanza_sections.get(i, ""),
                    kind="lyric",
                    stanza=stanza_of_line.get(i, 0),
                    label=line_labels.get(i, ""),
                )
            )

    if pending_chord is not None:
        warnings.append(f"Línea de acordes final sin letra: {pending_chord.raw.strip()}")
        chord_lines_without_lyric += 1

    song.confidence = _compute_confidence(
        lyric_count, chord_lines_without_lyric, warnings, base_confidence
    )
    return song
