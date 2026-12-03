"""ChordPro serializer.

The public function ``song_to_chordpro`` converts an :class:`AlignedSong`
into the textual ChordPro representation, handling metadata, section blocks,
{chorus} references and embedded chords.
"""

from __future__ import annotations

from .io import AlignedLine, AlignedSong

DIRECTIVE_KEYS: tuple[str, ...] = (
    "title",
    "subtitle",
    "artist",
    "key",
    "capo",
    "tempo",
    "time",
    "album",
    "year",
)

_ROMAN_NUMERALS: frozenset[str] = frozenset(
    {"I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX"}
)


def _is_numeral_label(section: str) -> bool:
    label = section.strip()
    return label.upper() in _ROMAN_NUMERALS or label.isdigit()


def _section_block(section: str, label: str = "") -> tuple[str, str] | None:
    if not section:
        return None
    name = section.strip().lower().replace("-", "")
    suffix = f": {label}" if label else ""
    if name == "chorus":
        return (f"{{start_of_chorus{suffix}}}", "{end_of_chorus}")
    if name == "verse":
        return (f"{{start_of_verse{suffix}}}", "{end_of_verse}")
    if name == "prechorus":
        return (f"{{start_of_prechorus{suffix}}}", "{end_of_prechorus}")
    if _is_numeral_label(section):
        return (f"{{start_of_verse {section.strip().upper()}}}", "{end_of_verse}")
    return (f"{{start_of_{name}{suffix}}}", f"{{end_of_{name}}}")


def _render_line(line: AlignedLine) -> str:
    if not line.lyrics:
        return ""
    by_position: dict[int, list[str]] = {}
    for placement in line.chords:
        pos = min(placement.position, len(line.lyrics))
        by_position.setdefault(pos, []).append(placement.chord)
    parts: list[str] = []
    cursor = 0
    for pos in sorted(by_position):
        parts.append(line.lyrics[cursor:pos])
        for chord in by_position[pos]:
            parts.append(f"[{chord}]")
        cursor = pos
    parts.append(line.lyrics[cursor:])
    return "".join(parts)


def song_to_chordpro(
    song: AlignedSong,
    include_metadata: bool = True,
    section_markers: bool = True,
) -> str:
    output: list[str] = []
    if include_metadata:
        for key in DIRECTIVE_KEYS:
            if key in song.metadata:
                output.append(f"{{{key}: {song.metadata[key]}}}")
    if output and song.lines:
        output.append("")
    previous_section = ""
    previous_stanza: int | None = None
    previous_label = ""
    open_block: tuple[str, str] | None = None
    after_chorus = False
    for index, line in enumerate(song.lines):
        if line.kind == "chorus":
            if section_markers:
                if open_block is not None:
                    output.append(open_block[1])
                    output.append("")
                    open_block = None
                if output and output[-1] != "":
                    output.append("")
                key = line.section.strip().lower() or "chorus"
                output.append(f"{{{key}: {line.label}}}" if line.label else f"{{{key}}}")
                previous_section = ""
                previous_stanza = None
                previous_label = ""
                after_chorus = True
            continue
        if section_markers:
            block = _section_block(line.section, line.label)
            if (
                line.section != previous_section
                or line.stanza != previous_stanza
                or line.label != previous_label
            ):
                if open_block is not None:
                    output.append(open_block[1])
                    if block is not None or index != len(song.lines) - 1:
                        output.append("")
                    open_block = None
                if block:
                    if after_chorus:
                        output.append("")
                    output.append(block[0])
                    open_block = block
        previous_section = line.section
        previous_stanza = line.stanza
        previous_label = line.label
        after_chorus = False
        output.append(_render_line(line))
    if open_block:
        output.append(open_block[1])
    return "\n".join(output) + "\n"
