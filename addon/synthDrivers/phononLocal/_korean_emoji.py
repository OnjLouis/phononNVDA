# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline emoji TTS names, derived from CLDR 48 and Unicode 17."""
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=10)
def _names(language):
    try:
        with Path(__file__).with_name(f"phonon-{language}-emoji.tsv").open(encoding="utf-8") as source:
            return dict(line.rstrip("\n").split("\t", 1) for line in source)
    except (OSError, ValueError):
        return {}


def expand(text, language="ko"):
    if language == "nb":
        language = "no"
    if not any(ord(c) >= 0x2000 and not "\uac00" <= c <= "\ud7a3" for c in text):
        return text
    names = _names(language)
    if not names:
        return text
    result = []
    start = 0
    while start < len(text):
        end = min(len(text), start + 10)
        while end > start and text[start:end] not in names:
            end -= 1
        if end == start or text[end:end + 1] == "\ufe0e":
            result.append(text[start])
            start += 1
            continue
        if result and not result[-1][-1].isspace():
            result.append(" ")
        result.append(names[text[start:end]])
        if end < len(text) and not text[end].isspace() and not (language == "pl" and text[end] == ","):
            result.append(" ")
        start = end
    return "".join(result)
