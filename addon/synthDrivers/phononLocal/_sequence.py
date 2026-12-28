# SPDX-License-Identifier: GPL-2.0-or-later
"""Prepare bounded requests without changing NVDA's command ordering."""
import builtins
import re
import unicodedata

from speech.commands import BreakCommand, CharacterModeCommand, EndUtteranceCommand, IndexCommand, PitchCommand, LangChangeCommand
from ._imports import is_imported
from ._key_names import key_name
from ._polish_numbers import dated_position, desktop_position
from ._runtime import MAX_INPUT, language


_HAMZA_ABOVE_ALIF = "\u0623"
_HAMZA_ABOVE_ALIF_NAME = "\u0647\u064e\u0645\u0652\u0632\u064e\u0629 \u0641\u064e\u0648\u0652\u0642\u064e \u0627\u0644\u0623\u064e\u0644\u0650\u0641!"

# Bare letters and digits can sound like unfinished phrases to the model.
# These prompts are for isolated spelling requests, not normal text.
_LETTER_PROMPTS = {
    # Some short written names still cause run-ons; use the tested prompt variants.
    "ar": {_HAMZA_ABOVE_ALIF: _HAMZA_ABOVE_ALIF_NAME,
           "\u0621": "\u0647\u064e\u0645\u0652\u0632\u064e\u0629 \u0639\u064e\u0644\u064e\u0649 \u0627\u0644\u0633\u0651\u064e\u0637\u0652\u0631!",
           "\u0629": "\u062a\u064e\u0627\u0621\u0652 \u0645\u064e\u0631\u0652\u0628\u064f\u0648\u0637\u064e\u0629!",
           "\u0649": "\u0623\u064e\u0644\u0650\u0641\u0652 \u0645\u064e\u0642\u0652\u0635\u064f\u0648\u0631\u064e\u0629!",
           "\u062f": "\u062f\u064e\u0627\u0644\u0652!", "\u0645": "\u0645\u0650\u064a\u0645\u0652!"},
    "fi": {"b": "be!", "e": "e-kirjain!", "f": "\u00e4ff\u00e4!", "g": "gee?",
           "i": "i-kirjain!", "j": "ji!", "o": "o-kirjain!", "u": "u-kirjain!", "y": "y-kirjain!"},
    "hi": {vowel: vowel + "!" for vowel in "\u0905\u0906\u0907\u0908\u0909\u090a\u090b\u090f\u0910\u0913\u0914"},
    "ja": {"r": "\u30a2\u30fc\u30eb\u3002"},
    "sv": {"7": "sju?", "i": "bokstaven i!", "l": "ell?", "u": "u?"},
    "no": {
        "0": "null!", "1": "en!", "2": "to!", "3": "tre!", "4": "fire!", "5": "fem!", "6": "seks!!",
        "7": "sju!", "8": "\u00e5tte!", "9": "ni!",
        "a": "a!", "c": "se!", "f": "eff!", "h": "h\u00e5!", "i": "i!!", "l": "ell!", "n": "enn!",
        "o": "o!", "q": "ku!", "s": "ess!", "u": "u!", "x": "eks!", "y": "y!",
    },
    "pl": {
        "0": "zero!", "1": "jeden!", "2": "dwa!", "3": "trzy!", "4": "cztery!", "5": "pi\u0119\u0107!",
        "6": "sze\u015b\u0107!", "7": "siedem!", "8": "osiem!", "9": "dziewi\u0119\u0107!",
        "a": "a!!", "\u0105": "'\u0105?", "b": "be!", "c": "ce!", "\u0107": "cie!", "d": "de!!",
        "e": "e!!", "\u0119": "e z ogonkiem!", "f": "ef!", "g": "gie!", "h": "ha!", "i": "i!", "j": "jot!",
        "k": "ka!!", "l": "el!!", "\u0142": "e\u0142!!", "m": "em!!", "n": "en!", "\u0144": "e\u0144!!",
        "o": "o!!", "\u00f3": "'\u00f3!", "p": "pe!!", "q": "ku!", "r": "er!!", "s": "es!",
        "\u015b": "e\u015b!!", "t": "te!!", "u": "u!!", "v": "fau!", "w": "wu!", "x": "iks!",
        "y": "igrek!", "z": "zet!", "\u017a": "ziet!", "\u017c": "\u017cet!",
    },
}
# The reported C/T shortcut cases were checked with each of these language models.
_KEY_NAMES = {
    "ar": {"c": "\u0633\u064a", "t": "\u062a\u064a"},
    "de": {"c": "zeh", "t": "tee"},
    "es": {"c": "ce", "t": "te"},
    "fi": {"c": "see", "t": "tee"},
    "fr": {"c": "c\u00e9", "t": "t\u00e9"},
    "hi": {"c": "\u0938\u0940", "t": "\u091f\u0940"},
    "it": {"c": "ci", "t": "ti"},
    "ja": {"c": "\u30b7\u30fc", "t": "\u30c6\u30a3\u30fc"},
    "ko": {"c": "\uc528", "t": "\ud2f0"},
    "nl": {"c": "cee", "t": "tee"},
    "no": {"c": "se", "t": "te"},
    "pt": {"c": "c\u00ea", "t": "t\u00ea"},
    "sv": {"c": "se", "t": "te"},
}
_MODIFIERS = ("shift", "control", "ctrl", "alt", "windows", "win", "nvda")
_CONTROL_NAME = "Control"
_CONTROL_ABBREVIATION = re.compile(r"(?<!\S)([\[(]?)ctrl([\])]?[.,;:!?]?)(?!\S|\s*\+)", re.IGNORECASE)
_LATIN_LANGUAGES = frozenset({"en", "fr", "de", "es", "pt", "fi", "it", "no", "nl", "pl", "sv"})
_LANGUAGE_SCRIPTS = {"ar": "ARABIC", "hi": "DEVANAGARI", "ja": "JAPANESE", "ko": "HANGUL"}
_WEB_TOKEN = re.compile(r"(?:https?://|www\.)\S+|(?<!\S)[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.IGNORECASE)
_POSITION_TEMPLATE = "{number} of {total}"
_PT_TEENS = ("dez", "onze", "doze", "treze", "catorze", "quinze",
             "dezasseis", "dezassete", "dezoito", "dezanove")
_PT_TENS = ("", "", "vinte", "trinta", "quarenta", "cinquenta",
            "sessenta", "setenta", "oitenta", "noventa")
_PT_HUNDREDS = ("", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos",
                "seiscentos", "setecentos", "oitocentos", "novecentos")
_PT_BR_TEENS = {14: "quatorze", 16: "dezesseis", 17: "dezessete", 19: "dezenove"}
_LARGE_POSITION_TOTAL = 100
_MAX_POSITION_DIGITS = 6


def _script(language):
    return "LATIN" if language in _LATIN_LANGUAGES else _LANGUAGE_SCRIPTS.get(language)


def _script_runs(text, primary, fallback, default):
    def classify(segment):
        for index, char in enumerate(segment):
            if char.isalpha():
                script = unicodedata.name(char, "").split(" ", 1)[0]
                if script in ("HIRAGANA", "KATAKANA", "CJK"):
                    script = "JAPANESE"
                if script in (primary, fallback):
                    yield index, script

    def signals():
        end = 0
        for token in _WEB_TOKEN.finditer(text):
            yield from ((end + offset, script) for offset, script in classify(text[end:token.start()]))
            yield token.start(), "LATIN"
            end = token.end()
        yield from ((end + offset, script) for offset, script in classify(text[end:]))

    start, previous = 0, None
    for offset, script in signals():
        if previous is not None and previous != script:
            yield ("fallback" if previous == fallback else "primary", text[start:offset])
            start = offset
        previous = script
    yield ("fallback" if (previous or default) == fallback else "primary", text[start:])


def route_fallback(prepared, primary, fallback, language, *, has_mapping=None):
    """Route prose and isolated letters without changing indexes or spelling mode."""
    tag = None
    mapped = False
    primary_script, fallback_script = _script(primary), _script(fallback)
    use_scripts = primary_script is not None and fallback_script is not None and primary_script != fallback_script
    for kind, value in prepared:
        if kind == "language":
            tag = language(value) if value else None
            mapped = has_mapping(value) if has_mapping else False
        if not mapped and kind == "text" and tag in (None, primary, fallback):
            if use_scripts:
                runs = list(_script_runs(value, primary_script, fallback_script,
                                         fallback_script if tag == fallback else primary_script))
                for target, part in runs:
                    yield target + ("Part" if len(runs) > 1 else ""), part
                continue
            if tag == fallback:
                yield "fallback", value
                continue
        if not mapped and kind in ("character", "key") and tag in (None, primary, fallback):
            if use_scripts and value.isalpha():
                target, _ = next(_script_runs(value, primary_script, fallback_script,
                                              fallback_script if tag == fallback else primary_script))
                if target == "fallback":
                    yield "fallback-" + kind, value
                    continue
            elif tag == fallback:
                yield "fallback-" + kind, value
                continue
        yield kind, value


def _is_single_key(text):
    return len(text) == 1 and (text.isalpha() or text.isdecimal())


def character_prompt(character, locale, *, input_help=False, voice_locale=None):
    character = unicodedata.normalize("NFC", character)
    if locale == "ar" and (name := isolated_arabic_prompt(character, locale)):
        return name
    if not _is_single_key(character):
        return None
    digit = unicodedata.decimal(character, None)
    character = str(digit) if digit is not None else character.lower()
    if input_help:
        name = _KEY_NAMES.get(locale, {}).get(character)
        if name is not None:
            return name + "!"
    prompt = _LETTER_PROMPTS.get(locale, {}).get(character)
    if prompt is not None:
        return prompt
    name = key_name(character, locale, voice_locale)
    return name + "!" if name is not None else None


_ARABIC_MARKS = {
    "\u064b": "تَنْوِين الفَتْح", "\u064c": "تَنْوِين الضَّمّ", "\u064d": "تَنْوِين الكَسْر",
    "\u064e": "فَتْحَة", "\u064f": "ضَمَّة", "\u0650": "كَسْرَة",
    "\u0651": "شَدَّة", "\u0652": "سُكُون",
}


def isolated_arabic_prompt(text, locale):
    if locale != "ar" or not text or len(text) > 4:
        return None
    text = unicodedata.normalize("NFC", text)
    if text == "ر":
        return "رَاء!"
    if text in ("\u0621", _HAMZA_ABOVE_ALIF, "\u0629", "\u0649"):
        return _LETTER_PROMPTS["ar"][text]
    marks = [c for c in text if c in _ARABIC_MARKS]
    if not marks:
        return None
    base = "".join(c for c in text if c not in _ARABIC_MARKS)
    words = []
    if base:
        if len(base) != 1 or not "\u0600" <= base <= "\u06ff":
            return None
        name = {"ب": "بَاء", "ر": "رَاء"}.get(base) or _LETTER_PROMPTS["ar"].get(base) or key_name(base, "ar", None)
        if not name:
            return None
        words.append(name.removesuffix("!"))
    # Canonical order places the vowel first. Say the doubling before it.
    if "\u0651" in marks:
        words.append(_ARABIC_MARKS["\u0651"])
    words.extend(_ARABIC_MARKS[c] for c in marks if c != "\u0651")
    return " ".join(words) + "!"


# Tested characters that can also arrive as standalone text, e.g. after a space.
_ECHO_KEYS = {
    "ar": "0\u0627\u062f\u0645\u0648",
    "fi": "eiou7",
    "hi": "7\u0905\u0907\u090f",
    "it": "7",
    "ko": "07\u3131\u3134\u3137\u3139\u3141\u3147",
    "nl": "io",
    "no": "ainou07",
    "pl": "aeionrtu07",
    "sv": "arnu0",
}
_ECHO_WORDS = {
    "hi": {s: s + "!" for s in (
        "\u0915\u093e", "\u0915\u094b", "\u0915\u0940", "\u0938\u0947",
        "\u0914\u0930", "\u090f\u0915", "\u0939\u0948", "\u092a\u0930",
    )},
    "pl": {"do": "do!", "od": "od!", "po": "po,!"},
}
_VOICE_WORDS = {
    ("pl", "\u0141ukasz"): {"na": "na!"},
    ("pl", "Micha\u0142"): {"to": "to!!"},
    ("sv", "Fredrik"): {"p\u00e5": "p\u00e5!!", "\u00e4r": "\u00e4r!", "nej": "nej!", "en": "en!", "nu": "nu!"},
    ("sv", "Lovisa"): {"p\u00e5": "p\u00e5!"},
    ("sv", "Maja"): {"nej": "nej!"},
    ("sv", "Mattias"): {"och": "och!!!"},
    ("sv", "Saga"): {"vi": "vi!!", "nu": "nu,!"},
}
_IMPORTED_POLISH = {"r": "er!", "n": "en,!", "t": "te!!!"}
_SWEDISH_KEYS = {"t": "te!!", "7": "sju,!", "o": "o,!", "e": "e,!"}
_SWEDISH_VOICE_KEYS = {
    "Fredrik": {"u": "u!!", "i": "i!"},
    "Saga": {"i": "i!"},
    "Gustav": {"n": "enn?"},
}


def short_prompt(text, locale, voice, *, spelling=False):
    """Choose a prompt for an isolated utterance, never a substring."""
    if not text or len(text) > 3:
        return None
    if locale == "ar" and not spelling:
        prompt = isolated_arabic_prompt(text, locale)
        if prompt:
            return prompt
    if not voice:
        return None
    if is_imported(voice):
        if locale != "pl":
            return None
        if text in ("na", "Na") and not spelling:
            return "na!"
        if text in ("a", "A", "e", "E", "i", "I") and not spelling:
            return character_prompt(text, locale)
        return _IMPORTED_POLISH.get(text.lower())
    if len(text) == 1:
        key = text.lower()
        if locale == "ja":
            if key in ("\u3042", "\u3048", "\u304b"):
                return key + "!"
            if spelling and key == "0" and voice == "Takumi":
                return "\u30bc\u30ed!!"
        if locale == "sv":
            prompt = _SWEDISH_VOICE_KEYS.get(voice, {}).get(key) or _SWEDISH_KEYS.get(key)
            if prompt:
                return prompt
        if not spelling and key in _ECHO_KEYS.get(locale, ""):
            return character_prompt(key, locale)
    if not spelling:
        return _VOICE_WORDS.get((locale, voice), {}).get(text) or _ECHO_WORDS.get(locale, {}).get(text)
    return None


def input_help_context():
    from inputCore import manager
    if manager is None or not manager.isInputHelpActive:
        return None
    from characterProcessing import processSpeechSymbol
    from keyLabels import localizedKeyLabels
    from speech import getCurrentLanguage

    labels = set(_MODIFIERS)
    labels.update(localizedKeyLabels.get(label, label).casefold() for label in _MODIFIERS)
    plus = " ".join((processSpeechSymbol(getCurrentLanguage(), "+") or "").split()) or "+"
    spoken = r"\s+".join(re.escape(word) for word in plus.split())
    separator = re.compile(rf"\s*(?:\+|(?<!\S){spoken}(?!\S))\s*", re.IGNORECASE)
    return labels, plus, separator


def chunks(text, limit=MAX_INPUT):
    while len(text) > limit:
        cut = text.rfind(" ", 0, limit + 1)
        if cut < limit // 2:
            cut = limit
        yield text[:cut]
        text = text[cut:].lstrip()
    if text:
        yield text


def expand_control_abbreviation(text, locale):
    if locale != "en":
        return text
    return _CONTROL_ABBREVIATION.sub(rf"\g<1>{_CONTROL_NAME}\g<2>", text)


def _portuguese_cardinal(number, brazilian):
    if number < 10:
        return key_name(str(number), "pt", None)
    if number < 20:
        return (_PT_BR_TEENS.get(number) if brazilian else None) or _PT_TEENS[number - 10]
    if number < 100:
        tens, rest = divmod(number, 10)
        return _PT_TENS[tens] + (" e " + _portuguese_cardinal(rest, brazilian) if rest else "")
    if number == 100:
        return "cem"
    if number < 1000:
        hundreds, rest = divmod(number, 100)
        return _PT_HUNDREDS[hundreds] + (" e " + _portuguese_cardinal(rest, brazilian) if rest else "")
    thousands, rest = divmod(number, 1000)
    head = "mil" if thousands == 1 else _portuguese_cardinal(thousands, brazilian) + " mil"
    if not rest:
        return head
    separator = " e " if rest < 100 or rest % 100 == 0 else " "
    return head + separator + _portuguese_cardinal(rest, brazilian)


def portuguese_position_prompt():
    # This count is translated by NVDA, not by the add-on.
    import languageHandler
    get_language = getattr(languageHandler, "getLanguage", None)
    translate = getattr(builtins, "_", None)
    if not get_language or not translate:
        return None
    ui_locale = get_language()
    if language(ui_locale) != "pt":
        return None
    template = translate(_POSITION_TEMPLATE)
    if "{number}" not in template or "{total}" not in template or template == _POSITION_TEMPLATE:
        return None
    pattern = re.compile(re.escape(template).replace(r"\{number\}", r"(?P<number>[0-9]+)")
                         .replace(r"\{total\}", r"(?P<total>[0-9]+)"))
    brazilian = ui_locale.lower().replace("-", "_") == "pt_br"

    def prompt(text):
        match = pattern.fullmatch(text)
        if not match:
            return None
        number, total = match["number"], match["total"]
        if any(part.startswith("0") or len(part) > _MAX_POSITION_DIGITS for part in (number, total)):
            return text
        index, count = int(number), int(total)
        if index > count or count < _LARGE_POSITION_TOTAL:
            return text
        # Small numeric heads help the model distinguish "10 de" from "desde".
        return template.format(number=number if index < _LARGE_POSITION_TOTAL else _portuguese_cardinal(index, brazilian),
                               total=_portuguese_cardinal(count, brazilian))

    return prompt


def events(sequence, pitch, *, input_help=None, position=None, voice_language=None):
    result, parts = [], []
    character_mode = False
    tag = None

    def flush():
        if character_mode and any(any(c in _ARABIC_MARKS for c in part) for part in parts):
            result.extend(("character", part) for part in parts)
            parts.clear()
            return
        text = " ".join(parts).strip()
        if (voice_language == "pl" and tag in (None, "pl") and not character_mode
                and not input_help and len(text) <= MAX_INPUT):
            previous = ""
            if len(result) >= 2 and result[-1][0] == "index" and result[-2][0] == "text":
                previous = result[-2][1]
            expanded = dated_position(text, previous)
            if expanded is None and len(parts) > 1:
                expanded = desktop_position(parts)
            if expanded and len(expanded) <= MAX_INPUT:
                text = expanded
        kind = "character" if character_mode and (_is_single_key(text) or isolated_arabic_prompt(text, "ar")) else "text"
        if input_help and text:
            if _is_single_key(text):
                kind = "key"
            elif not character_mode:
                labels, plus, separator = input_help
                keys = separator.split(text)
                if len(keys) > 1 and _is_single_key(keys[-1]) and all(
                    key.casefold() in labels for key in keys[:-1]
                ):
                    modifiers = [_CONTROL_NAME if key.casefold() == "ctrl" else key for key in keys[:-1]]
                    prefix = f" {plus} ".join((*modifiers, ""))
                    result.append(("shortcut", (text, prefix, keys[-1])))
                    parts.clear()
                    return
        result.extend((kind, part) for part in chunks(text))
        parts.clear()

    for item in sequence:
        if isinstance(item, str):
            count = position(item.strip()) if not character_mode and position is not None and tag in (None, "pt") else None
            if character_mode:
                for c in unicodedata.normalize("NFC", item):
                    if c.isspace():
                        continue
                    if c in _ARABIC_MARKS and parts and "\u0600" <= parts[-1][0] <= "\u06ff":
                        parts[-1] += c
                    else:
                        parts.append(c)
            elif count is not None:
                before = len(result)
                flush()
                if len(result) > before and result[-1][0] == "text":
                    result.append(("join", None))
                parts.append(count)
                flush()
            else:
                parts.append(item)
        elif isinstance(item, IndexCommand):
            flush()
            result.append(("index", item.index))
        elif isinstance(item, PitchCommand):
            flush()
            result.append(("pitch", item.newValue if not item.isDefault else pitch))
        elif isinstance(item, BreakCommand):
            flush()
            result.append(("break", max(0, min(10000, int(item.time)))))
        elif isinstance(item, CharacterModeCommand):
            flush()
            character_mode = item.state
        elif isinstance(item, EndUtteranceCommand) and character_mode:
            flush()
        elif isinstance(item, LangChangeCommand):
            flush()
            tag = None if item.lang is None else language(item.lang)
            result.append(("language", item.lang))
    flush()
    return result


