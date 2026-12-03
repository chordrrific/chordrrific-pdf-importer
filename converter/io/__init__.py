"""Public I/O API for the converter.

Exports the core dataclasses and utility functions used throughout the codebase.
The implementation lives in ``models.py`` (dataclasses) and ``json_io.py``
(I/O helpers). Keeping the imports here preserves the original public import
path ``converter.io`` for the rest of the project and the tests.
"""

from .json_io import (
    load_json,
    load_layout,
    load_song,
    save_json,
)
from .models import (
    AlignedLine,
    AlignedSong,
    ChordPlacement,
    Layout,
    Line,
    Token,
)

__all__ = [
    "Token",
    "Line",
    "Layout",
    "ChordPlacement",
    "AlignedLine",
    "AlignedSong",
    "save_json",
    "load_json",
    "load_layout",
    "load_song",
]
