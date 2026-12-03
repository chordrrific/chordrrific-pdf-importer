"""Primera pasada de análisis estructural de la hoja de acordes.

Este módulo aloja la clasificación léxica por línea (``classify_line``) y la
pasada de estructura (``analyze_structure``) que asigna a cada línea un rol:
título, verso, estribillo o referencia a estribillo.

La señal principal es la tipografía: las líneas de letra se agrupan por su
huella dominante (fuente, negrita, tamaño) y el clúster minoritario marca los
estribillos y sus referencias (p. ej. villancicos donde el estribillo va en
negrita sin saltos de párrafo). Las referencias son líneas cortas del clúster
especial que coinciden difusamente con el arranque de un estribillo
detectado; de ahí se derivan las etiquetas que después se emiten como
directivas ChordPro etiquetadas. Un par de referencias consecutivas repetido
('puente… → coro…' dos veces o más) degrada el primer bloque a puente.

Cuando la vía clásica no encuentra referencias hay dos lecturas más del
mismo señal tipográfico: si son líneas del clúster dominante las que
terminan en puntos suspensivos y apuntan a bloques existentes, los papeles
se invierten (coplas en negrita, estribillos en fuente normal; 'Dime
Jesús'); si no hay marcador alguno y los bloques especiales son varios,
distintos entre sí y menos numerosos que las rachas dominantes, la negrita
son versos destacados y el material dominante forma el estribillo ('Dime
niño'). Bloques especiales idénticos entre sí ('Olé, olé…') son el
estribillo repetido y mantienen la lectura clásica.

Si todas las letras comparten formato no hay señal tipográfica y
``analyze_structure`` devuelve el modo ``"fallback"``: el pipeline clásico de
estrofas (``_stanzaize`` + ``_infer_sections``) decide las secciones como
siempre.
"""

from __future__ import annotations

import difflib
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from ..chords import is_chord_token, is_extension_token, normalize_chord
from ..io import Line

SECTION_RE = re.compile(
    r"^(?:\[|\()?(?P<label>verse|verso|estrofa|chorus|coro|estribillo|bridge|puente|"
    r"intro|outro|coda|interlude|interludio|solo|instrumental|refrain|pre-chorus|"
    r"pre-coro|pre-estribillo|tag|ending|final|ritornello)"
    r"(?:\s*(?P<num>\d+))?"
    r"(?:\s*[\(\[]?\s*[xX]\d+\s*[\)\]]?)?(?:\)|\])?$",
    re.IGNORECASE,
)

ROMAN_SECTION_RE = re.compile(
    r"^(?:\[|\()?\s*(?P<roman>IX|IV|VI{0,3}|I{1,3})\s*(?:\)|\])?$",
    re.IGNORECASE,
)

DIGIT_SECTION_RE = re.compile(
    r"^(?:\[|\()?\s*(?P<num>\d{1,3})\s*(?:\)|\])?$",
    re.IGNORECASE,
)

DIRECTIVE_RE = re.compile(
    r"^\{(?P<key>title|t|subtitle|st|artist|composer|key|capo|tempo|time|album|year)"
    r"\s*:\s*(?P<value>.+?)\}\s*$",
    re.IGNORECASE,
)

KEY_VALUE_RE = re.compile(
    r"^(?P<key>title|título|titulo|artist|artista|author|autor|composer|compositor|"
    r"key|tono|tonalidad|capo|tempo|time|compás|compas|album|disco|year|año)\s*:\s*(?P<value>.+)$",
    re.IGNORECASE,
)

CHORD_LINE_MAX_CHARS = 40
CHORD_GAP_FACTOR = 2.0
SPACE_WIDTH_FACTOR = 0.5
STANZA_GAP_FACTOR = 1.7
MARKER_RATIO = 0.7
MARKER_SUFFIX_RE = re.compile(r"(?:\.\.\.+|…|etc\.?)$", re.IGNORECASE)

SECTION_NORMALIZE = {
    "verse": "verse",
    "chorus": "chorus",
    "bridge": "bridge",
    "intro": "intro",
    "outro": "outro",
    "coda": "coda",
    "interlude": "interlude",
    "solo": "solo",
    "instrumental": "instrumental",
    "refrain": "refrain",
    "pre-chorus": "pre-chorus",
    "tag": "tag",
    "ending": "ending",
    "ritornello": "ritornello",
    "estrofa": "verse",
    "verso": "verse",
    "coro": "chorus",
    "estribillo": "chorus",
    "puente": "bridge",
    "interludio": "interlude",
    "final": "ending",
    "pre-coro": "pre-chorus",
    "pre-estribillo": "pre-chorus",
}

# Rachas de líneas de letra consecutivas del clúster tipográfico minoritario
# mínimas para considerarlo un estribillo (una sola línea suelta puede ser un
# simple énfasis).
MIN_CHORUS_LINES = 2


def _has_wide_gaps(line: Line) -> bool:
    """True si algún hueco entre tokens consecutivos equivale a varios
    espacios seguidos (más de CHORD_GAP_FACTOR × el ancho estimado de un
    espacio). El texto normal separa palabras con un único espacio; las
    líneas de acordes alinean los acordes con muchos más."""
    for prev, nxt in zip(line.tokens, line.tokens[1:], strict=False):
        size = max(prev.size or 0.0, nxt.size or 0.0)
        if size <= 0:
            continue
        space_width = SPACE_WIDTH_FACTOR * size
        if nxt.x0 - prev.x1 > CHORD_GAP_FACTOR * space_width:
            return True
    return False


def _looks_like_chord_line(line: Line) -> bool:
    """Línea con huecos anchos cuyos tokens parecen acordes: al menos un
    acorde reconocido y como máximo un token no reconocido (las extensiones
    '+N' no cuentan como desconocidos)."""
    tokens = [t.text for t in line.tokens]
    if sum(1 for t in tokens if is_chord_token(t)) < 1:
        return False
    unknown = sum(1 for t in tokens if not (is_chord_token(t) or is_extension_token(t)))
    if unknown > 1:
        return False
    return _has_wide_gaps(line)


def classify_line(line: Line) -> str:
    if line.kind == "empty":
        return "empty"
    if not line.tokens:
        return "empty"

    raw = line.raw.strip()
    if not raw:
        return "empty"

    tokens = [t.text for t in line.tokens]
    if len(raw) <= CHORD_LINE_MAX_CHARS and tokens:
        if all(is_chord_token(t) for t in tokens):
            return "chord"
        if any(is_chord_token(t) for t in tokens) and all(
            is_chord_token(t) or is_extension_token(t) for t in tokens
        ):
            return "chord"
        if _looks_like_chord_line(line):
            return "chord"

    if SECTION_RE.match(raw):
        return "section"

    if ROMAN_SECTION_RE.match(raw) or DIGIT_SECTION_RE.match(raw):
        return "section"

    if DIRECTIVE_RE.match(raw) or KEY_VALUE_RE.match(raw):
        return "metadata"

    return "lyric"


def _normalize_words(text: str) -> str:
    """Minúsculas sin acentos y sin puntuación (para comparar marcadores)."""
    folded = unicodedata.normalize("NFKD", text.lower())
    ascii_ = "".join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", ascii_).strip()


def _looks_like_title(line: Line, following: list[Line]) -> bool:
    """True si la línea parece un título (primera línea de letra del documento)."""
    raw = line.raw.strip()
    if len(raw) >= 3 and raw.upper() == raw:
        return True
    if line.tokens and any(t.bold for t in line.tokens):
        # If this is the first line of the document, consider it a title.
        if line.index == 0:
            return True
        # Otherwise, look ahead to the next meaningful line.
        for nxt in following:
            nk = classify_line(nxt)
            if nk == "empty":
                continue
            # Title lines are usually followed by a section, metadata, or a chord line.
            return nk in ("section", "metadata", "chord")
    return False


def _section_label(raw: str) -> str:
    """Etiqueta canónica de un marcador de sección (línea 'section')."""
    rm = ROMAN_SECTION_RE.match(raw)
    if rm:
        return rm.group("roman").upper()
    dm = DIGIT_SECTION_RE.match(raw)
    if dm:
        return dm.group("num")
    m = SECTION_RE.match(raw)
    if m:
        num = m.group("num")
        label = m.group("label").lower()
        canonical = SECTION_NORMALIZE.get(label, label)
        if canonical == "chorus":
            return "chorus"
        if num:
            return num
        return canonical
    return raw.lower()


def _stanza_gap_breaks(ordered: list[Line]) -> set[int]:
    """Índices de línea que abren estrofa por un hueco vertical grande.

    Las líneas se agrupan en regiones de top creciente (un cambio de página
    abre una nueva región y siempre corta estrofa; un retroceso de top en la
    misma página es una frontera de columna de la lectura encadenada y solo
    reinicia la región de huecos). Dentro de cada región, cada hueco se
    compara con la mediana del resto de huecos (leave-one-out); un hueco
    mayor que STANZA_GAP_FACTOR × mediana marca el inicio de una nueva
    estrofa (las hojas reales separan las estrofas con el doble del
    interlineado).
    """
    regions: list[list[tuple[int, float]]] = []
    breaks: set[int] = set()
    for i, (prev, cur) in enumerate(zip(ordered, ordered[1:], strict=False)):
        if cur.page != prev.page:
            regions.append([])
            breaks.add(i + 1)
            continue
        if cur.top < prev.top:
            # Frontera de columna: el flujo de lectura continúa.
            regions.append([])
            continue
        if not regions:
            regions.append([])
        regions[-1].append((i + 1, cur.top - prev.top))
    for region in regions:
        if len(region) < 2:
            continue
        gaps = [gap for _, gap in region]
        for k, (line_index, gap) in enumerate(region):
            others = gaps[:k] + gaps[k + 1 :]
            if gap > STANZA_GAP_FACTOR * statistics.median(others):
                breaks.add(line_index)
    return breaks


# ---------------------------------------------------------------------------
# Pasada de estructura
# ---------------------------------------------------------------------------


@dataclass
class StructurePlan:
    """Resultado de la pasada de estructura sobre las líneas ordenadas.

    En modo ``"fallback"`` solo se rellena ``kinds``; el pipeline clásico
    decide las secciones. En modo ``"format"`` el resto de campos traen la
    estructura ya resuelta por línea.
    """

    mode: str = "fallback"
    kinds: list[str] = field(default_factory=list)
    title_index: int | None = None
    section_of_line: dict[int, str] = field(default_factory=dict)
    stanza_of_line: dict[int, int] = field(default_factory=dict)
    labels_of_line: dict[int, str] = field(default_factory=dict)
    ref_lines: set[int] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)


def _font_fingerprint(line: Line) -> tuple[str, bool, int]:
    """Huella tipográfica dominante de una línea de letra.

    Devuelve (fuente base sin prefijo de subconjunto, negrita, tamaño
    redondeado) ponderando cada variante por número de caracteres, de modo
    que una línea mayoritariamente en negrita cuenta como negrita aunque
    algún token suelto (p. ej. un punto final) esté en fuente regular.
    """
    counts: Counter[tuple[str, bool, int]] = Counter()
    for token in line.tokens:
        font = token.font.split("+")[-1].strip().lower()
        counts[(font, bool(token.bold), round(token.size or 0.0))] += len(token.text)
    if not counts:
        return ("", False, 0)
    return counts.most_common(1)[0][0]


def _special_runs(
    special: set[int],
    lyric_indexes: list[int],
    ordered: list[Line],
    fingerprints: dict[int, tuple[str, bool, int]] | None = None,
) -> list[list[int]]:
    """Rachas contiguas de líneas de letra del clúster especial.

    Las líneas que no son de letra (acordes, vacías, metadatos) no cortan
    una racha; solo la aparición de una línea de letra del clúster
    dominante la cierra. Una línea terminada en puntos suspensivos (u otro
    sufijo de marcador) abre siempre racha nueva: es una referencia al
    estribillo, aunque la precedan líneas del propio estribillo sin ninguna
    letra intercalada. Si se aportan huellas tipográficas, un cambio de
    huella dentro del clúster especial también corta: algunos pliegos
    alternan dos papeles distintos sin fuente dominante entre ellos (el
    pre-estribillo en cursiva pegado al estribillo en negrita, con solo
    líneas de acordes en medio).
    """
    runs: list[list[int]] = []
    for i in lyric_indexes:
        if i in special:
            marker_start = bool(MARKER_SUFFIX_RE.search(ordered[i].raw.strip()))
            fingerprint_changed = (
                fingerprints is not None
                and runs
                and runs[-1]
                and fingerprints[i] != fingerprints[runs[-1][-1]]
            )
            if not runs or (marker_start and runs[-1]) or fingerprint_changed:
                runs.append([])
            runs[-1].append(i)
        elif not runs or runs[-1]:
            runs.append([])
    return [run for run in runs if run]


def _dominant_runs(
    special: set[int], lyric_indexes: list[int], ordered: list[Line]
) -> list[list[int]]:
    """Rachas contiguas de líneas de letra del clúster dominante.

    Simétrica a ``_special_runs`` para el clúster mayoritario: solo corta la
    racha una línea de letra del clúster especial, y una línea terminada en
    puntos suspensivos abre siempre racha nueva (es una referencia, no
    contenido del bloque).
    """
    runs: list[list[int]] = []
    for i in lyric_indexes:
        if i in special:
            if not runs or runs[-1]:
                runs.append([])
            continue
        marker_start = bool(MARKER_SUFFIX_RE.search(ordered[i].raw.strip()))
        if not runs or (marker_start and runs[-1]):
            runs.append([])
        runs[-1].append(i)
    return [run for run in runs if run]


def _match_marker(
    text: str,
    blocks: list[list[int]],
    ordered: list[Line],
    exclude: frozenset[int] = frozenset(),
) -> int:
    """Número del bloque cuyo arranque mejor coincide con el marcador.

    Misma heurística que los marcadores de repetición clásicos: primera
    palabra y línea completa. Devuelve -1 si ningún bloque supera
    MARKER_RATIO. La coincidencia de la línea completa manda; la primera
    palabra solo desempata (varios estribillos suelen empezar igual). Los
    bloques que contengan algún índice de ``exclude`` no se consideran:
    un marcador jamás referencia al bloque al que él mismo pertenece.
    """
    marker_norm = _normalize_words(MARKER_SUFFIX_RE.sub("", text))
    if not marker_norm:
        return -1
    marker_word = marker_norm.split()[0]
    best_block, best_key = -1, (-1.0, -1.0)
    for block_number, block in enumerate(blocks):
        if any(i in exclude for i in block):
            continue
        first_line = _normalize_words(ordered[block[0]].raw)
        first_word = first_line.split()[0] if first_line else ""
        key = (
            difflib.SequenceMatcher(None, marker_norm, first_line).ratio(),
            difflib.SequenceMatcher(None, marker_word, first_word).ratio(),
        )
        if key > best_key:
            best_block, best_key = block_number, key
    if best_block >= 0 and max(best_key) >= MARKER_RATIO:
        return best_block
    return -1


def _derive_label(ref_raw: str, chorus_first_raw: str) -> tuple[str, bool]:
    """Deriva la etiqueta de un estribillo a partir de su referencia.

    Recorre las palabras del arranque del estribillo mientras su forma
    normalizada sea prefijo de la referencia normalizada (sin puntos
    suspensivos). Si la referencia coincide del todo, la coincidencia es
    exacta; si diverge antes (p. ej. 'Es lo que cantan…' frente a
    'Es lo que canta la noche feliz') se entiende como errata y se usa el
    arranque del estribillo bien escrito. Devuelve (etiqueta, exacta).
    """
    ref_clean = MARKER_SUFFIX_RE.sub("", ref_raw).strip()
    ref_norm = _normalize_words(ref_clean)
    taken: list[str] = []
    consumed = ""
    for word in chorus_first_raw.split():
        word_norm = _normalize_words(word)
        if not word_norm:
            continue
        candidate = f"{consumed} {word_norm}".strip()
        if candidate and ref_norm.startswith(candidate) and len(candidate) <= len(ref_norm):
            taken.append(word)
            consumed = candidate
            continue
        break
    if not taken:
        # Salvaguarda: referencia muy parafraseada; tantas palabras del
        # arranque del estribillo como tenga la referencia.
        count = max(len(ref_norm.split()), 1)
        taken = chorus_first_raw.split()[:count]
    label = " ".join(taken).strip()
    return label, _normalize_words(label) == ref_norm


def _is_pure_chord_token(text: str) -> bool:
    """Token con pinta de acorde puro: 'LA', 'Sol7', '+7', '7'…

    Exige que la normalización no arrastre texto extra: normalize_chord
    acepta basura tras el nombre ('la noche buena se va…' produce
    'Am noche buena se va…') y eso delata una letra mal clasificada.
    """
    stripped = text.strip()
    if is_extension_token(stripped):
        return True
    norm = normalize_chord(stripped)
    return norm is not None and " " not in norm


def analyze_structure(ordered: list[Line]) -> StructurePlan:
    """Analiza la estructura del documento a partir de sus líneas ordenadas.

    Ver la cabecera del módulo para las señales utilizadas. Nunca lanza;
    ante cualquier duda devuelve el modo ``"fallback"``.
    """
    plan = StructurePlan()
    plan.kinds = [classify_line(line) for line in ordered]
    # Dos filas de acordes seguidas: si la segunda no parece una fila de
    # acordes real, es una letra mal clasificada y se degrada ('la noche
    # buena se va…'); si lo parece, es una anotación repetida y manda la
    # última (el aligner ignora la primera).
    for i in range(len(plan.kinds) - 1):
        if plan.kinds[i] == "chord" and plan.kinds[i + 1] == "chord":
            tokens = ordered[i + 1].tokens
            if tokens and not all(_is_pure_chord_token(t.text) for t in tokens):
                plan.kinds[i + 1] = "lyric"

    lyric_indexes = [i for i, k in enumerate(plan.kinds) if k == "lyric"]
    if not lyric_indexes:
        return plan

    first_lyric = lyric_indexes[0]
    if _looks_like_title(ordered[first_lyric], ordered[first_lyric + 1 :]):
        plan.title_index = first_lyric

    body = [i for i in lyric_indexes if i != plan.title_index]
    if len(body) < MIN_CHORUS_LINES:
        return plan

    fingerprints = {i: _font_fingerprint(ordered[i]) for i in body}
    dominant = Counter(fingerprints.values()).most_common(1)[0][0]
    special = {i for i, fp in fingerprints.items() if fp != dominant}

    runs = _special_runs(special, body, ordered, fingerprints)
    spec_blocks = [run for run in runs if len(run) >= MIN_CHORUS_LINES]
    dom_runs = _dominant_runs(special, body, ordered)
    dom_blocks = [run for run in dom_runs if len(run) >= MIN_CHORUS_LINES]

    blocks = spec_blocks
    if not blocks:
        return plan

    plan.mode = "format"

    # Referencias clásicas: rachas cortas del clúster especial que apuntan
    # al estribillo cuyo arranque mejor coincide.
    ref_targets: dict[int, int] = {}
    ref_texts: dict[int, str] = {}
    for run in runs:
        if len(run) >= MIN_CHORUS_LINES:
            continue
        index = run[0]
        text = ordered[index].raw.strip()
        number = _match_marker(text, blocks, ordered)
        if number >= 0:
            ref_targets[index] = number
            ref_texts[index] = MARKER_SUFFIX_RE.sub("", text).strip()

    # Modo invertido: hojas donde el clúster especial tipográfico son las
    # coplas (p. ej. versos en negrita) y los estribillos van en fuente
    # normal. Si la vía clásica no encontró referencias pero hay marcadores
    # del clúster dominante que apuntan a rachas dominantes, esos bloques
    # referenciados son los estribillos y el clúster especial pasa a ser
    # material de versos.
    inverted = False
    if not ref_targets and dom_blocks:
        matched: dict[int, int] = {}
        for index in body:
            if index in special:
                continue
            text = ordered[index].raw.strip()
            if not MARKER_SUFFIX_RE.search(text):
                continue
            number = _match_marker(
                text, spec_blocks + dom_blocks, ordered, exclude=frozenset({index})
            )
            if number >= len(spec_blocks):
                matched[index] = number - len(spec_blocks)
        if matched:
            keep = sorted(set(matched.values()))
            remap = {old: new for new, old in enumerate(keep)}
            blocks = [dom_blocks[old] for old in keep]
            ref_targets = {index: remap[number] for index, number in matched.items()}
            ref_texts = {
                index: MARKER_SUFFIX_RE.sub("", ordered[index].raw.strip()).strip()
                for index in matched
            }
            inverted = True

    # Etiquetas: la primera referencia que apunta a cada estribillo fija su
    # etiqueta; si el texto de la referencia no coincide del todo con el
    # arranque del estribillo se asume errata y se usa el arranque bien
    # escrito, avisando del cambio. Solo aportan algo cuando las referencias
    # apuntan a más de un estribillo distinto: con un único destino
    # ({chorus} a secas ya desambigua) no se generan.
    block_labels: dict[int, str] = {}
    if len(set(ref_targets.values())) > 1:
        for index, block_number in sorted(ref_targets.items()):
            label, exact = _derive_label(
                ref_texts[index], ordered[blocks[block_number][0]].raw
            )
            established = block_labels.setdefault(block_number, label)
            if not exact or established != label:
                plan.notes.append(
                    f"La referencia '{ref_texts[index]}' no coincide con el inicio "
                    f"del estribillo; se usa '{established}' como etiqueta"
                )
    if inverted:
        # En el modo invertido las etiquetas nacen de coplas con puntuación
        # final ('Dime,' → 'Dime'): se limpia para las directivas.
        for number, label in list(block_labels.items()):
            cleaned = " ".join(w.rstrip(",;:.!?") for w in label.split()).strip()
            if cleaned and cleaned != label:
                block_labels[number] = cleaned

    # Puente: bloque referenciado cuyas referencias preceden siempre a la
    # referencia de otro bloque y que nunca es destino. Típico pre-estribillo
    # ('Porque olvidaremos…' siempre antes del coro 'Dime…'). Solo cuenta la
    # precedencia repetida: una única lista de reprise final ('coro uno… /
    # coro dos…') no convierte al primero en puente.
    ordered_refs = sorted(ref_targets.items())
    pair_counts: Counter[tuple[int, int]] = Counter()
    has_incoming: set[int] = set()
    for (index_a, target_a), (index_b, target_b) in zip(ordered_refs, ordered_refs[1:]):
        if target_a == target_b:
            continue
        if any(
            j not in ref_targets
            for j in range(index_a + 1, index_b)
            if plan.kinds[j] == "lyric"
        ):
            continue
        pair_counts[(target_a, target_b)] += 1
        has_incoming.add(target_b)
    repeated_out = {source for (source, _), n in pair_counts.items() if n >= 2}
    bridge_numbers = {
        number for number in repeated_out if number not in has_incoming
    }
    referenced = set(ref_targets.values())
    if bridge_numbers >= referenced:
        bridge_numbers = set()

    # Sin referencias la tipografía por sí sola no basta para señalar el
    # estribillo. Solo se invierte la interpretación cuando los bloques
    # especiales son varios, distintos entre sí y no alcanzan a las rachas
    # del clúster dominante: entonces son coplas destacadas (versos) y las
    # rachas dominantes forman el estribillo ('Dime niño': coplas en negrita,
    # estribillos en fuente normal). Si los bloques especiales repitiesen el
    # mismo texto serían el propio estribillo repetido ('Olé, olé, Holanda…')
    # y manda la interpretación clásica; con un único bloque especial tampoco
    # hay señal para invertir.
    plain_flip = (
        not ref_targets
        and len(spec_blocks) >= 2
        and len({_normalize_words(ordered[b[0]].raw) for b in spec_blocks})
        == len(spec_blocks)
        and len(dom_blocks) > len(spec_blocks)
    )

    # Pre-estribillos tipográficos: material del clúster especial sin
    # referencia que precede inmediatamente a material de estribillo (una
    # referencia o un bloque de estribillo) y es claramente más corto que
    # las estrofas del clúster dominante. Son puentes cantados justo antes
    # del estribillo ('Maria y José (4).' en cursiva), separados del verso
    # anterior por su propia tipografía. Requiere la vía clásica con
    # referencias: en los demás modos el mismo patrón es normal (coplas
    # destacadas seguidas de estribillo).
    candidate_pre_bridges: list[list[int]] = []
    if ref_targets and not inverted and dom_blocks:
        verse_lens = sorted(len(run) for run in dom_blocks)
        median_verse = verse_lens[len(verse_lens) // 2]
        if median_verse >= 3:
            candidate_sets: list[set[int]] = []
            for run in runs:
                if set(run) & set(ref_targets):
                    continue
                if len(run) * 2 > median_verse:
                    continue
                j = run[-1] + 1
                while j < len(plan.kinds) and plan.kinds[j] in (
                    "empty",
                    "chord",
                    "metadata",
                ):
                    j += 1
                if j >= len(plan.kinds) or plan.kinds[j] != "lyric":
                    continue
                target_number = next(
                    (n for n, block in enumerate(blocks) if j in block), -1
                )
                follows_chorus = j in ref_targets or (
                    target_number >= 0
                    and target_number not in bridge_numbers
                    and set(blocks[target_number]) not in candidate_sets
                )
                if follows_chorus:
                    # Debe ser tipográficamente distinto del estribillo al
                    # que precede: si comparte fuente con él es otro
                    # estribillo (Campanas de Navidad), no un puente.
                    chorus_index = j if j in ref_targets else blocks[target_number][0]
                    if fingerprints[run[0]] == fingerprints[chorus_index]:
                        follows_chorus = False
                if follows_chorus:
                    candidate_sets.append(set(run))
                    candidate_pre_bridges.append(run)

    candidate_frozensets = {frozenset(run) for run in candidate_pre_bridges}
    pre_bridge_blocks = {
        number
        for number, block in enumerate(blocks)
        if frozenset(block) in candidate_frozensets
    }
    # Preestribillos que no alcanzan a ser bloque (una sola línea): cada
    # racha corta será su propia estrofa de puente.
    block_frozensets = {frozenset(block) for block in blocks}
    short_pre_bridges = [
        run for run in candidate_pre_bridges if frozenset(run) not in block_frozensets
    ]

    # Secciones y estrofas por línea.
    used_ids: set[int] = set()

    def new_id() -> int:
        ident = 1
        while ident in used_ids:
            ident += 1
        used_ids.add(ident)
        return ident

    block_stanza = {number: new_id() for number in range(len(blocks))}
    if plain_flip:
        block_section = {number: "verse" for number in range(len(blocks))}
    else:
        block_section = {
            number: (
                "bridge"
                if number in bridge_numbers or number in pre_bridge_blocks
                else "chorus"
            )
            for number in range(len(blocks))
        }
    short_pre_stanza = {run[0]: new_id() for run in short_pre_bridges}
    for index, number in ref_targets.items():
        plan.stanza_of_line[index] = block_stanza[number]
        plan.ref_lines.add(index)
        plan.labels_of_line[index] = block_labels.get(number, "")
        # La referencia hereda la sección de su bloque para que el
        # serializador emita {chorus: …} o {bridge: …} según corresponda.
        plan.section_of_line[index] = block_section[number]

    gap_breaks = _stanza_gap_breaks(ordered)

    def dominant_flow_resumes(after: int) -> bool:
        """Tras una línea vacía, ¿continúa letra del clúster dominante?

        Solo se usa en modo volteado: un vacío dentro del flujo dominante es
        espaciado del propio estribillo ('Resuenen con alegria' / vacío /
        'los cánticos…'), no separación de estrofas. Los saltos verticales
        y las líneas del clúster especial sí cortan.
        """
        j = after
        while j < len(plan.kinds) and plan.kinds[j] in ("empty", "chord", "metadata"):
            j += 1
        return (
            j < len(plan.kinds)
            and plan.kinds[j] == "lyric"
            and j not in special
            and j not in gap_breaks
        )

    current_verse = 0
    pending_explicit = ""
    last_lyric_raw = ""
    for i, kind in enumerate(plan.kinds):
        if kind == "empty":
            if plain_flip and dominant_flow_resumes(i + 1):
                continue
            # Un vacío cierra estrofa salvo que la letra termine en
            # dos puntos: la frase continúa y la hoja solo dejó aire de
            # más ('sonríe de orgullo y cariño:').
            if not last_lyric_raw.rstrip().endswith(":"):
                current_verse = 0
            continue
        if kind == "lyric":
            last_lyric_raw = ordered[i].raw
        if i in gap_breaks:
            current_verse = 0
        if kind == "metadata":
            continue
        if kind == "section":
            current_verse = 0
            pending_explicit = _section_label(ordered[i].raw.strip())
            continue
        if kind == "chord":
            continue
        if i == plan.title_index:
            continue
        if i in short_pre_stanza:
            plan.stanza_of_line[i] = short_pre_stanza[i]
            plan.section_of_line[i] = "bridge"
            current_verse = 0
            pending_explicit = ""
            continue
        if any(i in block for block in blocks):
            number = next(n for n, block in enumerate(blocks) if i in block)
            plan.stanza_of_line[i] = block_stanza[number]
            plan.section_of_line[i] = block_section[number]
            plan.labels_of_line[i] = block_labels.get(number, "")
            pending_explicit = ""
            if plain_flip or block_section[number] == "bridge":
                # El bloque (copla destacada o puente) corta el flujo
                # dominante: lo que venga después abre estrofa nueva.
                current_verse = 0
            continue
        if i in plan.ref_lines:
            continue
        if current_verse == 0:
            current_verse = new_id()
        plan.stanza_of_line[i] = current_verse
        plan.section_of_line[i] = pending_explicit or (
            "chorus" if plain_flip else "verse"
        )

    return plan
