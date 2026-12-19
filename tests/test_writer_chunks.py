# SPDX-License-Identifier: GPL-2.0-or-later
import importlib.util
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import test_driver as fixture
import test_reading_chunks as reading_fixture


class StockInfo:
    unit_readingChunk = "sentence"
    NVDAObjectAtStart = NS(states=())

    def __init__(self, start=0, end=0):
        self.start, self.end = start, end

    def move(self, unit, direction, endPoint=None):
        if unit == "sentence" and self.end == 15:
            self.end = 99
            raise NotImplementedError
        self.end += 12 if unit == "sentence" else 20 if unit == "paragraph" else 5
        return 1

    def copy(self):
        return StockInfo(self.start, self.end)

    def compareEndPoints(self, other, which):
        return self.end - other.end

    def setEndPoint(self, other, which):
        self.end = other.end


class StockWriter:
    TextInfo = StockInfo

    def makeTextInfo(self, position):
        return position.copy() if isinstance(position, StockInfo) else self.TextInfo()


class OtherWriter(StockWriter):
    pass


class ChromeInfo(StockInfo):
    def move(self, unit, direction, endPoint=None):
        if unit == "sentence" and not hasattr(self, "unit_readingChunk"):
            raise NotImplementedError
        return super().move(unit, direction, endPoint)

    def copy(self):
        return type(self)(self.start, self.end)


class ChromeDocument(StockWriter):
    TextInfo = ChromeInfo


class WebViewInfo(reading_fixture.NativeUIA):
    NVDAObjectAtStart = NS(states=())


class WebViewDocument:
    TextInfo = WebViewInfo

    def makeTextInfo(self, position):
        if isinstance(position, self.TextInfo):
            return position.copy()
        return self.TextInfo("Try Now Playing. Second sentence.\nNext paragraph.", 4, 4)


class WriterTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("globalPlugins.phononLocalSettings._writer_test",
            fixture.ADDON / "globalPlugins/phononLocalSettings/_writer.py")
        self.module = importlib.util.module_from_spec(spec)
        self.synth = NS(name="phononLocal", experimentalSayAll=True)
        modules = {
            "appModules.soffice": NS(SymphonyDocument=StockWriter, SymphonyDocumentTextInfo=StockInfo),
            "comtypes": NS(COMError=type("COMError", (Exception,), {})),
            "controlTypes": NS(State=NS(PROTECTED="protected")),
            "textInfos": NS(UNIT_READINGCHUNK="chunk", UNIT_SENTENCE="sentence",
                            UNIT_PARAGRAPH="paragraph", POSITION_CARET="caret"),
        }
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(self.module)
        self.module.synthDriverHandler = NS(getSynth=lambda: self.synth)
        self.chunks = self.module.WriterChunks()
        self.doc = StockWriter()
        self.focus = NS(appModule=NS(appName="soffice"), treeInterceptor=self.doc)
        self.addCleanup(self.chunks.close)

    def test_uses_native_sentence_and_paragraph_with_original_bookmarks(self):
        old_bookmark = self.doc.makeTextInfo("caret").copy()
        self.chunks.attach(self.focus)
        self.assertEqual(self.doc.makeTextInfo(old_bookmark).end, 0)
        reader = self.doc.makeTextInfo("caret")
        reader.start = reader.end = 2
        self.assertEqual(reader.move("chunk", 1, "end"), 1)
        self.assertEqual((reader.start, reader.end), (2, 14))
        bookmark = reader.copy()
        reader.unit_readingChunk = "paragraph"
        self.assertEqual(reader.move("chunk", 1, "end"), 1)
        self.assertEqual(self.doc.makeTextInfo(bookmark).end, 14)
        self.assertEqual(reader.end, 34)

    def test_provider_failure_falls_back_without_reusing_trial_range(self):
        self.chunks.attach(self.focus)
        reader = self.doc.makeTextInfo("caret")
        reader.start = reader.end = 15
        self.assertEqual(reader.move("chunk", 1, "end"), 1)
        self.assertEqual((reader.start, reader.end), (15, 20))

    def test_opt_out_other_synth_changes_to_line_and_reload_are_live(self):
        self.synth.experimentalSayAll = False
        self.chunks.attach(self.focus)
        off = self.doc.makeTextInfo("caret")
        off.move("chunk", 1, "end")
        self.assertEqual(off.end, 5)
        # Ring toggles do not generate a focus event when Writer stays focused.
        self.synth.experimentalSayAll = True
        on = self.doc.makeTextInfo("caret")
        on.move("chunk", 1, "end")
        self.assertEqual(on.end, 12)
        reader = self.doc.makeTextInfo("caret")
        reader.unit_readingChunk = "line"
        reader.move("chunk", 1, "end")
        reader.unit_readingChunk = "sentence"
        self.synth.name = "espeak"
        reader.move("chunk", 1, "end")
        self.synth.name = "phononLocal"
        self.synth.experimentalSayAll = False
        reader.move("chunk", 1, "end")
        self.synth.experimentalSayAll = True
        self.chunks.close()
        self.assertNotIn("makeTextInfo", vars(self.doc))
        reader.move("chunk", 1, "end")
        self.assertEqual(reader.end, 20)
        self.assertEqual(self.doc.makeTextInfo(reader.copy()).end, 20)

    def test_other_apps_and_replacement_providers_are_not_modified(self):
        self.focus.appModule.appName = "other"
        self.chunks.attach(self.focus)
        self.assertNotIn("makeTextInfo", vars(self.doc))
        self.focus.appModule.appName = "soffice"
        replacement = OtherWriter()
        self.focus.treeInterceptor = replacement
        self.chunks.attach(self.focus)
        self.assertNotIn("makeTextInfo", vars(replacement))
        self.focus.treeInterceptor = self.doc
        self.doc.makeTextInfo = lambda position: None
        self.chunks.attach(self.focus)
        self.assertIsNone(self.doc.makeTextInfo("caret"))

    def test_does_not_change_other_movements_or_protected_text(self):
        self.chunks.attach(self.focus)
        reader = self.doc.makeTextInfo("caret")
        reader.move("chunk", 1, "start")
        reader.move("line", 1, "end")
        reader.NVDAObjectAtStart = NS(states=("protected",))
        reader.move("chunk", 1, "end")
        self.assertEqual(reader.end, 15)

    def test_fedra_chromium_keeps_wraps_together_without_affecting_other_apps(self):
        modules = {"NVDAObjects.IAccessible.chromium": NS(ChromeVBuf=ChromeDocument, ChromeVBufTextInfo=ChromeInfo)}
        doc = ChromeDocument()
        self.focus.treeInterceptor = doc
        with patch.dict(sys.modules, modules):
            self.chunks.attach(self.focus)
            self.assertNotIn("makeTextInfo", vars(doc))
            self.focus.appModule.appName = "fedra"
            self.chunks.attach(self.focus)
        reader = doc.makeTextInfo("caret")
        reader.start = reader.end = 2
        self.assertEqual(reader.move("chunk", 1, "end"), 1)
        bookmark = reader.copy()
        self.assertEqual((bookmark.start, bookmark.end), (2, 14))
        self.assertEqual(doc.makeTextInfo(bookmark).start, 2)
        reader.unit_readingChunk = "line"
        reader.move("chunk", 1, "end")
        self.assertEqual(reader.end, 19)

    def test_fedra_uia_wraps_real_paragraphs_and_preserves_bookmarks(self):
        reading_fixture.ChunkTests.setUpClass()
        modules = {
            "NVDAObjects.UIA.chromium": NS(ChromiumUIATreeInterceptor=WebViewDocument),
            "globalPlugins.phononReadingChunks": reading_fixture.ChunkTests.mod,
        }
        doc = WebViewDocument()
        self.focus.treeInterceptor = doc
        self.focus.appModule.appName = "fedra"
        with patch.dict(sys.modules, modules):
            self.chunks.attach(self.focus)
            reader = doc.makeTextInfo("caret")
            self.assertEqual(reader.move("chunk", 1, "end"), 1)
            bookmark = reader.copy()
            self.assertEqual((bookmark.start, bookmark.end), (4, 17))
            reader.collapse(end=True)
            self.assertEqual(reader.move("chunk", 1, "end"), 1)
            self.assertEqual(reader.GetText(50), "Second sentence.\n")
            self.assertEqual(doc.makeTextInfo(bookmark).start, 4)
            self.synth.experimentalSayAll = False
            normal = doc.makeTextInfo("caret")
            self.assertEqual(normal.move("chunk", 1, "end"), 1)
            self.assertEqual(normal.end, 15)
