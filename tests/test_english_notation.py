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

        def format_french(text):
            return getattr(self, "french_forms", {}).get(text, text)

        dependencies = {
            "globalPluginHandler": mock_module("globalPluginHandler", GlobalPlugin=Plugin),
            "synthDriverHandler": mock_module("synthDriverHandler", getSynth=lambda: self.active),
            "speech.commands": mock_module("speech.commands", CharacterModeCommand=CharacterMode, LangChangeCommand=Language),
            "speech.extensions": mock_module("speech.extensions", filter_speechSequence=self.filter),
            "synthDrivers.phononLocal._runtime": mock_module(
                "synthDrivers.phononLocal._runtime", format_english_notation=format_form,
                format_french_notation=format_french),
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

    def test_french_context_and_spelling(self):
        self.active.language = "fr_FR"
        examples = {
            "Le 03/02/2026.": "Le 3 février 2026.",
            "3,5 M€.": "3 virgule 5 millions d'euros.",
            "Ajoutez 1 ½ tasse.": "Ajoutez 1 et demi tasse.",
            "La version 10.0.19045": "La version 10 point 0 point 19045",
            "Les années 60": "Les années soixante",
            "11 h 05": "11 h 5",
            "INV-2026-144": "I N V, 2 0 2 6, 1 4 4",
            "Le jardin fait 120 m².": "Le jardin fait 120 mètres carrés.",
            "Paris vs. Lyon": "Paris contre Lyon",
            "Prenez 1-2 comprimés": "Prenez 1 à 2 comprimés",
        }
        self.french_forms = examples
        original = list(examples)
        self.assertEqual(self.module.filter_notation(original), list(examples.values()))
        for sequence in ([CharacterMode(True), "03/02/2026"], [Language("ar"), "INV-2026-144"],
                         ["https://example.org/03/02/2026", "3/4", "nom@example.org", "1m 39s"]):
            self.assertIs(self.module.filter_notation(sequence), sequence)
        self.assertFalse(self.calls)
        self.active.language = "en_GB"
        switched = [Language("fr-FR"), "Paris vs. Lyon", Language(None), "14/03/2026"]
        self.assertEqual(self.module.filter_notation(switched),
                         [switched[0], "Paris contre Lyon", switched[2], "the 14th of March 2026"])

    def test_scores_fractions_units_and_durations_before_symbol_processing(self):
        self.forms.update({
            "5,000 mAh": "5 thousand milliamp hours",
            "9.5 kWh": "9 point 5 kilowatt hours",
            "1 mAh": "1 milliamp hours",
            "01/07 to 30/09": "the 1st of July to the 30th of September",
        })
        cases = [
            ("The score was 13:00. The fraction is 3/4.",
             "The score was 13 to zero. The fraction is 3 quarters."),
            ("The battery holds 5,000 mAh. The meter shows 9.5 kWh.",
             "The battery holds 5 thousand milliamp hours. The meter shows 9 point 5 kilowatt hours."),
            ("Worked for 1m 39s", "Worked for 1 minute 39 seconds"),
            ("1h 5m 20s", "1 hour 5 minutes 20 seconds"),
            ("2m07s", "2 minutes 7 seconds"),
            ("1m 1s", "1 minute 1 second"),
            ("The score is 2:1.", "The score is 2 to 1."),
            ("The fraction is 2/3.", "The fraction is 2 thirds."),
            ("Add 3/4 cup of milk.", "Add 3 quarters cup of milk."),
            ("5,000mAh and 5,000 m Ah", "5 thousand milliamp hours and 5 thousand milliamp hours"),
            ("1 mAh", "1 milliamp hour"),
            ("From 01/07 to 30/09.", "From the 1st of July to the 30th of September."),
        ]
        for lang in ("en_GB", "en_US"):
            self.active.language = lang
            self.calls.clear()
            for text, expected in cases:
                with self.subTest(language=lang, text=text):
                    self.assertEqual(self.module.filter_notation([text]), [expected])
            self.assertTrue(all(british == (lang == "en_GB") for _, british in self.calls))

    def test_ambiguous_notation_and_non_english_pass_through(self):
        original = [
            "The time is 13:00.", "13:25", "13:00 UTC", "1m of cable", "3/4",
            "The ratio is 3/4.", "1m 99s", "a1m 39s", "12m 30sec", "https://example.org/3/4",
            "2026/3/4", "A5000mAh", "5,000 mAhX", "10 m", "The score is 13:00:05.", "1m 39s.md",
        ]
        self.assertIs(self.module.filter_notation(original), original)
        examples = ["The score was 13:00. The fraction is 3/4.", "5,000 mAh", "1m 39s"]
        for lang in ("ar", "fr", "pl", "hi", "de", "pt", "it", "es", "ja", "ko", "fi", "sv", "no", "nl"):
            sequence = [Language(lang), *examples]
            self.assertIs(self.module.filter_notation(sequence), sequence)
        spelling = [CharacterMode(True), *examples, CharacterMode(False)]
        self.assertIs(self.module.filter_notation(spelling), spelling)
