from __future__ import annotations

import pdfplumber

from ..io import Layout, Line, Token
from ..layout import split_word_columns

LINE_TOLERANCE = 3.0
BLANK_LINE_GAP_FACTOR = 1.6
# Separadores dibujados: objetos vectoriales o imágenes muy planos y
# suficientemente anchos que el pliego usa para cerrar visualmente una
# estrofa aunque el interlineado no varíe.
RULE_MAX_HEIGHT = 2.0
RULE_MIN_WIDTH = 12.0
RULE_CLEARANCE = 0.5


def _is_bold(fontname: str) -> bool:
    return any(flag in fontname for flag in ("Bold", "Black", "-B"))


def _insert_rule_breaks(page_no: int, rows: list[Line], page) -> None:
    """Inserta líneas vacías sintéticas allí donde la página dibuja una regla
    horizontal entre dos filas de texto.

    Algunos pliegos reales separan las estrofas con pequeñas líneas
    horizontales (imágenes u objetos vectoriales planos) sin dejar más
    espacio vertical del habitual. Cada regla que quede dentro del hueco
    vertical entre dos filas consecutivas se convierte en una línea
    ``kind="empty"``, que cierra estrofa igual que un salto de párrafo.
    Las reglas por encima o por debajo de todo el texto (cabeceras
    decorativas) se ignoran: exigen fila anterior y posterior con holgura.
    """
    if not rows:
        return
    candidates: list[float] = []
    for key in ("line", "rect", "curve", "image"):
        for obj in page.objects.get(key, []):
            height = float(obj["bottom"]) - float(obj["top"])
            width = float(obj["x1"]) - float(obj["x0"])
            if height > RULE_MAX_HEIGHT or width < RULE_MIN_WIDTH:
                continue
            top = float(obj["top"])
            bottom = float(obj["bottom"])
            prev = max(
                (r for r in rows if r.bottom <= top),
                key=lambda r: r.bottom,
                default=None,
            )
            nxt = min(
                (r for r in rows if r.top >= bottom),
                key=lambda r: r.top,
                default=None,
            )
            if (
                prev is None
                or nxt is None
                or top - prev.bottom <= RULE_CLEARANCE
                or nxt.top - bottom <= RULE_CLEARANCE
            ):
                continue
            candidates.append(top)
    if not candidates:
        return
    candidates.sort()
    merged: list[float] = []
    for top in candidates:
        if not merged or top - merged[-1] > LINE_TOLERANCE:
            merged.append(top)
    separators = [
        Line(page=page_no, index=0, top=top, bottom=top + RULE_MAX_HEIGHT, kind="empty")
        for top in merged
    ]
    rows[:] = sorted(rows + separators, key=lambda r: r.top)
    for i, row in enumerate(rows):
        row.index = i


def _build_rows(page_no: int, words: list[dict]) -> list[Line]:
    rows: list[Line] = []
    current: Line | None = None
    last_bottom: float | None = None

    for w in words:
        size = float(w.get("size") or 0)
        font = str(w.get("fontname") or "")
        if current is None:
            current = Line(page=page_no, index=len(rows), top=w["top"], bottom=w["bottom"])
            rows.append(current)
        elif abs(w["top"] - current.top) <= LINE_TOLERANCE:
            pass
        else:
            if last_bottom is not None and w["top"] - last_bottom > BLANK_LINE_GAP_FACTOR * (
                current.bottom - current.top + 1e-6
            ):
                rows.append(
                    Line(
                        page=page_no,
                        index=len(rows),
                        top=last_bottom,
                        bottom=w["top"],
                        kind="empty",
                    )
                )
            current = Line(page=page_no, index=len(rows), top=w["top"], bottom=w["bottom"])
            rows.append(current)

        current.tokens.append(
            Token(
                text=w["text"],
                x0=w["x0"],
                x1=w["x1"],
                top=w["top"],
                bottom=w["bottom"],
                size=size,
                font=font,
                bold=_is_bold(font),
            )
        )
        current.bottom = max(current.bottom, w["bottom"])
        current.raw = " ".join(t.text for t in current.tokens)
        last_bottom = w["bottom"]

    return rows


class PdfReader:
    name = "pdf"
    extensions = (".pdf",)

    def extract(self, path: str) -> Layout:
        layout = Layout(source_path=path, source_type="pdf")
        with pdfplumber.open(path) as pdf:
            for page_no, page in enumerate(pdf.pages):
                words = page.extract_words(extra_attrs=["fontname", "size"])
                page_rows: list[Line] = []
                # Columnas de lectura: cada columna se filma por separado
                # (filas y saltos en blanco propios) antes de concatenar.
                for col_words in split_word_columns(words):
                    col_rows = _build_rows(page_no, col_words)
                    _insert_rule_breaks(page_no, col_rows, page)
                    page_rows.extend(col_rows)
                for i, row in enumerate(page_rows):
                    row.index = i
                layout.lines.extend(page_rows)
        return layout


extract = PdfReader().extract
