# SPDX-License-Identifier: GPL-2.0-or-later
"""Expand Polish integers and selected grammatical contexts before synthesis."""
import re
from datetime import date


_SMALL = (
    "zero jeden dwa trzy cztery pięć sześć siedem osiem dziewięć dziesięć jedenaście "
    "dwanaście trzynaście czternaście piętnaście szesnaście siedemnaście osiemnaście dziewiętnaście"
).split()
_TENS = ("", "", "dwadzieścia", "trzydzieści", "czterdzieści", "pięćdziesiąt",
         "sześćdziesiąt", "siedemdziesiąt", "osiemdziesiąt", "dziewięćdziesiąt")
_HUNDREDS = ("", "sto", "dwieście", "trzysta", "czterysta", "pięćset", "sześćset",
             "siedemset", "osiemset", "dziewięćset")
_OBLIQUE = (
    "zera jednego dwóch trzech czterech pięciu sześciu siedmiu ośmiu dziewięciu dziesięciu "
    "jedenastu dwunastu trzynastu czternastu piętnastu szesnastu siedemnastu osiemnastu dziewiętnastu"
).split()
_OBLIQUE_TENS = ("", "", "dwudziestu", "trzydziestu", "czterdziestu", "pięćdziesięciu",
                 "sześćdziesięciu", "siedemdziesięciu", "osiemdziesięciu", "dziewięćdziesięciu")
_ORDINAL = (
    "zerowy pierwszy drugi trzeci czwarty piąty szósty siódmy ósmy dziewiąty dziesiąty jedenasty "
    "dwunasty trzynasty czternasty piętnasty szesnasty siedemnasty osiemnasty dziewiętnasty"
).split()
_ORDINAL_TENS = ("", "", "dwudziesty", "trzydziesty", "czterdziesty", "pięćdziesiąty",
                 "sześćdziesiąty", "siedemdziesiąty", "osiemdziesiąty", "dziewięćdziesiąty")


def _under_hundred(n, small, tens):
    if n < 20:
        return [small[n]]
    return [tens[n // 10]] + ([small[n % 10]] if n % 10 else [])


def _cardinal(n):
    if n < 100:
        return " ".join(_under_hundred(n, _SMALL, _TENS))
    thousands, rest = divmod(n, 1000)
    words = []
    if thousands == 1:
        words.append("tysiąc")
    elif thousands:
        few = 2 <= thousands % 10 <= 4 and not 12 <= thousands % 100 <= 14
        words.extend((_cardinal(thousands), "tysiące" if few else "tysięcy"))
    if rest >= 100:
        words.append(_HUNDREDS[rest // 100])
    if rest % 100:
        words.append(_cardinal(rest % 100))
    return " ".join(words)


def _oblique(n, instrumental=False, feminine=False):
    # A final "jeden" stays uninflected in compound numbers.
    words = _under_hundred(n, _OBLIQUE, _OBLIQUE_TENS)
    if n > 20 and n % 10 == 1:
        words[-1] = "jeden"
    if instrumental:
        irregular = {"dwóch": "dwiema" if feminine else "dwoma", "trzech": "trzema",
                     "czterech": "czterema", "jeden": "jeden"}
        words = [irregular.get(w, w[:-1] + "oma") for w in words]
    return " ".join(words)


def _ordinal(n, ending):
    words = _under_hundred(n, _ORDINAL, _ORDINAL_TENS)
    if ending:
        words = [w[:-1] + ("i" if w == "trzeci" or (w == "drugi" and ending.startswith("e")) else "") + ending
                 for w in words]
    return " ".join(words)


_MONTHS = ("stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca",
           "lipca", "sierpnia", "września", "października", "listopada", "grudnia")
_DATE = re.compile(
    r"(?<![\w/-])(?P<context>we?[ \t\u00a0]+(?:poniedziałek|wtorek|środę|czwartek|piątek|sobotę|niedzielę),?"
    r"|od|do|dnia|(?P<today>dziś|dzisiaj)[ \t\u00a0]+jest)"
    r"(?P<before>[ \t\u00a0]+)(?P<day>[0-9]{1,2})"
    r"(?P<month>[ \t\u00a0]+(?:" + "|".join(_MONTHS) + r")[ \t\u00a0]+)"
    r"(?P<year>19[0-9]{2}|20[0-9]{2})(?P<after>[ \t\u00a0]+)(?P<unit>roku\b|r\.(?!\w))",
    re.IGNORECASE,
)


def _named_date(match):
    day, year = int(match["day"]), int(match["year"])
    month = match["month"].casefold()
    try:
        date(year, _MONTHS.index(month.strip()) + 1, day)
    except ValueError:
        return match[0]
    # "Dziś jest" takes a nominative day; "w sobotę" takes a genitive day.
    day_words = _ordinal(day, "" if match["today"] else "ego")
    if year == 2000:
        year_words = "dwutysięcznego"
    elif year == 1900:
        year_words = "tysiąc dziewięćsetnego"
    else:
        year_words = _cardinal(year // 100 * 100) + " " + _ordinal(year % 100, "ego")
    unit = "roku"
    if match["unit"].casefold() == "r.":
        after = match.string[match.end():].lstrip()
        if not after or after[0].isupper():
            unit += "."
    return match["context"] + match["before"] + day_words + month + year_words + match["after"] + unit


_INTEGER = re.compile(r"(?:0|[1-9][0-9]{0,5})")
_VALUE = re.compile(r"([-−]?)(0|[1-9][0-9]{0,5})([.,;:!?]?)")
_GENITIVE_AFTER = frozenset(("od", "do", "dla", "bez", "z", "około", "poniżej", "powyżej"))
_LOCATIVE_AFTER = frozenset(("po", "na", "w", "przy"))
_GENITIVE = frozenset("osób minut godzin sekund dni tygodni miesięcy lat miejsc biletów nagrań "
                      "stopni kilometrów metrów punktów stron sztuk".split())
_LOCATIVE = frozenset("minutach godzinach sekundach dniach tygodniach miesiącach latach "
                      "miejscach piętrach stronach kilometrach metrach".split())
_INSTRUMENTAL_FEMININE = frozenset("osobami minutami godzinami sekundami".split())
_INSTRUMENTAL = _INSTRUMENTAL_FEMININE.union(("mikrofonami", "biletami", "nagraniami", "pasażerami"))
_FEMININE = frozenset("osoby minuty godziny sekundy strony sztuki kobiety dziewczyny".split())
_FEMININE_LOCATIVE = frozenset("osobie minucie godzinie sekundzie stronie".split())
_UNITS = {"°c": "stopni Celsjusza", "km/h": "kilometrów na godzinę"}
_ORDINAL_ENDINGS = {"edycja": "a", "próba": "a", "rocznica": "a", "urodziny": "e",
                    "miejsce": "e", "zawodnik": "", "odcinek": "", "rozdział": ""}
_END = ".,;:!?"


def _quantity(n, before, prev, noun):
    genitive = prev in _GENITIVE_AFTER or (before == "w" and prev == "ciągu")
    if n == 1:
        if (genitive and noun in _FEMININE) or (prev in _LOCATIVE_AFTER and noun in _FEMININE_LOCATIVE):
            return "jednej"
        return None
    if genitive and noun in _GENITIVE:
        return _oblique(n)
    if prev in _LOCATIVE_AFTER and noun in _LOCATIVE:
        return _oblique(n)
    if prev in ("z", "ze", "przed", "między") and noun in _INSTRUMENTAL:
        return _oblique(n, instrumental=True, feminine=noun in _INSTRUMENTAL_FEMININE)
    if n % 10 == 2 and n != 12 and noun in _FEMININE:
        return _cardinal(n).removesuffix("dwa") + "dwie"
    return None


def expand(text):
    if not re.search("[0-9]", text):
        return text
    stripped = text.strip()
    single = _VALUE.fullmatch(stripped)
    if single:
        sign, digits, end = single.groups()
        # An isolated "1." can be a list marker and "12:" can start a time.
        if end in (".", ":"):
            return text
        words = ("minus " if sign else "") + _cardinal(int(digits))
        return text.replace(stripped, words + end)

    text = _DATE.sub(_named_date, text)
    # Preserve spacing and match whole tokens to avoid rewriting parts of dates, prices, versions and URLs.
    parts = re.split(r"(\s+)", text)
    tokens = parts[::2]
    lower = [t.casefold() for t in tokens]
    for i, token in enumerate(tokens):
        match = _VALUE.fullmatch(token)
        if not match:
            continue
        negative, digits, end = match.groups()
        n = int(digits)
        before = lower[i - 2] if i >= 2 else ""
        prev = lower[i - 1] if i else ""
        nxt = lower[i + 1] if i + 1 < len(tokens) else ""
        noun = nxt.rstrip(_END)
        if (prev and prev[-1].isdigit()) or (nxt and nxt[0].isdigit()):
            continue
        replacement = None
        if not end and n <= 99 and prev in ("od", "do") and noun in _UNITS:
            if negative and noun != "°c":
                continue
            replacement = ("minus " if negative else "") + _oblique(n)
            unit = _UNITS[noun] if n != 1 else ("stopnia Celsjusza" if noun == "°c" else "kilometra na godzinę")
            parts[2 * i + 2] = unit + tokens[i + 1][len(noun):]
        elif negative:
            continue
        elif not end and 1 <= n <= 99:
            replacement = _quantity(n, before, prev, noun)
            if prev == "od" and nxt == "do" and i + 3 < len(tokens):
                last = lower[i + 3].rstrip(_END)
                if (n > 1 and _INTEGER.fullmatch(tokens[i + 2]) and 2 <= int(tokens[i + 2]) <= 99
                        and (last in _GENITIVE or last in _UNITS)):
                    replacement = _oblique(n)
        elif end == "." and 1 <= n <= 99 and noun in _ORDINAL_ENDINGS and tokens[i + 1].islower():
            replacement = _ordinal(n, _ORDINAL_ENDINGS[noun])
            end = ""
        if (prev in ("numer", "numer:", "nr", "nr.", "dokładnie", "wybrali", "wybrano")
                or (prev == "ich" and before in ("było", "jest"))):
            if not nxt or (end in (".", "!", "?") and tokens[i + 1].istitle()):
                replacement = _cardinal(n)
        if replacement is not None:
            parts[2 * i] = replacement + end
    return "".join(parts)
