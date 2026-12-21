# SPDX-License-Identifier: GPL-2.0-or-later
"""Opcjonalna ochrona początku wypowiedzi w osobnych modelach językowych."""
from array import array
import ctypes

from ._runtime import MAX_INPUT, SAMPLE_RATE, NativeError, language


# Wprowadzenia są danymi dla danego modelu, nie etykietami do tłumaczenia.
_PREFIXES = {
    "ar": "تنبيه. ",
    "fi": "Huomio. ",
    "hi": "ध्यान दें। ",
    "it": "Avviso. ",
    "ja": "お知らせ。 ",
    "ko": "안내. ",
    "nl": "Luister. ",
    "no": "Varsel. ",
    "pl": "Uwaga. ",
    "sv": "Varning. ",
}
_ENDINGS = (".", "!", "?", "。", "！", "？", "؟", "।", "॥")
_MS = SAMPLE_RATE // 1000
_FRAME = 5 * _MS
_MARGIN = 120 * _MS
_LIMIT = 1350 * _MS
_QUIET_ENERGY = _FRAME * 0.0025 ** 2  # RMS około -52 dBFS


def eligible(text, locale="pl"):
    code = language(locale)
    prefix = _PREFIXES.get(code)
    if not prefix or len(text) + len(prefix) > MAX_INPUT:
        return False
    sentence = text.strip().rstrip('"\u201d\u2019\u00bb\u300d\u300f')
    if not sentence.endswith(_ENDINGS):
        return False
    # NVDA może przekazać literowany ciąg jako pojedyncze znaki rozdzielone spacjami.
    # Nie dziel słowa przy każdym znaku łączącym np. w hindi.
    lengths = [sum(c.isalpha() for c in word) for word in sentence.split()]
    if not any(n >= 2 for n in lengths):
        return False
    # Japoński nie wymaga spacji, a sylaby hangul są pojedynczymi znakami.
    if code == "ja":
        return sum(c.isalpha() and ("\u3041" <= c <= "\u30ff" or "\u3400" <= c <= "\u9fff")
                   for c in sentence) >= 8
    if code == "ko":
        return sum("\uac00" <= c <= "\ud7a3" for c in sentence) >= 8
    return len(sentence) >= (20 if code == "pl" else 18) and sum(n > 0 for n in lengths) >= 3


class _Start:
    def __init__(self, sink):
        self.sink = sink
        self.started = False
        self.pending = array("f")
        self.position = 0
        self.quiet = 0
        self.voiced = 0

    def __call__(self, pcm, count):
        if self.started:
            return self.sink(pcm, count)
        if not count:
            return True
        if not pcm or count > 2 * SAMPLE_RATE:
            return False
        # Wskaźnik z silnika jest ważny wyłącznie w bieżącym wywołaniu.
        data = self.pending
        data.frombytes(ctypes.string_at(pcm, count * data.itemsize))
        while self.position + _FRAME <= len(data) and self.position <= _LIMIT:
            pos = self.position
            self.position += _FRAME
            energy = sum(x * x for x in data[pos:pos + _FRAME])
            if energy < _QUIET_ENERGY:
                self.quiet += _FRAME
                continue
            if self.quiet >= 250 * _MS:
                # Wymagaj głosu, a potem jednej wyraźnej pauzy po wprowadzeniu.
                # Nie szukaj kolejnej pauzy we właściwym tekście.
                if not (self.voiced >= 200 * _MS
                        and 400 * _MS <= pos - self.quiet <= 650 * _MS
                        and pos >= 750 * _MS):
                    return False
                offset = pos - _MARGIN
                size = len(data) - offset
                block = (ctypes.c_float * size).from_buffer(data, offset * data.itemsize)
                self.started = True
                self.pending = None
                return self.sink(block, size)
            self.quiet = 0
            if energy >= _FRAME * 0.02 ** 2:
                self.voiced += _FRAME
        return self.position <= _LIMIT


def speak(engine, text, voice, locale, cancel, sink, *, protect=True):
    if not protect or not eligible(text, locale):
        return engine.speak(text, voice, locale, cancel, sink)
    start = _Start(sink)
    try:
        engine.speak(_PREFIXES[language(locale)] + text, voice, locale, cancel, start)
    except NativeError:
        if start.started:
            raise
    # Po pierwszym przekazanym bloku lub przerwaniu nie wolno powtórzyć wypowiedzi.
    if not start.started and not cancel.is_set():
        engine.speak(text, voice, locale, cancel, sink)
