# SPDX-License-Identifier: GPL-2.0-or-later
"""Check Polish number expansion without loading NVDA or the speech engine."""
import importlib.util
import os
from pathlib import Path
import unittest


ADDON = Path(os.environ.get("PHONON_LOCAL_ADDON_ROOT", Path(__file__).resolve().parents[1] / "addon"))
spec = importlib.util.spec_from_file_location(
    "_polish_numbers", ADDON / "synthDrivers" / "phononLocal" / "_polish_numbers.py")
numbers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(numbers)


class PolishNumbersTests(unittest.TestCase):
    def check(self, cases):
        for text, expected in cases.items():
            with self.subTest(text=text):
                result = numbers.expand(text)
                self.assertEqual(result, expected)
                self.assertEqual(numbers.expand(result), result)

    def test_isolated_integers(self):
        self.check({
            "0": "zero", "1": "jeden", "9": "dziewięć", "11": "jedenaście",
            "19": "dziewiętnaście", "21": "dwadzieścia jeden", " 40 ": " czterdzieści ",
            "40,": "czterdzieści,", "40!": "czterdzieści!", "40?": "czterdzieści?",
            "-40": "minus czterdzieści", "−3": "minus trzy",
            "42": "czterdzieści dwa", "100": "sto", "105": "sto pięć", "125": "sto dwadzieścia pięć",
            "1000": "tysiąc", "2026": "dwa tysiące dwadzieścia sześć", "11000": "jedenaście tysięcy",
            "14000": "czternaście tysięcy", "21000": "dwadzieścia jeden tysięcy",
            "22000": "dwadzieścia dwa tysiące", "112001": "sto dwanaście tysięcy jeden",
            "999999": "dziewięćset dziewięćdziesiąt dziewięć tysięcy dziewięćset dziewięćdziesiąt dziewięć",
        })

    def test_cases_and_agreement(self):
        self.check({
            "Po 40 minutach.": "Po czterdziestu minutach.",
            "Do 5 osób.": "Do pięciu osób.",
            "W ciągu 5 minut.": "W ciągu pięciu minut.",
            "Po 1 minucie.": "Po jednej minucie.", "do 1 osoby": "do jednej osoby",
            "od 20 do 40 km/h": "od dwudziestu do czterdziestu kilometrów na godzinę",
            "do 0 °C": "do zera stopni Celsjusza", "do -1 °C": "do minus jednego stopnia Celsjusza",
            "Od 20 do 40 osób.": "Od dwudziestu do czterdziestu osób.",
            "dla 12 osób": "dla dwunastu osób", "po 21 dniach": "po dwudziestu jeden dniach",
            "po 22 minutach": "po dwudziestu dwóch minutach", "Na 2 piętrach.": "Na dwóch piętrach.",
            "Z 42 nagrań wybrali 7.": "Z czterdziestu dwóch nagrań wybrali siedem.",
            "Z 40 osobami.": "Z czterdziestoma osobami.", "z 2 osobami": "z dwiema osobami",
            "z 2 mikrofonami": "z dwoma mikrofonami", "z 3 biletami": "z trzema biletami",
            "z 24 pasażerami": "z dwudziestoma czterema pasażerami",
            "2 osoby": "dwie osoby", "22 godziny": "dwadzieścia dwie godziny",
            "Było ich 40.": "Było ich czterdzieści.", "Numer 40": "Numer czterdzieści",
            "DO  40\u00a0MINUT!": "DO  czterdziestu\u00a0MINUT!",
            "Do 40 km/h.": "Do czterdziestu kilometrów na godzinę.",
            "do -5 °C.": "do minus pięciu stopni Celsjusza.",
            "od −12 °C": "od minus dwunastu stopni Celsjusza",
        })

    def test_explicit_ordinals(self):
        self.check({
            "Zajęliśmy 1. miejsce.": "Zajęliśmy pierwsze miejsce.",
            "2. miejsce": "drugie miejsce", "3. miejsce": "trzecie miejsce",
            "23. próba": "dwudziesta trzecia próba", "42. edycja": "czterdziesta druga edycja",
            "40. urodziny": "czterdzieste urodziny", "40. zawodnik": "czterdziesty zawodnik",
        })

    def test_list_positions_and_counts(self):
        self.check({
            "1 z 1": "jeden z jeden",
            "2 z 5": "dwa z pięć",
            "2 z 6": "dwa z-sześć",
            "3 z 16": "trzy z-szesnaście",
            "31 z 53": "trzydzieści jeden z pięćdziesiąt trzy",
            "3 z 63": "trzy z-sześćdziesiąt trzy",
            "31 z 63": "trzydzieści jeden z-sześćdziesiąt trzy",
            "63 z 63": "sześćdziesiąt trzy z-sześćdziesiąt trzy",
            "1 z 100": "jeden z sto",
            "3 z 101": "trzy z sto jeden",
            "30 z 201": "trzydzieści z dwieście jeden",
            "2 z 121": "dwa z sto dwadzieścia jeden",
            "22 z 337": "dwadzieścia dwa z trzysta trzydzieści siedem",
            "Pulpit lista z 63 elementami": "Pulpit lista z sześćdziesięcioma trzema elementami",
            "63 elementy": "sześćdziesiąt trzy elementy",
            "Lista z 2 ikonami": "Lista z dwiema ikonami",
            "22 ikony": "dwadzieścia dwie ikony",
            "Lista z 1 elementem": "Lista z jednym elementem",
            "Pulpit z 1 ikoną": "Pulpit z jedną ikoną",
            "1 ikona": "jedna ikona", "1 element": "jeden element",
            "0 elementów": "zero elementów",
            "Wybrano 3 z 63.": "Wybrano trzy z sześćdziesięciu trzech.",
            "Zaznaczono 31 z 100": "Zaznaczono trzydzieści jeden ze stu",
            "Z 20 ikon wybrano 3.": "Z dwudziestu ikon wybrano trzy.",
        })

    def test_nvda_total_item_count(self):
        self.check({
            "z 63 elementami": "z sześćdziesięcioma trzema elementami",
            "Lista z 65 elementów": "Lista z sześćdziesięciu pięciu elementów",
            "z 62 elementami": "z sześćdziesięcioma dwoma elementami",
            "Pulpit lista z 64 elementami": "Pulpit lista z sześćdziesięcioma czterema elementami",
            "z 12 elementów": "z dwunastu elementów",
            "Lista z 0 elementów": "Lista z zerem elementów",
            "z 100 elementów": "ze stu elementów",
            "Z 101 elementów": "Ze stu jeden elementów",
            "Pulpit lista z 123 elementami": "Pulpit lista ze stu dwudziestoma trzema elementami",
            "103 elementy": "sto trzy elementy",
            "Widok elementów lista 112 elementów": "Widok elementów lista sto dwanaście elementów",
            "999 elementów": "dziewięćset dziewięćdziesiąt dziewięć elementów",
        })

    def test_position_must_be_a_complete_plausible_counter(self):
        examples = ("0 z 0", "7 z 6", "5 z 0", "raport 12 z 2026", "3 z 2026 roku", "01 z 63",
                    "1 z 063", "3 z 1,5", "1 z 23.04.2026", "3 z 63 MB", "0.3 z 6", "https://a/2 z 63",
                    "1 z 2 elementów", "12 345 elementów", "1 z 2 ikon")
        self.check({text: text for text in examples})

    def test_prose_ending_in_a_quantity_is_not_a_list_position(self):
        examples = ("Zosta\u0142y 2 z 3.", "Kupi\u0142em 2 z 6", "Widz\u0119 3 z 63!",
                    "Kosz  3\u00a0z  63.", "Folder 2 12 z 63", "Windows 11 skr\u00f3t 22 z 63",
                    "Program 2.0.13 skr\u00f3t 31 z 63", "Uruchom REAPER x64 31 z 63",
                    "C:\\Apps\\REAPER-x64.exe", "https://example.org/x64", "REAPER x64 7 z 6",
                    "4x64", "abc-x64", "x64.exe", "REAPER x64 3 z 2026 roku")
        self.check({text: text for text in examples})

    def test_application_caption_and_architecture_can_be_read_in_polish(self):
        self.check({
            "x64": "iks sześćdziesiąt cztery",
            "X86.": "iks osiemdziesiąt sześć.",
            "REAPER x64": "REAPER iks sześćdziesiąt cztery",
            "REAPER x64 31 z 63": "REAPER iks sześćdziesiąt cztery trzydzieści jeden z-sześćdziesiąt trzy",
            "EDITOR x86 2 z 3.": "EDITOR iks osiemdziesiąt sześć dwa z trzy.",
        })

    def test_reading_quantities_take_the_genitive(self):
        self.check({
            "Przeczytałem 2 z 3.": "Przeczytałem dwa z trzech.",
            "Przeczytałam 31 z 63": "Przeczytałam trzydzieści jeden z sześćdziesięciu trzech",
            "Przeczytano 4 z 100.": "Przeczytano cztery ze stu.",
            "2 z 3": "dwa z trzy",
        })

    def test_polish_scores_and_ratios_inflect_the_second_number(self):
        self.check({
            "wynik 3:2": "wynik trzy do dwóch",
            "Wynik: 3:2.": "Wynik: trzy do dwóch.",
            "Końcowy wynik 3 do 2!": "Końcowy wynik trzy do dwóch!",
            "proporcja 4:1": "proporcja cztery do jednego",
            "Stosunek 4:3, wynik 1:0.": "Stosunek cztery do trzech, wynik jeden do zera.",
            "WYNIK:\u00a0 0:0": "WYNIK:\u00a0 zero do zera",
            "Wynik 10:4?": "Wynik dziesięć do czterech?",
            "Wynik 101:9": "Wynik sto jeden do dziewięciu",
            "wynik 3 : 2": "wynik trzy do dwóch",
            "O 13:15 padł wynik 2:1.": "O 13:15 padł wynik dwa do jednego.",
        })

    def test_polish_scores_leave_ambiguous_numbers_alone(self):
        examples = (
            "3:2", "3 do 2", "Godzina 3:02", "Wynik 12:45", "Wynik 3:02", "Wynik 03:2",
            "Wynik 1:2:3", "proporcja 4:1,5", "stosunek 4:1.2", "wynik 3:2%", "wynik 3:2.txt",
            "wynik 3 do 2,5", "wynik 3 do 20", "wynik 1000:1", "wynik -3:2", "wynik\n3:2",
            "wynik 3\ndo 2", "wynik 3:2a", "mój-wynik 3:2", "https://example.org/wynik 3:2",
            "Wynik 3 z 63", "Wynik 1/2 litra", "Wynik 3:2/4", "Wynik 3:2-1",
        )
        self.check({text: text for text in examples})

    def test_dates_with_named_months(self):
        self.check({
            "W sobotę 21 marca 2026 roku na dworcu w Bytomiu zebrała się grupa miłośników radia.":
                "W sobotę dwudziestego pierwszego marca dwa tysiące dwudziestego szóstego roku "
                "na dworcu w Bytomiu zebrała się grupa miłośników radia.",
            "We wtorek, 2 lutego 2027 roku o 06:40.":
                "We wtorek, drugiego lutego dwa tysiące dwudziestego siódmego roku o 06:40.",
            "W środę 3 marca 2021 roku.": "W środę trzeciego marca dwa tysiące dwudziestego pierwszego roku.",
            "Dziś jest 21 marca 2026 roku.": "Dziś jest dwudziesty pierwszy marca dwa tysiące dwudziestego szóstego roku.",
            "Dnia 29 lutego 2000 roku.": "Dnia dwudziestego dziewiątego lutego dwutysięcznego roku.",
            "Od 01\u00a0maja 1992 roku do 23 maja 2003 roku.":
                "Od pierwszego\u00a0maja tysiąc dziewięćset dziewięćdziesiątego drugiego roku "
                "do dwudziestego trzeciego maja dwa tysiące trzeciego roku.",
            "W piątek 31 grudnia 1999 r.": "W piątek trzydziestego pierwszego grudnia "
                "tysiąc dziewięćset dziewięćdziesiątego dziewiątego roku.",
            "W sobotę 21 marca 2026 r. po 40 minutach.":
                "W sobotę dwudziestego pierwszego marca dwa tysiące dwudziestego szóstego roku po czterdziestu minutach.",
            "Wydano 1 maja 2025 roku.": "Wydano pierwszego maja dwa tysiące dwudziestego piątego roku.",
            "Opublikowano 3 marca 2021 r.": "Opublikowano trzeciego marca dwa tysiące dwudziestego pierwszego roku.",
        })

    def test_leave_incomplete_invalid_and_ambiguous_dates_alone(self):
        examples = (
            "w sobotę 21.03.2026", "w sobotę 2026-03-21", "w sobotę 21 marca", "w sobotę 21 marca 2026 zł",
            "w sobotę 31 kwietnia 2026 roku", "dnia 29 lutego 1900 roku", "dnia 29 lutego 2025 roku",
            "dnia 0 marca 2026 roku", "dnia 21 marca 2026 rokupodobnego", "w sobotę 21 marca\n2026 roku",
            "przed 21 marca 2026 roku", "21 marca 2026 roku", "ul. 3 Maja 2026", "ID-21 marca 2026 roku",
            "Wydano 31 kwietnia 2025 roku.", "Wydano 1 maja", "Wydano 1 maja 2025 zł",
        )
        self.check({text: text for text in examples})

    def test_leave_ambiguous_numbers_and_structured_data_alone(self):
        examples = (
            "", "bez liczb", "40.", "1.", "12:", "12. Dalej", "0012", "1234567", "40%", "40,5", "−3,5 °C",
            "12,50 zł", "2 zł", "4 500 zł", "13:15", "06:40", "21.12.2026.", "1 maja", "W 2026 roku.",
            "Ch-101", "wersja 2.0.13", "192.168.1.1", "https://example.org/2", "ab2@example.org",
            "kod 012345", "+48 123 456 789", "nr 12/40", "nr 12 345", "1 2 3", "Ctrl+2", "٤٠", "４０",
            "C:\\dane\\40", "2 bilety", "12 osób", "do 12 345 osób", "do 3,5 km", "od 2 do 5 zł",
            "Numer 40. edytuj", "40. Urodziny obchodzimy jutro.", "40 minut", "Mam 40 lat.",
        )
        self.check({text: text for text in examples})
