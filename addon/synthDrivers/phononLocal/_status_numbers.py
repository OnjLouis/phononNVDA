# SPDX-License-Identifier: GPL-2.0-or-later
"""Read short status-style numbers using the selected voice's language."""

import ctypes as C
from functools import cache, lru_cache
import re
import sys
from unicodedata import decimal

_SYSTEM_DLL = 0x00000800  # LOAD_LIBRARY_SEARCH_SYSTEM32
_NUMBER_SPELLOUT = 5      # UNUM_SPELLOUT
_VALID_LOCALE = 1         # ULOC_VALID_LOCALE
_LANGUAGES = {
    "ar": ("ar", "\u0628\u0627\u0644\u0645\u0626\u0629"), "de": ("de-DE", "Prozent"), "es": ("es-ES", "por ciento"),
    "fi": ("fi-FI", "prosenttia"), "fr": ("fr-FR", "pour cent"),
    "hi": ("hi-IN", "\u092a\u094d\u0930\u0924\u093f\u0936\u0924"), "it": ("it-IT", "per cento"),
    "ja": ("ja-JP", "\u30d1\u30fc\u30bb\u30f3\u30c8"), "ko": ("ko-KR", "\ud37c\uc13c\ud2b8"),
    "nl": ("nl-NL", "procent"), "no": ("nb-NO", "prosent"), "pl": ("pl-PL", "procent"),
    "pt": ("pt-PT", "por cento"), "sv": ("sv-SE", "procent"),
}
_CARDINAL = re.compile(r"0|[1-9][0-9]{0,3}")
_CLOCK = re.compile(r"([01]?[0-9]|2[0-3]):([0-5][0-9])(?::([0-5][0-9]))?")
_PERCENT = re.compile(r"([^\d/\\%@:\r\n]{1,48}[:,]\s*)?([0-9]{1,3})\s*(\S.*?)")
_BARS = re.compile(r"([0-5]) av ([1-5]) stolper")
_IGNORABLE = str.maketrans("", "", "\u061c\u200e\u200f")
_FORMAT_PADDING = str.maketrans("", "", "\u00ad\u200b")


@cache
def _win_icu():
    if sys.platform != "win32":
        return None
    try:
        dll = C.CDLL("icu.dll", winmode=_SYSTEM_DLL)
        status = C.POINTER(C.c_int32)
        dll.unum_open.argtypes = (C.c_int32, C.c_void_p, C.c_int32, C.c_char_p, C.c_void_p, status)
        dll.unum_open.restype = C.c_void_p
        dll.unum_close.argtypes, dll.unum_close.restype = (C.c_void_p,), None
        dll.unum_formatInt64.argtypes = (C.c_void_p, C.c_int64, C.POINTER(C.c_wchar), C.c_int32, C.c_void_p, status)
        dll.unum_formatInt64.restype = C.c_int32
        dll.unum_getLocaleByType.argtypes = (C.c_void_p, C.c_int32, status)
        dll.unum_getLocaleByType.restype = C.c_char_p
    except (OSError, AttributeError):
        return None
    return dll


@lru_cache(maxsize=512)
def _spell(value, locale):
    dll = _win_icu()
    if dll is None:
        return None
    status = C.c_int32()
    handle = dll.unum_open(_NUMBER_SPELLOUT, None, 0, locale.encode("ascii"), None, C.byref(status))
    if not handle:
        return None
    try:
        if status.value > 0:
            return None
        status.value = 0
        actual = dll.unum_getLocaleByType(handle, _VALID_LOCALE, C.byref(status))
        expected = locale.partition("-")[0]
        if status.value > 0 or not actual or actual.decode("ascii").partition("_")[0] not in (
            ("nb", "no") if expected == "nb" else (expected,)
        ):
            return None
        status.value = 0
        out = C.create_unicode_buffer(256)
        length = dll.unum_formatInt64(handle, value, out, len(out), None, C.byref(status))
        if status.value > 0 or not 0 < length < len(out):
            return None
        text = out.value.translate(_FORMAT_PADDING)
        return text if text and not any(c.isdecimal() for c in text) else None
    finally:
        dll.unum_close(handle)


def prompt(text, language, voice_locale=None):
    if language not in _LANGUAGES or len(text) > 96 or not any(c.isdecimal() for c in text):
        return text
    locale, percent_word = _LANGUAGES[language]
    if language == "pt" and (voice_locale or "").replace("_", "-").lower() == "pt-br":
        locale = "pt-BR"
    value = "".join(str(decimal(c)) if c.isdecimal() else c for c in text.translate(_IGNORABLE)).strip(" \t")

    def words(raw):
        return _spell(int(raw), locale)

    if _CARDINAL.fullmatch(value):
        return words(value) or text
    if match := _CLOCK.fullmatch(value):
        parts = match.groups()
        spoken = [words(part) for part in parts if part is not None]
        if not all(spoken):
            return text
        if language == "ja":
            return "".join(word + unit for word, unit in zip(spoken, "\u6642\u5206\u79d2"))
        if language == "ko":
            return " ".join(word + " " + unit for word, unit in zip(spoken, "\uc2dc\ubd84\ucd08"))
        for index, part in enumerate(parts[1:len(spoken)], start=1):
            if part.startswith("0"):
                zero = words("0")
                if not zero:
                    return text
                spoken[index] = zero + " " + spoken[index]
        return " ".join(spoken)
    if match := _PERCENT.fullmatch(value):
        label, amount, suffix = match.groups()
        if int(amount) <= 100 and suffix.casefold() in ("%", "\u066a", "\uff05", percent_word.casefold()):
            if spoken := words(amount):
                return (label or "") + spoken + ("" if language == "ja" else " ") + percent_word
    if language == "no" and (match := _BARS.fullmatch(value)):
        level, total = match.groups()
        if level <= total and (current := words(level)) and (maximum := words(total)):
            return f"{current} av {maximum} stolper"
    return text
