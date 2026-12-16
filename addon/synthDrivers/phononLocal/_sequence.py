# SPDX-License-Identifier: GPL-2.0-or-later
"""Prepare bounded requests without changing NVDA's command ordering."""
import re
import unicodedata

from speech.commands import BreakCommand, CharacterModeCommand, EndUtteranceCommand, IndexCommand, PitchCommand, LangChangeCommand
from ._runtime import MAX_INPUT


# Bare letters and digits can sound like unfinished phrases to the model.
# These prompts are for isolated spelling requests, not normal text.
_LETTER_PROMPTS = {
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
_ENGLISH_KEY_NAMES = dict(zip("abcdefghijklmnopqrstuvwxy", (
    "A", "bee", "see", "dee", "ee", "eff", "jee", "aitch", "eye", "jay", "kay", "ell", "em", "en",
    "oh", "pee", "cue", "ar", "ess", "tee", "you", "vee", "double you", "ex", "why",
)))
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
_LATIN_LANGUAGES = frozenset({"en", "fr", "de", "es", "pt", "fi", "it", "no", "nl", "pl", "sv"})
_WEB_TOKEN = re.compile(r"(?:https?://|www\.)\S+|(?<!\S)[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.IGNORECASE)


def _script(language):
    if language == "ar":
        return "ARABIC"
    return "LATIN" if language in _LATIN_LANGUAGES else None


def _script_runs(text, primary, fallback, default):
    def classify(segment):
        for index, char in enumerate(segment):
            if char.isalpha():
                script = unicodedata.name(char, "").split(" ", 1)[0]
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


def route_fallback(prepared, primary, fallback, language):
    """Route prose only; keep playback indexes, spelling and explicit other languages intact."""
    tag = None
    primary_script, fallback_script = _script(primary), _script(fallback)
    use_scripts = {primary_script, fallback_script} == {"ARABIC", "LATIN"}
    for kind, value in prepared:
        if kind == "language":
            tag = language(value) if value else None
        if kind == "text" and tag in (None, primary, fallback):
            if use_scripts:
                yield from _script_runs(value, primary_script, fallback_script,
                                        fallback_script if tag == fallback else primary_script)
                continue
            if tag == fallback:
                yield "fallback", value
                continue
        yield kind, value


def _is_single_key(text):
    return len(text) == 1 and (text.isalpha() or text.isdecimal())


def character_prompt(character, locale, *, input_help=False, voice_locale=None):
    character = character.lower()
    if input_help:
        if locale == "en":
            if character == "z":
                return "zee!" if (voice_locale or "").replace("-", "_").casefold() == "en_us" else "zed!"
            name = _ENGLISH_KEY_NAMES.get(character)
        else:
            name = _KEY_NAMES.get(locale, {}).get(character)
        if name is not None:
            return name + "!"
    return _LETTER_PROMPTS.get(locale, {}).get(character)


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


def events(sequence, pitch, *, input_help=None):
    result, parts = [], []
    character_mode = False

    def flush():
        text = " ".join(parts).strip()
        kind = "character" if character_mode and _is_single_key(text) else "text"
        if input_help and text:
            if _is_single_key(text):
                kind = "key"
            elif not character_mode:
                labels, plus, separator = input_help
                keys = separator.split(text)
                if len(keys) > 1 and _is_single_key(keys[-1]) and all(
                    key.casefold() in labels for key in keys[:-1]
                ):
                    prefix = f" {plus} ".join((*keys[:-1], ""))
                    result.append(("shortcut", (text, prefix, keys[-1])))
                    parts.clear()
                    return
        result.extend((kind, part) for part in chunks(text))
        parts.clear()

    for item in sequence:
        if isinstance(item, str):
            if character_mode:
                parts.extend(c for c in unicodedata.normalize("NFC", item) if not c.isspace())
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
            result.append(("language", item.lang))
    flush()
    return result


