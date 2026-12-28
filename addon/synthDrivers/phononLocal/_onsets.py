# SPDX-License-Identifier: GPL-2.0-or-later
"""Opcjonalny kontekst akustyczny przed polskim zdaniem."""
from array import array
import ctypes
import re

from ._runtime import MAX_INPUT, SAMPLE_RATE, NativeError


_PREFIX = "Uwaga. "
_MS = SAMPLE_RATE // 1000
_FRAME = 5 * _MS
_MARGIN = 120 * _MS
_LIMIT = 1350 * _MS
_QUIET_ENERGY = _FRAME * 0.0025 ** 2  # RMS około -52 dBFS


def eligible(text):
    # Nie opóźniaj literowania, liczb, krótkich etykiet ani fragmentów poleceń.
    return (20 <= len(text) <= MAX_INPUT - len(_PREFIX)
            and text.rstrip().endswith((".", "!", "?"))
            and len(re.findall(r"[^\W\d_]+", text)) >= 3)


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


def speak(engine, text, voice, locale, cancel, sink):
    start = _Start(sink)
    try:
        engine.speak(_PREFIX + text, voice, locale, cancel, start)
    except NativeError:
        if start.started:
            raise
    # Po pierwszym przekazanym bloku lub przerwaniu nie wolno powtórzyć wypowiedzi.
    if not start.started and not cancel.is_set():
        engine.speak(text, voice, locale, cancel, sink)
