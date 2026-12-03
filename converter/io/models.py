"""Data models for the converter.

This module defines the dataclasses used throughout the project:
- Token, Line, Layout – the raw layout extracted from a source document.
- ChordPlacement, AlignedLine, AlignedSong – the aligned representation after
  chords have been matched to lyrics.

All classes provide `to_dict` / `from_dict` helpers for JSON round‑trip.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


def _require(data: dict[str, Any], cls: str, key: str) -> Any:
    """Return the value for ``key`` or raise a clear ``ValueError``.

    The original implementation lived in ``converter.io``; it is kept here
    unchanged to preserve the exact error messages expected by the tests.
    """
    if key not in data:
        raise ValueError(f"{cls}.from_dict: falta la clave obligatoria '{key}'")
    return data[key]


# ---------------------------------------------------------------------------
# Raw layout models
# ---------------------------------------------------------------------------


@dataclass
class Token:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    font: str = ""
    bold: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Token:
        """Reconstruct a ``Token`` from the dict produced by ``to_dict``.

        The exact field validation mirrors the original implementation.
        """
        return cls(
            text=_require(data, cls.__name__, "text"),
            x0=_require(data, cls.__name__, "x0"),
            x1=_require(data, cls.__name__, "x1"),
            top=_require(data, cls.__name__, "top"),
            bottom=_require(data, cls.__name__, "bottom"),
            size=_require(data, cls.__name__, "size"),
            font=data.get("font", ""),
            bold=data.get("bold", False),
        )


@dataclass
class Line:
    page: int
    index: int
    top: float
    bottom: float
    tokens: list[Token] = field(default_factory=list)
    kind: str = "unknown"
    raw: str = ""
    column: int = 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tokens"] = [t.to_dict() for t in self.tokens]
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Line:
        """Reconstruct a ``Line`` from the dict produced by ``to_dict``.

        ``tokens`` are rebuilt using ``Token.from_dict``.
        """
        return cls(
            page=_require(data, cls.__name__, "page"),
            index=_require(data, cls.__name__, "index"),
            top=_require(data, cls.__name__, "top"),
            bottom=_require(data, cls.__name__, "bottom"),
            tokens=[Token.from_dict(t) for t in data.get("tokens", [])],
            kind=data.get("kind", "unknown"),
            raw=data.get("raw", ""),
            column=data.get("column", 0),
        )


@dataclass
class Layout:
    source_path: str
    source_type: str
    lines: list[Line] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_type": self.source_type,
            "lines": [line.to_dict() for line in self.lines],
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Layout:
        """Reconstruct a ``Layout`` from the dict produced by ``to_dict``.

        ``lines`` are rebuilt using ``Line.from_dict``.
        """
        return cls(
            source_path=_require(data, cls.__name__, "source_path"),
            source_type=_require(data, cls.__name__, "source_type"),
            lines=[Line.from_dict(line) for line in data.get("lines", [])],
            notes=data.get("notes", []),
        )


# ---------------------------------------------------------------------------
# Aligned representation models
# ---------------------------------------------------------------------------


@dataclass
class ChordPlacement:
    chord: str
    position: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChordPlacement:
        """Reconstruct a ``ChordPlacement`` from the dict produced by ``to_dict``."""
        return cls(
            chord=_require(data, cls.__name__, "chord"),
            position=_require(data, cls.__name__, "position"),
        )


@dataclass
class AlignedLine:
    lyrics: str
    chords: list[ChordPlacement] = field(default_factory=list)
    section: str = ""
    kind: str = "lyric"
    stanza: int = 0
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "lyrics": self.lyrics,
            "chords": [c.to_dict() for c in self.chords],
            "section": self.section,
            "kind": self.kind,
            "stanza": self.stanza,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AlignedLine:
        """Reconstruct an ``AlignedLine`` from the dict produced by ``to_dict``."""
        return cls(
            lyrics=_require(data, cls.__name__, "lyrics"),
            chords=[ChordPlacement.from_dict(c) for c in data.get("chords", [])],
            section=data.get("section", ""),
            kind=data.get("kind", "lyric"),
            stanza=data.get("stanza", 0),
            label=data.get("label", ""),
        )


@dataclass
class AlignedSong:
    source_path: str
    metadata: dict[str, Any] = field(default_factory=dict)
    lines: list[AlignedLine] = field(default_factory=list)
    confidence: float = 1.0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "metadata": self.metadata,
            "lines": [line.to_dict() for line in self.lines],
            "confidence": self.confidence,
            "warnings": self.warnings,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AlignedSong:
        """Reconstruct an ``AlignedSong`` from the dict produced by ``to_dict``."""
        return cls(
            source_path=_require(data, cls.__name__, "source_path"),
            metadata=data.get("metadata", {}),
            lines=[AlignedLine.from_dict(line) for line in data.get("lines", [])],
            confidence=data.get("confidence", 1.0),
            warnings=data.get("warnings", []),
        )
