#!/usr/bin/env python3
"""Estimate how wide a title renders in Google's desktop results (Arial, 20px).

Widths are Arial/Helvetica advance widths in 1/1000 em, scaled to 20px. Accented Latin letters use
their base letter. Any glyph not in the table (CJK, emoji, most other scripts) counts as a full
em (20px), so wide scripts are never falsely passed.

    python3 pixel_width.py "Best Podcast Hosting 2026: 9 Hosts Tested"
"""
from __future__ import annotations

import argparse
import sys
import unicodedata

FONT_PX = 20
UNKNOWN_PX = 20.0

_ASCII = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191, "(": 333, ")": 333,
    "*": 389, "+": 584, ",": 278, "-": 333, ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584,
    ">": 584, "?": 556, "@": 1015, "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333,
    "{": 334, "|": 260, "}": 334, "~": 584,
    "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278, "J": 500,
    "K": 667, "L": 556, "M": 833, "N": 722, "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611,
    "U": 722, "V": 667, "W": 944, "X": 667, "Y": 667, "Z": 611,
    "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556, "h": 556, "i": 222, "j": 222,
    "k": 500, "l": 222, "m": 833, "n": 556, "o": 556, "p": 556, "q": 556, "r": 333, "s": 500, "t": 278,
    "u": 556, "v": 500, "w": 722, "x": 500, "y": 500, "z": 500,
}
_ASCII.update({d: 556 for d in "0123456789"})
_EXTRA = {
    "–": 556, "—": 1000, "‘": 222, "’": 222, "“": 333, "”": 333,
    "…": 1000, "·": 278, "•": 350, " ": 278, "«": 556, "»": 556,
    "©": 737, "®": 737, "™": 1000, "ß": 611, "æ": 889, "Æ": 1000,
    "ø": 611, "Ø": 778, "€": 556, "£": 556,
}


def char_px(ch: str) -> float:
    units = _ASCII.get(ch) or _EXTRA.get(ch)
    if units is None:
        base = unicodedata.normalize("NFD", ch)[:1]
        units = _ASCII.get(base) if base != ch else None
    if units is None:
        if unicodedata.category(ch).startswith("M"):   # combining mark: no advance
            return 0.0
        return UNKNOWN_PX
    return units * FONT_PX / 1000


def title_px(text: str) -> int:
    return int(round(sum(char_px(c) for c in text or "")))


def main() -> int:
    ap = argparse.ArgumentParser(description="Estimate the pixel width of a title in 20px Arial.")
    ap.add_argument("text", nargs="+", help="title text")
    a = ap.parse_args()
    t = " ".join(a.text)
    print(f"{title_px(t)} px, {len(t)} characters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
