# SPDX-License-Identifier: GPL-2.0-or-later
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import importlib.util
spec = importlib.util.spec_from_file_location("_status_numbers",
    Path(__file__).resolve().parents[1] / "addon/synthDrivers/phononLocal/_status_numbers.py")
status = importlib.util.module_from_spec(spec)
spec.loader.exec_module(status)


class FrenchLists(unittest.TestCase):
    def test_portable(self):
        with patch.object(status.sys, "platform", "linux"):
            self.test_positions()

    def test_positions(self):
        for original, expected in [
            ("11 sur 33", "onze sur trente-trois"),
            ("33 sur 33", "trente-trois sur trente-trois"),
            ("101 sur 111", "cent un, sur cent onze"),
            ("999 sur 1000", "neuf cent quatre-vingt-dix-neuf, sur mille"),
            ("21\u00a0sur\u202f21.", "vingt et un sur vingt et un."),
            ("71 SUR 77", "soixante et onze sur soixante-dix-sept"),
            ("0 sur 10", "zéro sur dix"),
            ("１１ sur ３３", "onze sur trente-trois"),
        ]:
            with self.subTest(original=original):
                self.assertEqual(status.prompt(original, "fr"), expected)

    def test_preserve_other_input(self):
        for original in ("01 sur 33", "11 sur 033", "11/33", "11 sur 33 sur 33",
                         "11 sur 33.txt", "chapitre 11 sur 33", "11 sur 33 éléments",
                         "11 sur 0", "34 sur 33", "3,5 sur 10", "11 sur\n33", "11 sur 1000000"):
            self.assertEqual(status.prompt(original, "fr"), original)
        for lang in (set(status._LANGUAGES) | {"en"}) - {"fr"}:
            self.assertEqual(status.prompt("11 sur 33", lang), "11 sur 33")
        if sys.platform != "win32":
            return
        self.assertEqual(status.prompt("33", "fr"), "trente-trois")
        self.assertEqual(status.prompt("11:33", "fr"), "onze trente-trois")
        self.assertEqual(status.prompt("11 %", "fr"), "onze pour cent")

    @unittest.skipUnless(sys.platform == "win32", "Windows ICU fallback")
    def test_missing_spellout(self):
        with patch.object(status, "_spell", side_effect=["onze", None]):
            self.assertEqual(status.prompt("11 sur 33", "fr"), "11 sur 33")


if __name__ == "__main__":
    unittest.main()
