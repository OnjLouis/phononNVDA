# SPDX-License-Identifier: GPL-2.0-or-later
"""Preserve complete Say All sentences in the FastSMRW Post dialog."""
import re

import globalPluginHandler
import textInfos
from NVDAObjects.window.edit import Edit, EditTextInfo
from textUtils import WCHAR_ENCODING

try:
    from textUtils import icu
except ImportError:
    icu = None


POST_TEXT_CONTROL_ID = 361
ES_MULTILINE = 0x0004
ES_READONLY = 0x0800
MAX_POST_UNITS = 32768
_HARD_BREAK = re.compile(r"\r\n|[\r\n]")


def _paragraph(text, encoded, offset):
    position = len(encoded[:offset * 2].decode(WCHAR_ENCODING, errors="surrogatepass"))
    start, end = 0, len(text)
    for separator in _HARD_BREAK.finditer(text):
        if position < separator.end():
            end = separator.end()
            break
        start = separator.end()
    units_before = len(text[:start].encode(WCHAR_ENCODING, errors="surrogatepass")) // 2
    return units_before, text[start:end]


class _PostTextInfo(EditTextInfo):
    def _getReadingChunkOffsets(self, offset):
        unit = self.unit_readingChunk
        base = super()._getReadingChunkOffsets
        if unit not in (textInfos.UNIT_SENTENCE, textInfos.UNIT_PARAGRAPH) or self.encoding != WCHAR_ENCODING:
            return base(offset)
        length = self._getStoryLength()
        if not 0 <= offset < length <= MAX_POST_UNITS:
            return base(offset)
        text = self._getStoryText()
        encoded = text.encode(WCHAR_ENCODING, errors="surrogatepass")
        if len(encoded) != length * 2:
            return base(offset)
        paragraphStart, paragraph = _paragraph(text, encoded, offset)
        if unit == textInfos.UNIT_PARAGRAPH:
            return paragraphStart, paragraphStart + len(paragraph.encode(WCHAR_ENCODING, errors="surrogatepass")) // 2
        # Native Edit reports visual lines as paragraphs. Give ICU the logical
        # paragraph for Say All only, leaving ordinary navigation unchanged.
        if (span := icu.calculateSentenceOffsets(paragraph, offset - paragraphStart)) is not None:
            start, end = (paragraphStart + value for value in span)
            if 0 <= start <= offset < end <= length:
                return start, end
        return base(offset)


class _PostEdit(Edit):
    def _get_TextInfo(self):
        return _PostTextInfo


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    def chooseNVDAObjectOverlayClasses(self, obj, clsList):
        if (
            icu is not None
            and hasattr(icu, "calculateSentenceOffsets")
            and hasattr(EditTextInfo, "_getReadingChunkOffsets")
            and Edit in clsList
            and getattr(obj.appModule, "appName", "").casefold() == "fastsmrw"
            and obj.windowClassName.casefold() == "edit"
            and obj.windowControlID == POST_TEXT_CONTROL_ID
            and obj.windowStyle & (ES_MULTILINE | ES_READONLY) == (ES_MULTILINE | ES_READONLY)
        ):
            clsList.insert(0, _PostEdit)
