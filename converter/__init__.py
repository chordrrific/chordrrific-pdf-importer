from __future__ import annotations

from .align import align
from .chordpro import song_to_chordpro
from .io import AlignedSong, Layout, load_layout, load_song
from .readers import PdfReader

__all__ = [
    "extract",
    "align",
    "convert",
    "song_to_chordpro",
    "load_layout",
    "load_song",
    "Layout",
    "AlignedSong",
]

__version__ = "0.2.0"


def extract(path: str) -> Layout:
    return PdfReader().extract(path)


def convert(path: str) -> AlignedSong:
    return align(extract(path))
