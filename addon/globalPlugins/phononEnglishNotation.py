# SPDX-License-Identifier: GPL-2.0-or-later
"""Pass vulnerable notation to the native rules before NVDA expands symbols."""
import re

import globalPluginHandler
from speech.commands import CharacterModeCommand, LangChangeCommand
from speech.extensions import filter_speechSequence
from synthDriverHandler import getSynth


_QUANTITY = r"[0-9]{1,12}(?:[.,][0-9]{1,12}){0,3}"
_START = r"(?<![\w./-])"
_END = r"(?![\w/:-]|\.\w)"
_DAY_MONTH = r"[0-9]{1,2}/[0-9]{1,2}"
_RECIPE_UNIT = re.compile(r"[ \t]+(?:cups?|tablespoons?|teaspoons?)\b", re.IGNORECASE)
_FRACTIONS = {
    2: ("half", "halves"), 3: ("third", "thirds"), 4: ("quarter", "quarters"),
    5: ("fifth", "fifths"), 6: ("sixth", "sixths"), 7: ("seventh", "sevenths"),
    8: ("eighth", "eighths"), 9: ("ninth", "ninths"), 10: ("tenth", "tenths"),
    16: ("sixteenth", "sixteenths"), 32: ("thirty-second", "thirty-seconds"),
}
_NOTATION = re.compile(
    r"(?<![\w./-])[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}(?![\w/-]|\.\w)"
    rf"|(?<!\S)[<>][ \t]+{_QUANTITY}(?![\w/+-]|[.,][0-9])"
    rf"|(?<![\w./-]){_QUANTITY}[ \t]*(?:km|cm|mm|mi|m)[\u00b2\u00b3](?!\w)"
    r"|(?<![\w./-])[0-9]{0,12}[\u00bc\u00bd\u00be](?!\w)"
    rf"|{_START}{_DAY_MONTH}[ \t]+to[ \t]+{_DAY_MONTH}{_END}"
    rf"|{_START}(?P<amount>{_QUANTITY})[ \t]*(?P<unit>m[ \t]*Ah|k[ \t]*Wh){_END}"
    rf"|{_START}(?P<duration>(?:[0-9]{{1,4}}h[ \t]*)?[0-9]{{1,4}}m[ \t]*[0-5]?[0-9]s){_END}"
    rf"|{_START}(?P<score>(?i:score(?:[ \t]+(?:is|was|of))?)[ \t:]+)"
    rf"(?P<left>[0-9]{{1,3}}):(?P<right>[0-9]{{1,3}}){_END}"
    rf"|{_START}(?P<context>(?i:fraction(?:[ \t]+(?:is|was|of))?)[ \t:]+)?"
    rf"(?P<numerator>[1-9][0-9]?)/(?P<denominator>[1-9][0-9]?){_END}"
)


def _format(match, native, british):
    text = match[0]
    if match["unit"]:
        # Keep the mixed-case unit together before the host can split it.
        unit = "mAh" if match["unit"].startswith("m") else "kWh"
        amount = match["amount"]
        result = native(f"{amount} {unit}", british)
        if result == f"{amount} {unit}":
            return text
        return result.removesuffix("s") if amount == "1" else result
    if match["duration"]:
        names = {"h": "hour", "m": "minute", "s": "second"}
        parts = []
        for value, unit in re.findall(r"([0-9]+)([hms])", text):
            count = int(value)
            parts.append(f"{count} {names[unit]}{'s' if count != 1 else ''}")
        return " ".join(parts)
    if match["score"]:
        left, right = (str(int(match[key])) for key in ("left", "right"))
        return f"{match['score']}{left} to {right if right != '0' else 'zero'}"
    if match["numerator"]:
        # A bare slash pair can also be a date, a ratio, or part of a path.
        context = match["context"]
        if not context and not _RECIPE_UNIT.match(match.string, match.end()):
            return text
        numerator, denominator = int(match["numerator"]), int(match["denominator"])
        if numerator >= denominator or denominator not in _FRACTIONS:
            return text
        return f"{context or ''}{numerator} {_FRACTIONS[denominator][numerator != 1]}"
    return native(text, british)


_FRENCH = re.compile(
    r"[\u00bc\u00bd\u00be\u00b2\u00b3€]|\d[/:\-‑]\d|\d[.,]\d|"
    r"\b[A-Z]{1,4}[-‑]\d|\bvs\.?|\b(?:années|bd|av\.|fg\.|imp\.|Mt|c\.)\s|"
    r"\b\d{1,2} h 0\d\b|\b[IVXL]+(?:e|er)?\b"
)
_EXTERNAL_SYNTAX = re.compile(r"[@\\]|://|(?:^|\s)[./~]|(?:^|\s)[a-zA-Z]+[/\\]|[a-zA-Z]+\.\w+\.\w+")


def _locale(locale):
    return (locale or "").lower().replace("-", "_")


def filter_notation(sequence):
    synth = getSynth()
    if getattr(synth, "name", None) != "phononLocal":
        return sequence
    default = _locale(synth.language)
    if default.split("_", 1)[0] not in ("en", "fr"):
        return sequence

    from synthDrivers.phononLocal._runtime import format_english_notation, format_french_notation

    locale = default
    spelling = False
    result = None
    for index, item in enumerate(sequence):
        if isinstance(item, LangChangeCommand):
            locale = _locale(item.lang) or default
        elif isinstance(item, CharacterModeCommand):
            spelling = item.state
        elif isinstance(item, str) and not spelling and len(item.strip()) > 1:
            language = locale.split("_", 1)[0]
            if language == "en":
                british = locale == "en_gb" or (locale == "en" and default == "en_gb")
                text = _NOTATION.sub(lambda match: _format(match, format_english_notation, british), item)
            elif language == "fr" and _FRENCH.search(item) and not _EXTERNAL_SYNTAX.search(item):
                # Keep the surrounding words: a range, a score and a date can look alike.
                text = format_french_notation(item)
            else:
                continue
            if text != item:
                if result is None:
                    result = list(sequence)
                result[index] = text
    return sequence if result is None else result


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    def __init__(self):
        super().__init__()
        filter_speechSequence.register(filter_notation)

    def terminate(self):
        filter_speechSequence.unregister(filter_notation)
        super().terminate()
