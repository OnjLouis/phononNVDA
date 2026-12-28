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
_GENITIVE_HUNDREDS = ("", "stu", "dwustu", "trzystu", "czterystu", "pięciuset", "sześciuset",
                      "siedmiuset", "ośmiuset", "dziewięciuset")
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
    if n >= 100:
        hundreds, rest = divmod(n, 100)
        prefix = _GENITIVE_HUNDREDS[hundreds]
        if not rest:
            return prefix
        tail = "jeden" if rest == 1 else _oblique(rest, instrumental, feminine)
        return prefix + " " + tail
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
    r"|od|do|dnia|wydano|opublikowano|(?P<today>dziś|dzisiaj)[ \t\u00a0]+jest)"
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
# Match the engine's single-digit right operand so a time like 3:02 stays intact.
# Polish 'do' takes the genitive, which bare digits do not reliably convey.
_SCORE = re.compile(
    r"(?<!\S)(?P<label>(?:wynik|proporcja|stosunek):?[ \t\u00a0]+)"
    r"(?P<left>0|[1-9][0-9]{0,2})(?:[ \t\u00a0]*:[ \t\u00a0]*|[ \t\u00a0]+do[ \t\u00a0]+)"
    r"(?P<right>[0-9])(?=[.,;!?]*(?:\s|\Z))",
    re.IGNORECASE,
)
_VALUE = re.compile(r"([-−]?)(0|[1-9][0-9]{0,5})([.,;:!?]?)")
_POSITION = re.compile(r"(?<!\S)([1-9][0-9]{0,2})[ \t\u00a0]+[zZ][ \t\u00a0]+([1-9][0-9]{0,2})([.,;:!?]?\s*)\Z")
_ARCHITECTURE = re.compile(r"[xX](64|86)([.,;:!?]?)")
_LABEL_NUMBER = re.compile(r"(?<!\S)(?:x(?:64|86)|[1-9][0-9]{0,2})(?=(?:\s+skrót)?\Z)", re.IGNORECASE)
_APPLICATION_CAPTION = re.compile(r"([ \t\u00a0]*[A-Z][A-Z0-9_-]+[ \t\u00a0]+)[xX](64|86)([ \t\u00a0]*)")
_SELECTION = frozenset(("wybrali", "wybrano", "zaznaczono"))
_PARTITIVE_AFTER = _SELECTION.union(("przeczytałem", "przeczytałam", "przeczytał", "przeczytała",
                                     "przeczytali", "przeczytały", "przeczytano"))
_CARDINAL_AFTER = _SELECTION.union(("numer", "numer:", "nr", "nr.", "dokładnie"))
_GENITIVE_AFTER = frozenset(("od", "do", "dla", "bez", "z", "ze", "około", "poniżej", "powyżej"))
_LOCATIVE_AFTER = frozenset(("po", "na", "w", "przy"))
_GENITIVE = frozenset("osób minut godzin sekund dni tygodni miesięcy lat miejsc biletów nagrań "
                      "stopni kilometrów metrów punktów stron sztuk".split())
_LOCATIVE = frozenset("minutach godzinach sekundach dniach tygodniach miesiącach latach "
                      "miejscach piętrach stronach kilometrach metrach".split())
_INSTRUMENTAL_FEMININE = frozenset("osobami minutami godzinami sekundami".split())
_INSTRUMENTAL = _INSTRUMENTAL_FEMININE.union(("mikrofonami", "biletami", "nagraniami", "pasażerami"))
_FEMININE = frozenset("osoby minuty godziny sekundy strony sztuki kobiety dziewczyny".split())
_LIST_NOUNS = frozenset("element elementy elementów elementem elementami ikona ikony ikon ikoną ikonami".split())
_FEMININE_LOCATIVE = frozenset("osobie minucie godzinie sekundzie stronie".split())
_UNITS = {"°c": "stopni Celsjusza", "km/h": "kilometrów na godzinę"}
_ORDINAL_ENDINGS = {"edycja": "a", "próba": "a", "rocznica": "a", "urodziny": "e",
                    "miejsce": "e", "zawodnik": "", "odcinek": "", "rozdział": ""}
_END = ".,;:!?"


def _score(match):
    return f"{match['label']}{_cardinal(int(match['left']))} do {_oblique(int(match['right']))}"


def _application_caption(text):
    match = _APPLICATION_CAPTION.fullmatch(text)
    if match:
        return f"{match[1]}iks {_cardinal(int(match[2]))}{match[3]}"
    return None


def _position(text, *, after_label=False):
    # Match only a trailing position. Four digits after "z" could be a year.
    match = _POSITION.search(text)
    if not match:
        return text
    index, total = int(match[1]), int(match[2])
    if index > total:
        return text
    label = text[:match.start()]
    name = label.rstrip()
    last = name.rsplit(None, 1)[-1].casefold() if name else ""
    # A quantity selected or read takes the genitive, unlike a position.
    if last in _PARTITIVE_AFTER:
        link = "ze" if 100 <= total < 200 else "z"
        return f"{label}{_cardinal(index)} {link} {_oblique(total)}{match[3]}"
    # A compact app caption such as REAPER x64 is distinguishable from prose.
    if name:
        caption = _application_caption(label)
        if caption is None:
            return text
        label = caption
    count = _cardinal(total)
    # A synthesis-only hyphen keeps the short "z" audible before "sz".
    joiner = "z-" if count.startswith("sz") else "z "
    # After a label the hyphen can add a syllable to 'trzy z-sześćdziesiąt ...'.
    if after_label and index == 3 and 61 <= total <= 69:
        joiner = "z "
    return f"{label}{_cardinal(index)} {joiner}{count}{match[3]}"


def dated_position(text, previous=""):
    # A label ending in an ISO date can arrive in the same string as the position.
    if not text or not text[-1].isdigit() or ("-" not in text and "-" not in previous):
        return None
    match = _POSITION.search(text)
    if not match:
        return None
    label = text[:match.start()].rstrip()
    context = (label or previous).removesuffix(",").rstrip()
    if not re.search(r"(?<!\S)[0-9]{4}-[0-9]{2}-[0-9]{2}\Z", context):
        return None
    try:
        date.fromisoformat(context[-10:])
    except ValueError:
        return None
    if label:
        return desktop_position((context, match[0]))
    # An intervening NVDA index means the label has already been queued.
    spoken = _position(match[0], after_label=True)
    return spoken if spoken != match[0] else None


def desktop_position(parts):
    # Check the separate position before joining the strings and losing that boundary.
    counter = parts[-1].strip()
    match = _POSITION.fullmatch(counter)
    if not match or match[3]:
        return None
    spoken = _position(counter, after_label=True)
    if spoken == counter:
        return None
    label = " ".join(part.strip() for part in parts[:-1] if part.strip())
    if not label or label.rsplit(None, 1)[-1].casefold() in _PARTITIVE_AFTER:
        return None
    # Separate a number in the label from the position without rewriting version strings.
    label = _LABEL_NUMBER.sub(lambda m: expand(m[0]), label)
    separator = " " if label[-1] in _END else ", "
    return label + separator + spoken


def _list_count(n, before, prev, noun):
    # Polish NVDA uses "z 1 elementem", "z 63 elementami" and "z 65 elementów".
    if prev in ("z", "ze"):
        if before.isdigit():
            return None
        if n == 1:
            return {"elementem": "jednym", "ikoną": "jedną"}.get(noun)
        if noun in ("elementami", "ikonami") and n:
            return _oblique(n, instrumental=True, feminine=noun == "ikonami")
        if noun in ("elementów", "ikon"):
            return _oblique(n) if n else "zerem"
        return None
    if prev in _GENITIVE_AFTER:
        return _oblique(n) if noun in ("elementów", "ikon") else None
    if n == 1:
        return {"element": "jeden", "ikona": "jedna"}.get(noun)
    if noun == "ikony" and n % 10 == 2 and n % 100 != 12:
        return _cardinal(n).removesuffix("dwa") + "dwie"
    if noun in ("elementy", "elementów", "ikony", "ikon"):
        return _cardinal(n)
    return None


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
    architecture = _ARCHITECTURE.fullmatch(stripped)
    if architecture:
        return text.replace(stripped, f"iks {_cardinal(int(architecture[1]))}{architecture[2]}", 1)
    caption = _application_caption(text)
    if caption is not None:
        return caption
    single = _VALUE.fullmatch(stripped)
    if single:
        sign, digits, end = single.groups()
        # An isolated "1." can be a list marker and "12:" can start a time.
        if end in (".", ":"):
            return text
        words = ("minus " if sign else "") + _cardinal(int(digits))
        return text.replace(stripped, words + end)

    text = _position(_DATE.sub(_named_date, text))
    text = _SCORE.sub(_score, text)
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
        elif not end and n <= 999 and noun in _LIST_NOUNS:
            replacement = _list_count(n, before, prev, noun)
            if replacement and prev == "z" and 100 <= n < 200:
                parts[2 * i - 2] += "e"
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
        if prev in _CARDINAL_AFTER or (prev == "ich" and before in ("było", "jest")):
            if not nxt or (end in (".", "!", "?") and tokens[i + 1].istitle()):
                replacement = _cardinal(n)
        if replacement is not None:
            parts[2 * i] = replacement + end
    return "".join(parts)
