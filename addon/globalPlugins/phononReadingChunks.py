# SPDX-License-Identifier: GPL-2.0-or-later
"""Use logical Say All chunks in standard Windows text providers."""
import re

from comtypes import COMError
import controlTypes
import globalPluginHandler
import synthDriverHandler
import textInfos
from NVDAObjects.UIA import UIA, UIATextInfo
from NVDAObjects.window.edit import Edit, EditTextInfo
from textUtils import WCHAR_ENCODING

try:
    from textUtils import icu
except ImportError:
    icu = None


ES_MULTILINE = 0x0004
ES_PASSWORD = 0x0020
MAX_TEXT_UNITS = 32768
_HARD_BREAK = re.compile(r"\r\n|[\r\n\u0085\u2028\u2029]")


def _reading_unit(info):
    synth = synthDriverHandler.getSynth()
    if getattr(synth, "name", None) == "phononLocal" and getattr(synth, "smoothSayAll", False):
        unit = getattr(info, "unit_readingChunk", None)
        if unit in (textInfos.UNIT_SENTENCE, textInfos.UNIT_PARAGRAPH):
            try:
                if controlTypes.State.PROTECTED not in info.obj.states:
                    return unit
            except (COMError, NotImplementedError, OSError, RuntimeError):
                pass
    return None


def _paragraph(text, encoded, offset):
    position = len(encoded[:offset * 2].decode(WCHAR_ENCODING, errors="surrogatepass"))
    start, end = 0, len(text)
    for separator in _HARD_BREAK.finditer(text):
        if position < separator.end():
            end = separator.end()
            break
        start = separator.end()
    return len(text[:start].encode(WCHAR_ENCODING, errors="surrogatepass")) // 2, text[start:end]


class _EditChunkInfo(EditTextInfo):
    def _getReadingChunkOffsets(self, offset):
        base = super()._getReadingChunkOffsets
        unit = _reading_unit(self)
        if unit not in (textInfos.UNIT_SENTENCE, textInfos.UNIT_PARAGRAPH) or self.encoding != WCHAR_ENCODING:
            return base(offset)
        length = self._getStoryLength()
        if not 0 <= offset < length <= MAX_TEXT_UNITS:
            return base(offset)
        text = self._getStoryText()
        encoded = text.encode(WCHAR_ENCODING, errors="surrogatepass")
        if len(encoded) != length * 2:
            return base(offset)
        start, paragraph = _paragraph(text, encoded, offset)
        if unit == textInfos.UNIT_PARAGRAPH:
            return start, start + len(paragraph.encode(WCHAR_ENCODING, errors="surrogatepass")) // 2
        span = icu.calculateSentenceOffsets(paragraph, offset - start)
        if span is not None:
            lo, hi = (start + value for value in span)
            if 0 <= lo <= offset < hi <= length:
                return lo, hi
        return base(offset)


class _UIAChunkInfo(UIATextInfo):
    def move(self, unit, direction, endPoint=None):
        # This is the forward-endpoint move used by NVDA's Say All reader.
        if unit == textInfos.UNIT_READINGCHUNK and direction == 1 and endPoint == "end":
            reading = _reading_unit(self)
            if reading in (textInfos.UNIT_SENTENCE, textInfos.UNIT_PARAGRAPH):
                try:
                    if (end := self._next_chunk_end(reading)) is not None:
                        self.setEndPoint(end, "endToEnd")
                        return 1
                except (COMError, NotImplementedError, OSError, RuntimeError, ValueError):
                    pass
        return super().move(unit, direction, endPoint=endPoint)

    def _next_chunk_end(self, reading):
        paragraph = self.copy()
        paragraph.collapse(end=True)
        paragraph.expand(textInfos.UNIT_PARAGRAPH)
        if self.compareEndPoints(paragraph, "endToStart") < 0 or self.compareEndPoints(paragraph, "endToEnd") >= 0:
            return None
        paragraph.setEndPoint(self, "startToEnd")
        text = paragraph._rangeObj.GetText(MAX_TEXT_UNITS + 1)
        if not text:
            return None
        encoded = text.encode(WCHAR_ENCODING)
        if len(encoded) > MAX_TEXT_UNITS * 2:
            return None
        hard_break = _HARD_BREAK.search(text)
        logical = text[:hard_break.end()] if hard_break else text
        if reading == textInfos.UNIT_SENTENCE:
            span = icu.calculateSentenceOffsets(logical, 0)
            if span is None or not 0 < span[1] * 2 <= len(encoded):
                return None
            logical = encoded[:span[1] * 2].decode(WCHAR_ENCODING)
        if logical == text:
            return paragraph
        # Providers count UIA characters differently. Accept the endpoint
        # only if reading the actual range returns exactly the intended text.
        for count in dict.fromkeys((len(logical), len(logical.encode(WCHAR_ENCODING)) // 2)):
            end = paragraph.copy()
            end.collapse()
            end.move(textInfos.UNIT_CHARACTER, count, endPoint="end")
            if end.compareEndPoints(self, "endToEnd") > 0 and end._rangeObj.GetText(MAX_TEXT_UNITS + 1) == logical:
                return end
        return None


class _EditOverlay(Edit):
    def _get_TextInfo(self):
        info = super().TextInfo
        return _EditChunkInfo if info is EditTextInfo else info


class _UIAOverlay(UIA):
    def _get_TextInfo(self):
        # Word and other providers can supply TextInfo directly, without a getter.
        info = super().TextInfo
        return _UIAChunkInfo if info is UIATextInfo else info


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    def chooseNVDAObjectOverlayClasses(self, obj, clsList):
        if icu is None or not hasattr(icu, "calculateSentenceOffsets") or not hasattr(EditTextInfo, "_getReadingChunkOffsets"):
            return
        # Reading states here can cache a Win32 edit's states before NVDA adds MULTILINE.
        if (Edit in clsList and obj.windowClassName.casefold() == "edit" and obj.windowStyle & ES_MULTILINE
                and not obj.windowStyle & ES_PASSWORD):
            clsList.insert(0, _EditOverlay)
        elif UIA in clsList and obj.role in (controlTypes.Role.EDITABLETEXT, controlTypes.Role.DOCUMENT):
            clsList.insert(0, _UIAOverlay)
