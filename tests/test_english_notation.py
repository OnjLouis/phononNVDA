import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch


class CharacterMode:
    def __init__(self, state):
        self.state = state


class Language:
    def __init__(self, lang):
        self.lang = lang


class Plugin:
    def terminate(self):
        pass


class Filter:
    def __init__(self):
        self.handlers = []

    def register(self, callback):
        self.handlers.append(callback)

    def unregister(self, callback):
        self.handlers.remove(callback)


class EnglishNotationTests(unittest.TestCase):
    def setUp(self):
        self.active = SimpleNamespace(name="phononLocal", language="en_GB")
        self.filter = Filter()
        self.forms = {
            "14/03/2026": "the 14th of March 2026",
            "< 100": "less than 100",
            "1\u00bd": "1 and a half",
            "120 m\u00b2": "120 square meters",
        }
        self.calls = []

        def mock_module(name, **members):
            module = ModuleType(name)
            module.__dict__.update(members)
            return module

        def format_form(text, british):
            self.calls.append((text, british))
            return self.forms.get(text, text)

        dependencies = {
            "globalPluginHandler": mock_module("globalPluginHandler", GlobalPlugin=Plugin),
            "synthDriverHandler": mock_module("synthDriverHandler", getSynth=lambda: self.active),
            "speech.commands": mock_module("speech.commands", CharacterModeCommand=CharacterMode, LangChangeCommand=Language),
            "speech.extensions": mock_module("speech.extensions", filter_speechSequence=self.filter),
            "synthDrivers.phononLocal._runtime": mock_module("synthDrivers.phononLocal._runtime", format_english_notation=format_form),
        }
        mocked = patch.dict(sys.modules, dependencies)
        mocked.start()
        self.addCleanup(mocked.stop)
        path = Path(__file__).parents[1] / "addon/globalPlugins/phononEnglishNotation.py"
        spec = importlib.util.spec_from_file_location("test_phonon_notation_filter", path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_preserves_structured_english_before_nvda_expands_symbols(self):
        marker = object()
        original = ["The date is 14/03/2026.", "The limit is < 100.", marker, "Add 1\u00bd cups.", "120 m\u00b2 and 180 hp."]
        filtered = self.module.filter_notation(original)
        self.assertEqual(filtered, ["The date is the 14th of March 2026.", "The limit is less than 100.", marker,
                                    "Add 1 and a half cups.", "120 square meters and 180 hp."])
        self.assertEqual(original[0], "The date is 14/03/2026.")
        self.assertTrue(all(british for _, british in self.calls))

    def test_other_synths_and_non_english_voices_pass_through(self):
        sequence = ["14/03/2026"]
        self.active.name = "otherSynth"
        self.assertIs(self.module.filter_notation(sequence), sequence)
        self.active.name = "phononLocal"
        self.active.language = "pt_BR"
        self.assertIs(self.module.filter_notation(sequence), sequence)
        self.assertFalse(self.calls)

    def test_respects_language_commands_and_character_navigation(self):
        self.active.language = "en_US"
        spell_on, spell_off, french, reset = CharacterMode(True), CharacterMode(False), Language("fr_FR"), Language(None)
        original = [spell_on, "1\u00bd", spell_off, "\u00bd", french, "14/03/2026", reset, "14/03/2026"]
        expected = original[:-1] + ["the 14th of March 2026"]
        self.assertEqual(self.module.filter_notation(original), expected)
        self.assertEqual(self.calls, [("14/03/2026", False)])

    def test_leaves_unhandled_values_and_embedded_syntax_to_nvda(self):
        original = ["Open /14/03/2026/ in https://example.com/14/03/2026.",
                    "04/05/2026 remains ambiguous", "Do not touch code 1<=100 or x120 m\u00b2."]
        self.assertIs(self.module.filter_notation(original), original)
        self.assertEqual(self.calls, [("04/05/2026", True)])

    def test_registration_is_removable(self):
        plugin = self.module.GlobalPlugin()
        try:
            self.assertEqual(len(self.filter.handlers), 1)
        finally:
            plugin.terminate()
        self.assertFalse(self.filter.handlers)
