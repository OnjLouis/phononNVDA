"""Say All tests for opt-in app-independent reading chunks."""
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch


def offsets(text, offset):
    # Windows ICU is exercised separately against the native Edit provider.
    start = 0
    for end in [i + 2 for i, c in enumerate(text[:-1]) if c == "." and text[i + 1] == " "] + [len(text)]:
        if start <= offset < end:
            return start, end
        start = end


class NativeEdit:
    encoding = "utf-16-le"
    unit_readingChunk = "sentence"

    def __init__(self, text):
        self.story = text
        self.obj = NS(states=set())

    def _getStoryLength(self):
        return len(self.story.encode(self.encoding)) // 2

    def _getStoryText(self):
        return self.story

    def _getReadingChunkOffsets(self, _):
        return 0, 11


class NativeUIA:
    unit_readingChunk = "sentence"

    def __init__(self, text, start=0, end=0):
        self.story, self.start, self.end = text, start, end
        self._rangeObj = self
        self.obj = NS(states=set())

    def copy(self):
        result = type(self)(self.story, self.start, self.end)
        result.unit_readingChunk = self.unit_readingChunk
        return result

    def collapse(self, end=False):
        self.start = self.end = self.end if end else self.start

    def expand(self, unit):
        assert unit == "paragraph"
        self.start = self.story.rfind("\n", 0, self.end) + 1
        stop = self.story.find("\n", self.end)
        self.end = stop + 1 if stop != -1 else len(self.story)

    def compareEndPoints(self, other, which):
        own, theirs = which.lower().split("to")
        return getattr(self, own) - getattr(other, theirs)

    def setEndPoint(self, other, which):
        own, theirs = which.lower().split("to")
        setattr(self, own, getattr(other, theirs))

    def GetText(self, length):
        return self.story[self.start:self.end][:length]

    def move(self, unit, count, endPoint=None):
        if unit == "character":
            self.end = min(self.end + count, len(self.story))
        else:
            self.end += 11 * count
        return count


class ChunkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.synth = NS(name="phononLocal", smoothSayAll=True)
        class Edit:
            def _get_TextInfo(self):
                return NativeEdit

            TextInfo = property(_get_TextInfo)

        class UIA:
            def _get_TextInfo(self):
                return NativeUIA

            TextInfo = property(_get_TextInfo)

        units = NS(UNIT_LINE="line", UNIT_SENTENCE="sentence", UNIT_PARAGRAPH="paragraph",
                   UNIT_CHARACTER="character", UNIT_READINGCHUNK="readingChunk")
        roles = NS(EDITABLETEXT="edit", DOCUMENT="document")
        cls.modules = {
            "textInfos": units, "globalPluginHandler": NS(GlobalPlugin=object),
            "synthDriverHandler": NS(getSynth=lambda: cls.synth),
            "controlTypes": NS(State=NS(PROTECTED="protected"), Role=roles),
            "textUtils": NS(WCHAR_ENCODING="utf-16-le", icu=NS(calculateSentenceOffsets=offsets)),
            "comtypes": NS(COMError=type("COMError", (Exception,), {})),
            "NVDAObjects.window.edit": NS(Edit=Edit, EditTextInfo=NativeEdit),
            "NVDAObjects.UIA": NS(UIA=UIA, UIATextInfo=NativeUIA),
        }
        addon = Path(os.environ.get("PHONON_LOCAL_ADDON_ROOT", Path(__file__).resolve().parents[1] / "addon"))
        spec = importlib.util.spec_from_file_location("phononReadingChunks", addon / "globalPlugins" / "phononReadingChunks.py")
        cls.mod = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, cls.modules):
            spec.loader.exec_module(cls.mod)

    def setUp(self):
        self.synth.name = "phononLocal"
        self.synth.smoothSayAll = True

    def test_edit_soft_wrap_and_real_breaks(self):
        story = "Try Now Playing. A second sentence.\r\n\r\nNext paragraph."
        info = self.mod._EditChunkInfo(story)
        self.assertEqual(info._getReadingChunkOffsets(0), (0, 17))
        self.assertEqual(info._getReadingChunkOffsets(11), (0, 17))
        self.assertEqual(info._getReadingChunkOffsets(37), (37, 39))
        info.unit_readingChunk = "paragraph"
        self.assertEqual(info._getReadingChunkOffsets(17), (0, 37))

    def test_disabled_other_synth_and_line_override(self):
        info = self.mod._EditChunkInfo("Try Now Playing. A second sentence.")
        self.synth.smoothSayAll = False
        self.assertEqual(info._getReadingChunkOffsets(0), (0, 11))
        self.synth.smoothSayAll = True
        self.synth.name = "orpheusNative"
        self.assertEqual(info._getReadingChunkOffsets(0), (0, 11))
        self.synth.name = "phononLocal"
        info.unit_readingChunk = "line"
        self.assertEqual(info._getReadingChunkOffsets(0), (0, 11))

    def test_protected_controls_use_native_chunks(self):
        edit = self.mod._EditChunkInfo("Try Now Playing. A second sentence.")
        edit.obj.states = {"protected"}
        self.assertEqual(edit._getReadingChunkOffsets(0), (0, 11))
        uia = self.mod._UIAChunkInfo("Try Now Playing. A second sentence.")
        uia.obj.states = {"protected"}
        self.assertEqual(uia.move("readingChunk", 1, endPoint="end"), 1)
        self.assertEqual(uia.end, 11)

    def test_uia_moves_end_to_sentence_and_retains_start(self):
        text = "Try Now Playing. A second sentence.\nNext paragraph."
        info = self.mod._UIAChunkInfo(text, 4, 4)
        self.assertEqual(info.move("readingChunk", 1, endPoint="end"), 1)
        self.assertEqual((info.start, info.end), (4, 17))
        info.collapse(end=True)
        self.assertEqual(info.move("readingChunk", 1, endPoint="end"), 1)
        self.assertEqual(info.GetText(50), "A second sentence.\n")

    def test_uia_unverifiable_endpoint_falls_back(self):
        class Mismapped(self.mod._UIAChunkInfo):
            def GetText(self, length):
                value = super().GetText(length)
                return value if self.start != 0 or self.end > 20 else value[1:]
        info = Mismapped("Try Now Playing. A second sentence.")
        self.assertEqual(info.move("readingChunk", 1, endPoint="end"), 1)
        self.assertEqual((info.start, info.end), (0, 11))

    def test_uia_visual_line_and_large_paragraph_fall_back(self):
        info = self.mod._UIAChunkInfo("Text with a visual line that crosses a sentence.")
        self.assertEqual(info.move("line", 1, endPoint="end"), 1)
        self.assertEqual(info.end, 11)
        info = self.mod._UIAChunkInfo("a" * (self.mod.MAX_TEXT_UNITS + 10))
        self.assertEqual(info.move("readingChunk", 1, endPoint="end"), 1)
        self.assertEqual(info.end, 11)

    def test_overlay_preserves_specialized_text_info(self):
        self.synth.name = "espeak"
        for base, overlay, generic, chunk in (
            (self.mod.Edit, self.mod._EditOverlay, NativeEdit, self.mod._EditChunkInfo),
            (self.mod.UIA, self.mod._UIAOverlay, NativeUIA, self.mod._UIAChunkInfo),
        ):
            with self.subTest(provider=base.__name__):
                specialized = type("SpecializedTextInfo", (generic,), {})
                provider = type("SpecializedProvider", (base,), {"TextInfo": specialized})
                obj = type("Composite", (overlay, provider), {})()
                self.assertIs(obj._get_TextInfo(), specialized)
                self.assertIs(overlay()._get_TextInfo(), chunk)

    def test_overlay_scopes_by_provider_not_application(self):
        select = self.mod.GlobalPlugin().chooseNVDAObjectOverlayClasses
        for app in ("fastsmrw", "notepad", "anyEditor"):
            obj = NS(appModule=NS(appName=app), windowClassName="Edit", windowStyle=4,
                     states=set(), role="edit")
            classes = [self.mod.Edit]
            select(obj, classes)
            self.assertEqual(classes, [self.mod._EditOverlay, self.mod.Edit])
            classes = [self.mod.UIA]
            select(obj, classes)
            self.assertEqual(classes, [self.mod._UIAOverlay, self.mod.UIA])
            obj.windowStyle |= 0x20  # ES_PASSWORD
            classes = [self.mod.Edit]
            select(obj, classes)
            self.assertEqual(classes, [self.mod.Edit])

    def test_overlay_selection_does_not_read_states_before_nvda_sets_the_final_class(self):
        class UnfinishedObject:
            windowClassName = "Edit"
            windowStyle = 4
            role = "edit"

            @property
            def states(self):
                self.fail("Overlay selection must not read object states")

        select = self.mod.GlobalPlugin().chooseNVDAObjectOverlayClasses
        obj = UnfinishedObject()
        obj.fail = self.fail
        self.synth.name = "orpheusNative"
        self.synth.smoothSayAll = False
        for base, overlay in ((self.mod.Edit, self.mod._EditOverlay), (self.mod.UIA, self.mod._UIAOverlay)):
            with self.subTest(provider=base.__name__):
                classes = [base]
                select(obj, classes)
                self.assertEqual(classes, [overlay, base])
