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


