# SPDX-License-Identifier: GPL-2.0-or-later
"""Pass vulnerable English notation to the native rules before NVDA expands symbols."""
import re

import globalPluginHandler
from speech.commands import CharacterModeCommand, LangChangeCommand
from speech.extensions import filter_speechSequence
from synthDriverHandler import getSynth


_QUANTITY = r"[0-9]{1,12}(?:[.,][0-9]{1,12}){0,3}"
_NOTATION = re.compile(
    r"(?<![\w./-])[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}(?![\w/-]|\.\w)"
    rf"|(?<!\S)[<>][ \t]+{_QUANTITY}(?![\w/+-]|[.,][0-9])"
    rf"|(?<![\w./-]){_QUANTITY}[ \t]*(?:km|cm|mm|mi|m)[\u00b2\u00b3](?!\w)"
    r"|(?<![\w./-])[0-9]{0,12}[\u00bc\u00bd\u00be](?!\w)"
)


def _english(locale):
    return (locale or "").lower().replace("-", "_")


def filter_notation(sequence):
    synth = getSynth()
    if getattr(synth, "name", None) != "phononLocal":
        return sequence
    default = _english(synth.language)
    if default.split("_", 1)[0] != "en":
        return sequence

    from synthDrivers.phononLocal._runtime import format_english_notation

    locale = default
    spelling = False
    result = None
    for index, item in enumerate(sequence):
        if isinstance(item, LangChangeCommand):
            locale = _english(item.lang) or default
        elif isinstance(item, CharacterModeCommand):
            spelling = item.state
        elif (isinstance(item, str) and not spelling and locale.split("_", 1)[0] == "en"
              and len(item.strip()) > 1):
            # Only these fragments need to travel before NVDA's symbol pass; leave all commands in place.
            british = locale == "en_gb" or (locale == "en" and default == "en_gb")
            text = _NOTATION.sub(lambda match: format_english_notation(match[0], british), item)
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
