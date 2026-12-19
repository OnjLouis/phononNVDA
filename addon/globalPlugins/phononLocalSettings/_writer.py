# SPDX-License-Identifier: GPL-2.0-or-later
"""Use logical Say All chunks in Writer and embedded post readers."""
from weakref import WeakKeyDictionary, ref

from comtypes import COMError
import controlTypes
import synthDriverHandler
import textInfos

try:
    from appModules.soffice import SymphonyDocument, SymphonyDocumentTextInfo
except ImportError:
    SymphonyDocument = SymphonyDocumentTextInfo = None


_PROVIDER_ERRORS = (AttributeError, COMError, LookupError, NotImplementedError, OSError, RuntimeError, ValueError)


class WriterChunks:
    def __init__(self):
        self._factories = WeakKeyDictionary()
        self._closed = False

    def _enabled(self):
        synth = synthDriverHandler.getSynth()
        return (not self._closed and getattr(synth, "name", None) == "phononLocal"
                and getattr(synth, "experimentalSayAll", False))

    def attach(self, obj):
        if self._closed:
            return
        try:
            doc = obj.treeInterceptor
            if doc is None or "makeTextInfo" in vars(doc):
                return
            mode = _provider(obj.appModule.appName, doc)
            if mode is None:
                return
        except _PROVIDER_ERRORS:
            return

        document = ref(doc)
        make_native = type(doc).makeTextInfo
        info_type = doc.TextInfo

        def make_text_info(position):
            info = make_native(document(), position)
            if position == textInfos.POSITION_CARET and type(info) is info_type and self._enabled():
                self._use_logical_chunks(info, mode)
            return info

        # Keep the stock TextInfo type so existing and queued bookmarks still work.
        self._factories[doc] = doc.makeTextInfo = make_text_info

    def _use_logical_chunks(self, info, mode):
        reader_ref = ref(info)
        move_native = type(info).move

        def move(unit, direction, endPoint=None):
            reader = reader_ref()
            if unit == textInfos.UNIT_READINGCHUNK and direction == 1 and endPoint == "end" and self._enabled():
                try:
                    reading = getattr(reader, "unit_readingChunk", textInfos.UNIT_SENTENCE)
                    if (reading in (textInfos.UNIT_SENTENCE, textInfos.UNIT_PARAGRAPH)
                            and controlTypes.State.PROTECTED not in reader.NVDAObjectAtStart.states):
                        candidate = _next_end(reader, mode, reading, move_native)
                        if candidate is not None and candidate.compareEndPoints(reader, "endToEnd") > 0:
                            reader.setEndPoint(candidate, "endToEnd")
                            return 1
                except _PROVIDER_ERRORS:
                    pass
            return move_native(reader, unit, direction, endPoint)

        info.move = move

    def close(self):
        self._closed = True
        for doc, factory in list(self._factories.items()):
            if vars(doc).get("makeTextInfo") is factory:
                del doc.makeTextInfo
        self._factories.clear()


def _provider(app_name, doc):
    if app_name == "soffice" and type(doc) is SymphonyDocument and doc.TextInfo is SymphonyDocumentTextInfo:
        return "writer"
    if app_name != "fedra":
        return None
    # WebView2 can use either Chromium accessibility provider depending on NVDA settings.
    try:
        from NVDAObjects.IAccessible.chromium import ChromeVBuf, ChromeVBufTextInfo
        if type(doc) is ChromeVBuf and doc.TextInfo is ChromeVBufTextInfo:
            return "virtualBuffer"
    except ImportError:
        pass
    try:
        from NVDAObjects.UIA.chromium import ChromiumUIATreeInterceptor
        if type(doc) is ChromiumUIATreeInterceptor and doc.TextInfo is ChromiumUIATreeInterceptor.TextInfo:
            return "uia"
    except ImportError:
        pass
    return None


def _next_end(reader, mode, reading, move_native):
    if mode == "uia":
        from ..phononReadingChunks import _UIAChunkInfo
        return _UIAChunkInfo._next_chunk_end(reader, reading)
    candidate = reader.copy()
    try:
        return candidate if move_native(candidate, reading, 1, endPoint="end") == 1 else None
    except NotImplementedError:
        if mode != "virtualBuffer" or reading != textInfos.UNIT_SENTENCE:
            raise
    # Older NVDA exposes the logical Chromium block but not sentence offsets.
    candidate = reader.copy()
    return candidate if move_native(candidate, textInfos.UNIT_PARAGRAPH, 1, endPoint="end") == 1 else None
