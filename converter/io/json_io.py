"""I/O helpers for the converter.

Provides a thin wrapper around the datamodels defined in ``models.py``.
Functions are deliberately small so they can be used independently in tests
and the CLI without pulling in heavy dependencies.
"""

from __future__ import annotations

import json

from .models import AlignedSong, Layout


def save_json(data: dict, path: str) -> None:
    """Save ``data`` as pretty‑printed JSON.

    ``path`` is a string because the historical API used a plain path.
    ``ensure_ascii=False`` preserves non‑ASCII characters (tildes, etc.).
    """
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def load_json(path: str) -> dict:
    """Load a JSON file written by :func:`save_json`."""
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_layout(path: str) -> Layout:
    """Read a layout JSON file and return a :class:`Layout`."""
    return Layout.from_dict(load_json(path))


def load_song(path: str) -> AlignedSong:
    """Read an aligned‑song JSON file and return a :class:`AlignedSong`."""
    return AlignedSong.from_dict(load_json(path))
