"""Normalización de Layout: reparto de las palabras en columnas de lectura.

Los lead sheets suelen tener varias columnas paralelas (p. ej. dos
estrofas lado a lado). Este módulo detecta los canales verticales
vacíos en cada página y devuelve las palabras separadas por columnas,
de modo que las filas se construyen ya en orden de lectura.
"""

from __future__ import annotations

# Canales a nivel de palabra (usados antes de construir filas): el corte
# mínimo entre columnas y las filas visuales mínimas que debe haber a cada
# lado para aceptarlo. Los pliegos reales de dos columnas dejan canales de
# ~40-110pt; una anotación suelta ('(bis)') no llega al mínimo de filas.
WORD_GUTTER_MIN = 36.0
GUTTER_MIN_ROWS_SIDE = 3
GUTTER_ROW_TOLERANCE = 3.0


def split_word_columns(words: list[dict]) -> list[list[dict]]:
    """Reparte las palabras de una página en columnas de lectura.

    Detecta canales verticales vacíos en toda la altura de la página a
    partir de la ocupación horizontal de las palabras: el canal no exige
    que las filas lo crucen, basta con que ninguna palabra de la página
    lo pise, lo que cubre pliegos donde solo unas pocas filas abarcan
    ambas columnas. Un canal se acepta si mide al menos
    ``WORD_GUTTER_MIN`` y deja a cada lado suficientes filas visuales
    (``GUTTER_MIN_ROWS_SIDE``): la anotación suelta a media página no crea
    columna.

    Devuelve una lista con las palabras de cada columna, ordenadas por
    (top, x0); sin canal detectado devuelve la página entera como única
    columna.
    """
    if not words:
        return []
    spans = sorted((float(w["x0"]), float(w["x1"])) for w in words)
    merged: list[list[float]] = []
    for x0, x1 in spans:
        if merged and x0 <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], x1)
        else:
            merged.append([x0, x1])

    boundaries: list[float] = []
    for prev, nxt in zip(merged, merged[1:], strict=False):
        if nxt[0] - prev[1] < WORD_GUTTER_MIN:
            continue
        mid = (prev[1] + nxt[0]) / 2
        left_rows = {
            round(float(w["top"]) / GUTTER_ROW_TOLERANCE)
            for w in words
            if float(w["x1"]) <= mid
        }
        right_rows = {
            round(float(w["top"]) / GUTTER_ROW_TOLERANCE)
            for w in words
            if float(w["x0"]) >= mid
        }
        if (
            len(left_rows) >= GUTTER_MIN_ROWS_SIDE
            and len(right_rows) >= GUTTER_MIN_ROWS_SIDE
        ):
            boundaries.append(mid)

    if not boundaries:
        return [sorted(words, key=lambda w: (w["top"], w["x0"]))]
    columns: list[list[dict]] = [[] for _ in range(len(boundaries) + 1)]
    for w in words:
        col = sum(1 for b in boundaries if float(w["x0"]) >= b)
        columns[col].append(w)
    return [
        sorted(col, key=lambda w: (w["top"], w["x0"]))
        for col in columns
        if col
    ]
