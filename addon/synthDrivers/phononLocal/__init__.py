# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline Phonon speech with NVDA playback-timed notifications."""
from collections import OrderedDict
import json
import queue
import threading
import time

import config
import globalVars
import nvwave
from autoSettingsUtils.driverSetting import BooleanDriverSetting, DriverSetting
from autoSettingsUtils.utils import StringParameterInfo
from logHandler import log
from speech.commands import BreakCommand, CharacterModeCommand, IndexCommand, PitchCommand, LangChangeCommand
from synthDriverHandler import SynthDriver as BaseSynth, VoiceInfo, synthDoneSpeaking, synthIndexReached

from ._audio import PAUSE_LENGTHS, JoinedSpeechEdges, PauseAdjuster, Processor, Treble, boost_pcm, percent, prepare_volume_boost
from ._runtime import BASE_LANGUAGES, Engine, MODEL, NativeError, SAMPLE_RATE, WINDOWS, available, import_locales, language, language_models
from ._sequence import character_prompt, chunks, events, expand_control_abbreviation, input_help_context, isolated_arabic_prompt, portuguese_position_prompt, route_fallback, short_prompt
from ._tagged import TaggedEngines, resolve_voice
from . import _imports, _onsets, _polish_numbers, _runtime, _settings
from ._voice_languages import GROUPS, MODEL_GROUPS, normalise

GPU_STARTUP_TIMEOUT = 5.0
_REFRESH_FALLBACK_MODELS = object()
TREBLE_LEVELS = {"0": "0 dB", "3": "+3 dB", "6": "+6 dB"}


# Temperature scales sampling variation; it does not select a speaking style.
VOICE_VARIATIONS = {
    "less": ("Less", 0.1),
    "default": ("Default", 0.3),
    "more": ("More", 0.7),
}


def _prompt_temperature(variation, text, locale, *, spelling):
    # The Norwegian model can invent a spoken continuation after a lone word at More.
    if spelling or (variation == "more" and locale == "no" and text.rstrip(".!?").isalpha()):
        return VOICE_VARIATIONS["default"][1]
    return VOICE_VARIATIONS[variation][1]


def _prepare_text(text, locale, kind, *, partial):
    if locale in ("ar", "fi", "hi", "it", "ja", "ko", "nl", "no", "pl", "sv", "nb"):
        from ._korean_emoji import expand
        text = expand(text, locale)
    if not partial and locale == "pl" and kind in ("text", "primary", "fallback"):
        expanded = _polish_numbers.expand(text)
        return expanded if len(expanded) <= _runtime.MAX_INPUT else text
    return text


def _voice_treble(raw):
    if not isinstance(raw, str) or len(raw) > 65536:
        return {}
    try:
        levels = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(levels, dict):
        return {}
    return {key: value for key, value in levels.items()
            if isinstance(value, str) and value in TREBLE_LEVELS and value != "0"}


def stock_voice_files(models=None):
    if models is None:
        models = language_models(MODEL)
    return {normalise(path.stem): path.stem for root in (MODEL, *models.values())
            for path in (root / "voices").glob("*.safetensors")}


def _stock_catalogue(models):
    files = stock_voice_files(models)
    groups = {**GROUPS, **{key: names for key, names in MODEL_GROUPS.items() if language(key) in models}}
    return OrderedDict((files[normalise(name)], VoiceInfo(files[normalise(name)], name, language=locale))
                       for locale, names in groups.items() for name in names if normalise(name) in files)


def voice_catalogue(models=None, stock=None):
    """Return all installed voices, independent of the current synth-ring filter."""
    if models is None:
        models = language_models(MODEL)
    voices = _stock_catalogue(models) if stock is None else stock.copy()
    try:
        imported = _imports.list_voices(_imports.profile_root())
    except OSError:
        log.warning("Phonon could not read its imported voice catalogue.")
        return voices
    available_locales = import_locales(models)
    voices.update((voice.id, VoiceInfo(voice.id, voice.name, language=voice.locale))
                  for voice in imported if voice.locale in available_locales)
    return voices


class SynthDriver(BaseSynth):
    name = "phononLocal"
    description = "Phonon"
    supportedSettings = (
        DriverSetting("locale", "Language &filter", availableInSettingsRing=True, defaultVal="all"),
        BaseSynth.VoiceSetting(), BaseSynth.RateSetting(), BaseSynth.RateBoostSetting(),
        BaseSynth.PitchSetting(), BaseSynth.VolumeSetting(),
        BooleanDriverSetting("volumeBoost", "Volume &boost", availableInSettingsRing=True, defaultVal=False),
        DriverSetting("pauseLength", "Pa&use length", availableInSettingsRing=True, defaultVal="default"),
        BooleanDriverSetting("smoothSayAll", "Smoo&th Say All", availableInSettingsRing=True, defaultVal=False),
        *((BooleanDriverSetting("experimentalSayAll", "Experimental Say &All smoothing",
                                availableInSettingsRing=True, defaultVal=False),) if WINDOWS else ()),
        DriverSetting("voiceVariation", "Voice variatio&n", availableInSettingsRing=True, defaultVal="default"),
        DriverSetting("treble", "Treble ga&in", availableInSettingsRing=True, defaultVal="0", displayName="Treble"),
        BooleanDriverSetting("polishSentenceStarts", "Full Polish sentence starts", defaultVal=False),
    )
    supportedCommands = {IndexCommand, PitchCommand, BreakCommand, CharacterModeCommand, LangChangeCommand}
    supportedNotifications = {synthIndexReached, synthDoneSpeaking}

    @classmethod
    def check(cls):
        return not getattr(globalVars.appArgs, "secure", False) and available()

    def __init__(self):
        if not self.check():
            raise RuntimeError("Phonon's bundled model or supported 64-bit CPU runtime is unavailable.")
        super().__init__()
        self._models = language_models(MODEL)
        self._stock_voices = _stock_catalogue(self._models)
        if not self._stock_voices:
            raise RuntimeError("Phonon has no installed catalogue voices.")
        self._voices = self._catalogue()
        self._fallbackVoice = _settings.fallback_voice()
        self._taggedVoices = _settings.tagged_voices()
        self._voice = "Freya" if "Freya" in self._voices else next(iter(self._voices))
        self._locale = "all"
        self._rate, self._pitch, self._volume, self._rateBoost = 50, 50, 100, False
        self._volumeBoost = False
        self._pauseLength = "default"
        self._smoothSayAll = False
        self._experimentalSayAll = False
        self._polishSentenceStarts = False
        self._voiceVariation = "default"
        self._trebleByVoice = {}
        self._lock = threading.Lock()
        self._control = threading.RLock()
        self._epoch = threading.Event()
        self._stopping = threading.Event()
        self._fallbackPending = threading.Event()
        self._latest_job = 0
        self._jobs = queue.Queue()
        self._useGpu = _runtime.gpu_supported() and _settings.use_gpu()
        self._gpuAdapter = _settings.gpu_adapter()
        self.backendGpuName = ""
        self._backendState = "starting"
        self._trim_leading_silence = config.conf["speech"].get("trimLeadingSilence", True)
        self._player = nvwave.WavePlayer(1, SAMPLE_RATE, 16, outputDevice=config.conf["audio"]["outputDevice"])
        self._startupLock = threading.Lock()
        self._gpuStartupTimer = None
        self._worker = threading.Thread(target=self._run, name="Phonon native speech", daemon=True)
        self._worker.start()

    def initSettings(self):
        saved = config.conf["speech"].get(self.name)
        if saved is not None and saved.get("locale") is None:
            saved["locale"] = "all"
        try:
            super().initSettings()
        except Exception:
            self.terminate()
            raise

    def getConfigSpec(self):
        spec = super().getConfigSpec()
        spec["trebleByVoice"] = 'string(default="{}")'
        return spec

    def saveSettings(self):
        super().saveSettings()
        manager = config.conf
        root = getattr(manager, "rootSection", None)
        profiles = getattr(self, "_settingsProfiles", None)
        levels = json.dumps(self._trebleByVoice, sort_keys=True)
        # Match NVDA's recorded profile stack when it saves after a profile transition.
        if root is not None and profiles is not None and profiles is not root.profiles:
            previous = config.AggregatedSection(manager, (), manager.spec, profiles)
            previous["speech"][self.name]["trebleByVoice"] = levels
            root._cache.clear()
        else:
            manager["speech"][self.name]["trebleByVoice"] = levels

    def loadSettings(self, onlyChanged=False):
        saved = config.conf["speech"][self.name]
        self.locale = saved.get("locale") or "all"
        saved_voice = saved.get("voice")
        levels = _voice_treble(saved.get("trebleByVoice"))
        self._trebleByVoice = levels
        # A ring gesture may have saved a newer level for the selected voice only.
        super().loadSettings(onlyChanged)
        if self._voice != saved_voice:
            # Do not transfer a missing voice's level to its replacement.
            self._trebleByVoice = levels

    def _get_availableVoices(self):
        if self._locale == "all":
            return self._voices
        return OrderedDict((name, info) for name, info in self._voices.items() if info.language == self._locale)

    def _catalogue(self):
        return voice_catalogue(self._models, self._stock_voices)

    def refreshLanguagePacks(self):
        models = language_models(MODEL)
        if models == self._models:
            return
        stock = _stock_catalogue(models)
        if not stock:
            return
        with self._control:
            self._models = models
            self._stock_voices = stock
            self.refreshImportedVoices(fallback=self._bundledVoice())
            self._jobs.put(_REFRESH_FALLBACK_MODELS)

    def setFallbackVoice(self, voice):
        with self._control:
            if self._stopping.is_set() or voice == self._fallbackVoice:
                return
            self._fallbackVoice = voice
            self.cancel()
            self._jobs.put(_REFRESH_FALLBACK_MODELS)

    def setTaggedVoices(self, voices):
        with self._control:
            if not self._stopping.is_set() and self._taggedVoices != voices:
                self._taggedVoices = dict(voices)
                self.cancel()
                self._jobs.put(_REFRESH_FALLBACK_MODELS)

    def _bundledVoice(self):
        return "Freya" if "Freya" in self._stock_voices else next(iter(self._stock_voices))

    def refreshImportedVoices(self, fallback=None):
        voices = self._catalogue()
        if [(v.id, v.displayName, v.language) for v in voices.values()] == [
                (v.id, v.displayName, v.language) for v in self._voices.values()]:
            return
        self.cancel()
        previous = self._voices.get(self._voice)
        self._voices = voices
        edited = voices.get(self._voice)
        if previous and edited and previous.language != edited.language and self._locale == previous.language:
            self._locale = edited.language
        elif self._locale not in self._get_availableLocales():
            self._locale = "all"
        self._set_voice(fallback if fallback and self._voice not in voices else self._voice)
        if self._taggedVoices:
            self._jobs.put(_REFRESH_FALLBACK_MODELS)
        self.invalidateCache()
        self._refreshControls()

    @property
    def backendStatus(self):
        """Cached worker state; safe to read without calling the native engine."""
        return "stopped" if self._stopping.is_set() else self._backendState

    def _get_availableLocales(self):
        from languageHandler import getLanguageDescription
        codes = {voice.language for voice in self._voices.values()}
        labels = {code: ("English Character Voices" if code == "en" else getLanguageDescription(code) or code)
                  for code in codes}
        result = OrderedDict([("all", StringParameterInfo("all", "All languages"))])
        result.update((code, StringParameterInfo(code, label)) for code, label in
                      sorted(labels.items(), key=lambda item: item[1].casefold()))
        return result

    def _get_locale(self):
        return self._locale

    def _set_locale(self, value):
        value = value if value in self._get_availableLocales() else "all"
        if value == self._locale:
            return
        self.cancel()
        self._locale = value
        self.invalidateCache()
        self.voice = self._voice
        import synthDriverHandler
        if synthDriverHandler.getSynth() is self:
            import wx
            wx.CallAfter(self._refreshControls)

    def _refreshControls(self):
        import synthDriverHandler
        if self._stopping.is_set() or synthDriverHandler.getSynth() is not self:
            return
        import gui.settingsDialogs
        import wx
        synthDriverHandler.changeVoice(self, None)
        window = wx.Window.FindFocus()
        while window is not None:
            if isinstance(window, gui.settingsDialogs.VoiceSettingsPanel):
                if not window.IsBeingDeleted() and window.getSettings() is self:
                    voices = list(self.availableVoices.values())
                    # NVDA updates selections but retains its original choices.
                    if [(v.id, v.displayName) for v in window._voices] != [(v.id, v.displayName) for v in voices]:
                        window._voices = voices
                        window.voiceList.SetItems([v.displayName for v in voices])
                    window.updateDriverSettings(changedSetting="locale")
                return
            window = window.GetParent()
        self.saveSettings()

    def _get_voice(self):
        return self._voice

    def _set_voice(self, value):
        voices = self._get_availableVoices()
        self._voice = value if value in voices else next((key for key in voices if key in self._stock_voices), next(iter(voices)))

    def _get_language(self):
        info = self._voices.get(self._voice)
        return info.language if info else "en_GB"

    def _get_rate(self):
        return self._rate

    def _set_rate(self, value):
        self._rate = percent(value)

    def _get_pitch(self):
        return self._pitch

    def _set_pitch(self, value):
        self._pitch = percent(value)

    def _get_volume(self):
        return self._volume

    def _set_volume(self, value):
        self._volume = percent(value)

    def _get_availableTrebles(self):
        return OrderedDict((key, StringParameterInfo(key, label)) for key, label in TREBLE_LEVELS.items())

    def _get_treble(self):
        return self._trebleByVoice.get(self._voice, "0")

    def _set_treble(self, value):
        # Queued speech keeps its own snapshot even if a ring gesture changes the gain.
        levels = self._trebleByVoice.copy()
        if isinstance(value, str) and value in TREBLE_LEVELS and value != "0":
            levels[self._voice] = value
        else:
            levels.pop(self._voice, None)
        self._trebleByVoice = levels

    def _get_volumeBoost(self):
        return self._volumeBoost

    def _set_volumeBoost(self, value):
        if value:
            prepare_volume_boost()
        self._volumeBoost = bool(value)

    def _get_rateBoost(self):
        return self._rateBoost

    def _set_rateBoost(self, value):
        self._rateBoost = bool(value)

    # NVDA builds this property name using setting.id.capitalize().
    def _get_availablePauselengths(self):
        return OrderedDict((mode, StringParameterInfo(mode, label)) for mode, label in PAUSE_LENGTHS.items())

    def _get_pauseLength(self):
        return self._pauseLength

    def _set_pauseLength(self, value):
        self._pauseLength = value if value in PAUSE_LENGTHS else "default"

    def _get_smoothSayAll(self):
        return self._smoothSayAll

    def _set_smoothSayAll(self, value):
        self._smoothSayAll = bool(value)

    def _get_experimentalSayAll(self):
        return self._experimentalSayAll

    def _set_experimentalSayAll(self, value):
        self._experimentalSayAll = bool(value)

    def _get_polishSentenceStarts(self):
        return self._polishSentenceStarts

    def _set_polishSentenceStarts(self, value):
        self._polishSentenceStarts = bool(value)

    def _get_availableVoicevariations(self):
        return OrderedDict((mode, StringParameterInfo(mode, label))
                           for mode, (label, _) in VOICE_VARIATIONS.items())

    def _get_voiceVariation(self):
        return self._voiceVariation

    def _set_voiceVariation(self, value):
        self._voiceVariation = value if value in VOICE_VARIATIONS else "default"

    def _current(self, epoch):
        return not epoch.is_set() and not self._stopping.is_set()

    def speak(self, speechSequence):
        input_help = input_help_context() if WINDOWS else None
        with self._control:
            with self._lock:
                if self._stopping.is_set():
                    return
                voice_language = self._voice_language(self._voice)
                position = portuguese_position_prompt() if WINDOWS and voice_language == "pt" else None
                prepared = events(speechSequence, self._pitch, input_help=input_help, position=position,
                                  voice_language=voice_language)
                self._latest_job += 1
                settings = (self._voice, self._rate, self._pitch, self._volume, self._rateBoost,
                            self._volumeBoost, self._pauseLength, self._voiceVariation, self._trebleByVoice,
                            self._polishSentenceStarts, self._fallbackVoice)
                self._jobs.put((self._epoch, self._latest_job, settings, prepared))

    def cancel(self):
        with self._control:
            with self._lock:
                self._epoch.set()
                self._epoch = threading.Event()
                while True:
                    try:
                        self._jobs.get_nowait()
                        self._jobs.task_done()
                    except queue.Empty:
                        break
            self._player.stop()

    def pause(self, switch):
        self._player.pause(switch)

    def _feed(self, epoch, data=None, callback=None):
        if not self._current(epoch):
            return False
        self._player.feed(data, None if data is not None else 0, onDone=callback)
        if not self._current(epoch):
            self._player.stop()
            return False
        return True

    def _index(self, epoch, index):
        if self._current(epoch):
            synthIndexReached.notify(synth=self, index=index)

    def _done(self, epoch, job):
        with self._lock:
            current = self._current(epoch) and job == self._latest_job
        if current:
            synthDoneSpeaking.notify(synth=self)

    def _render(self, engine_for, primary_model, epoch, job, settings, prepared, fallback=None,
                tagged=None, mappings=None):
        if not self._current(epoch):
            return
        preferred_model = fallback[0] if fallback is not None and fallback[0] != primary_model else None
        (voice, rate, pitch, volume, boost, volume_boost, pause_length, voice_variation,
         levels, polish_starts, _) = settings
        previous_engine = None
        previous_temperature = None
        voice_locale = self._voice_language(voice)
        locale = voice_locale
        mapped = None
        primary_tag = self._voices[voice].language if voice in self._voices else voice_locale
        trim_leading_silence = self._trim_leading_silence
        if fallback is not None:
            def has_mapping(tag):
                return resolve_voice(tag, primary_tag, self._voices, mappings) is not None

            prepared = list(route_fallback(prepared, voice_locale, fallback[2], language,
                                           has_mapping=has_mapping if mappings else None))

        def treble_for(voice_id):
            return Treble(int(levels[voice_id])) if voice_id in levels else None

        def feed_audio(data):
            if not data:
                return self._current(epoch)
            if treble is not None:
                data = treble.process(data)
            return self._feed(epoch, boost_pcm(data) if volume_boost else data)

        for position, (kind, value) in enumerate(prepared):
            partial = kind in ("primaryPart", "fallbackPart")
            if partial:
                kind = kind.removesuffix("Part")
            fallback_part = kind == "fallback" or kind.startswith("fallback-")
            kind = kind.removeprefix("fallback-")
            if not self._current(epoch):
                return
            if kind == "pitch":
                pitch = percent(value)
            elif kind == "language":
                requested = language(value or voice_locale)
                # Keep an explicitly selected dedicated voice, even if the host labels plain text as English.
                if tagged is not None:
                    mapped = resolve_voice(value, primary_tag, self._voices, mappings)
                else:
                    locale = requested if voice_locale in BASE_LANGUAGES else voice_locale
            elif kind == "index":
                self._feed(epoch, callback=lambda index=value: self._index(epoch, index))
            elif kind == "break":
                trim_leading_silence = False
                self._feed(epoch, b"\0\0" * (SAMPLE_RATE * value // 1000))
            elif kind in ("text", "character", "key", "shortcut", "primary", "fallback"):
                target_model, target_voice, target_locale = primary_model, voice, locale
                alternate = None
                if fallback_part:
                    target_model, target_voice, target_locale = fallback
                    if tagged is not None and target_model != primary_model:
                        alternate = fallback
                elif kind == "primary":
                    target_locale = voice_locale
                elif kind in ("text", "character", "key") and mapped is not None:
                    target_locale = language(mapped.language)
                    model = MODEL if target_locale in BASE_LANGUAGES else self._models.get(target_locale)
                    if model == primary_model:
                        target_voice = mapped.id
                    elif model is not None:
                        alternate = (model, mapped.id, target_locale)
                    else:
                        target_locale = voice_locale
                elif locale not in BASE_LANGUAGES and voice_locale in BASE_LANGUAGES:
                    target_model = self._models.get(locale)
                    candidate = next((item for item in self._stock_voices.values() if language(item.language) == locale), None)
                    if target_model is not None and candidate is not None:
                        target_voice = candidate.id
                    else:
                        target_model, target_locale = primary_model, voice_locale
                if alternate is None:
                    try:
                        engine = engine_for(target_model, target_locale, secondary=fallback_part)
                    except (OSError, NativeError):
                        if target_model == primary_model:
                            raise
                        log.warning("Phonon could not open a tagged optional language; using the selected voice.")
                        engine = None
                    if engine is None:
                        target_voice, target_locale = voice, voice_locale
                        engine = engine_for(primary_model, voice_locale)
                if not self._current(epoch):
                    return
                text, prefix, key = value if kind == "shortcut" else (value, "", value)
                prompt = None
                spoken_voice = alternate[1] if alternate else target_voice
                if kind == "character":
                    prompt = short_prompt(key, target_locale, spoken_voice, spelling=True)
                if kind in ("character", "key", "shortcut"):
                    if prompt is None:
                        info = self._voices.get(spoken_voice)
                        prompt = character_prompt(key, target_locale, input_help=kind in ("key", "shortcut"),
                                                  voice_locale=info.language if info else None)
                else:
                    prompt = isolated_arabic_prompt(text, target_locale)
                    if prompt is None and not partial:
                        prompt = short_prompt(text, target_locale, spoken_voice)
                spoken = prefix + prompt if prompt is not None else _prepare_text(
                    text, target_locale, kind, partial=partial)
                join_before = position > 0 and prepared[position - 1][0] == "join"
                join_after = position + 1 < len(prepared) and prepared[position + 1][0] == "join"
                edges = (JoinedSpeechEdges(volume, lead=join_before, tail=join_after)
                         if volume and (join_before or join_after) else None)
                processor = Processor(rate, pitch, volume, boost, trim_leading_silence or bool(edges and join_before))
                trim_leading_silence = False
                pauses = PauseAdjuster(pause_length, volume) if volume and pause_length != "default" else None
                treble = treble_for(alternate[1] if alternate is not None else target_voice)

                def consume(pcm, count):
                    if not self._current(epoch):
                        return False
                    data = processor.process(pcm, count)
                    if pauses is not None:
                        data = pauses.process(data)
                    if edges is not None:
                        data = edges.process(data)
                    return feed_audio(data)

                temperature = _prompt_temperature(voice_variation, spoken, target_locale, spelling=prompt is not None)
                rendered = alternate is not None and tagged.speak(
                    alternate, expand_control_abbreviation(spoken, target_locale), temperature, epoch, consume,
                    allow_gpu=self._backendState == "gpu" and (preferred_model is None or alternate[0] == preferred_model),
                    retain_model=preferred_model)
                if not rendered and self._current(epoch):
                    if alternate is not None:
                        target_voice, target_locale = voice, voice_locale
                        if fallback_part or kind in ("character", "key"):
                            info = self._voices.get(voice)
                            prompt = (character_prompt(key, voice_locale, input_help=kind == "key",
                                                       voice_locale=info.language if info else None)
                                      if kind in ("character", "key") else isolated_arabic_prompt(text, voice_locale))
                        elif not partial:
                            prompt = short_prompt(text, voice_locale, voice)
                        else:
                            prompt = None
                        spoken = prompt if prompt is not None else _prepare_text(
                            text, voice_locale, kind, partial=partial)
                        treble = treble_for(voice)
                        engine = engine_for(primary_model, voice_locale)
                        temperature = _prompt_temperature(voice_variation, spoken, target_locale,
                                                          spelling=prompt is not None)
                    if not self._current(epoch):
                        return
                    if engine is not previous_engine or temperature != previous_temperature:
                        engine.set_temperature(temperature)
                        previous_engine, previous_temperature = engine, temperature
                    speech_locale = target_locale
                    if target_locale == "en" and _imports.is_imported(target_voice):
                        info = self._voices.get(target_voice)
                        if info and info.language == "en_GB":
                            speech_locale = info.language
                    spoken = expand_control_abbreviation(spoken, target_locale)
                    if (polish_starts and volume and speech_locale == "pl" and kind in ("text", "primary")
                            and _onsets.eligible(spoken)):
                        _onsets.speak(engine, spoken, target_voice, speech_locale, epoch, consume)
                    else:
                        for segment in chunks(spoken) if speech_locale == "ko" else (spoken,):
                            if not self._current(epoch):
                                return
                            engine.speak(segment, target_voice, speech_locale, epoch, consume)
                if self._current(epoch):
                    tail = processor.finish()
                    if pauses is not None:
                        tail = pauses.process(tail) + pauses.finish()
                    if edges is not None:
                        tail = edges.process(tail) + edges.finish()
                    if tail:
                        feed_audio(tail)
        self._feed(epoch, callback=lambda: self._done(epoch, job))

    def _voice_language(self, voice):
        info = self._voices.get(voice)
        return language(info.language if info else "en")

    def _fallback_target(self, voice, primary_locale):
        info = self._voices.get(voice)
        if info is None:
            return None
        locale = language(info.language)
        if locale == primary_locale:
            return None
        model = MODEL if locale in BASE_LANGUAGES else self._models.get(locale)
        return (model, voice, locale) if model is not None else None

    def _failure(self):
        if self._fallbackPending.is_set():
            return
        self._fallbackPending.set()
        import wx
        wx.CallAfter(self._useFallback)

    def _useFallback(self):
        import synthDriverHandler
        if self._stopping.is_set() or synthDriverHandler.getSynth() is not self:
            return
        log.warning("Phonon failed; switching to eSpeak NG for continued access.")
        if synthDriverHandler.setSynth("espeak"):
            import ui
            ui.message("Phonon is unavailable. Switched to eSpeak NG.")

    def _cancel_gpu_startup_timer(self):
        if self._gpuStartupTimer is not None:
            self._gpuStartupTimer.cancel()
            self._gpuStartupTimer = None

    def _recover_gpu_startup(self, worker):
        with self._startupLock:
            if self._gpuStartupTimer is None or self._worker is not worker or self._stopping.is_set():
                return
            self._gpuStartupTimer = None
            _runtime.quarantine_gpu_startup(worker)
            log.warning("Phonon Vulkan startup did not finish within %.1f seconds; using CPU until a manual retry or restart.",
                        GPU_STARTUP_TIMEOUT)
            # Retire the stalled worker without touching its thread-owned native handle.
            self._worker = threading.Thread(target=self._run, name="Phonon CPU speech", daemon=True)
            self._worker.start()

    def _run(self):
        worker = threading.current_thread()
        use_gpu = self._useGpu and _runtime.gpu_startup_allowed() and not _runtime.arm_worker()
        owns_player = False
        engines = OrderedDict()
        failed_secondary = set()
        cpu_secondaries = set()
        keep_two = False
        primary = MODEL
        tagged = None

        def open_engine(model, locale, on_gpu_checked=None, *, secondary=False):
            return Engine(model=model, locale=locale if model != MODEL else "en",
                          use_gpu=use_gpu and not secondary, gpu_adapter=self._gpuAdapter,
                          on_gpu_checked=on_gpu_checked)

        def open_alternate(model, locale):
            return open_engine(model, locale, secondary=True)

        def finish_gpu_check():
            # Stop timing before an ordinary Vulkan failure falls back to CPU loading.
            with self._startupLock:
                if self._worker is not worker:
                    return False
                self._cancel_gpu_startup_timer()
                return not self._stopping.is_set()

        def close_model(model):
            engines.pop(model).close()
            cpu_secondaries.discard(model)

        def engine_for(model, locale, *, secondary=False):
            if not secondary and model == primary and use_gpu and model in cpu_secondaries:
                close_model(model)
            if model in engines:
                engines.move_to_end(model)
                engine = engines[model]
                if not secondary and model == primary:
                    self._set_backend_status(engine)
                return engine
            if secondary and model in failed_secondary:
                return None
            limit = 2 if keep_two else 1
            while len(engines) >= limit:
                evict = next((key for key in engines if key != primary), next(iter(engines)))
                close_model(evict)
            started = time.monotonic()
            try:
                # A second model must not need another Vulkan startup on the speech worker.
                engine = open_engine(model, locale, secondary=secondary)
            except (OSError, NativeError):
                if not secondary:
                    raise
                failed_secondary.add(model)
                log.warning("Phonon could not load the fallback model; retaining the selected voice.")
                return None
            engines[model] = engine
            if secondary and use_gpu:
                cpu_secondaries.add(model)
            if not secondary:
                self._report_engine_ready(engine, started)
            return engine

        try:
            try:
                started = time.monotonic()
                with self._startupLock:
                    if self._stopping.is_set():
                        return
                    if use_gpu:
                        self._gpuStartupTimer = threading.Timer(GPU_STARTUP_TIMEOUT, self._recover_gpu_startup,
                                                                args=(worker,))
                        self._gpuStartupTimer.daemon = True
                        self._gpuStartupTimer.start()
                engine = open_engine(MODEL, "en", on_gpu_checked=finish_gpu_check if use_gpu else None)
                engines[MODEL] = engine
            finally:
                # Only the worker that wins startup can consume speech or close its player.
                with self._startupLock:
                    owns_player = self._worker is worker
                    if owns_player:
                        self._cancel_gpu_startup_timer()
            if not owns_player or self._stopping.is_set():
                return
            self._report_engine_ready(engine, started)
            while True:
                job = self._jobs.get()
                try:
                    if job is None:
                        return
                    if job is _REFRESH_FALLBACK_MODELS:
                        if tagged is not None:
                            tagged.clear()
                        locale = self._voice_language(self._voice)
                        primary = self._models.get(locale, MODEL)
                        target = None if self._taggedVoices else self._fallback_target(self._fallbackVoice, locale)
                        retained = {primary, target[0]} if target is not None else {primary}
                        for model in list(engines):
                            if model not in retained:
                                close_model(model)
                        failed_secondary.clear()
                        continue
                    if self._current(job[0]) and not self._fallbackPending.is_set():
                        epoch, index, settings, prepared = job
                        locale = self._voice_language(settings[0])
                        requested_model = self._models.get(locale, MODEL)
                        if requested_model == MODEL and (locale not in BASE_LANGUAGES or settings[0] not in self._voices):
                            settings = (self._bundledVoice(), *settings[1:])
                            locale = self._voice_language(settings[0])
                        mappings = self._taggedVoices
                        fallback = self._fallback_target(settings[-1], locale)
                        # Use the asynchronous cache for the selected fallback on a GPU too,
                        # even without explicit language mappings.
                        use_alternate_worker = bool(mappings or (fallback and use_gpu))
                        if use_alternate_worker and tagged is None:
                            tagged = TaggedEngines(open_alternate, open_accelerated=open_engine)
                        elif tagged is not None and use_alternate_worker and requested_model != primary:
                            tagged.clear()
                        # A cancelled native open may still be freeing the old cache.
                        legacy_ready = not use_alternate_worker and (tagged is None or tagged.drained)
                        if not use_alternate_worker and not legacy_ready:
                            fallback = None
                        primary = requested_model
                        keep_two = fallback is not None and legacy_ready
                        if not keep_two:
                            for model in list(engines):
                                if model != primary:
                                    close_model(model)
                        try:
                            engine_for(requested_model, locale)
                        except (OSError, NativeError):
                            if requested_model == MODEL or requested_model.exists():
                                raise
                            # A pack may be retired after the request was queued.
                            requested_model = MODEL
                            primary = MODEL
                            fallback = None
                            keep_two = False
                            engine_for(MODEL, "en")
                            settings = (self._bundledVoice(), *settings[1:])
                        self._render(engine_for, requested_model, epoch, index, settings, prepared, fallback,
                                     tagged if not legacy_ready else None, mappings)
                finally:
                    self._jobs.task_done()
                if self._jobs.empty():
                    self._player.idle()
        except Exception:
            if owns_player and not self._stopping.is_set():
                self._backendState = "failed"
                log.error("Phonon native speech worker failed.", exc_info=True)
                self._failure()
        finally:
            try:
                if tagged is not None:
                    tagged.close()
                for engine in reversed(engines.values()):
                    engine.close()
            finally:
                if owns_player:
                    self._player.close()

    def _set_backend_status(self, engine):
        self.backendGpuName = engine.gpu_name
        self.backendCpuMode = _runtime.cpu_mode(engine.backend)
        cpu_state = "cpu-fallback" if self._useGpu and not (
            self.backendCpuMode == "x64-on-arm64" and _runtime.arm_worker()
        ) else "cpu"
        self._backendState = {
            "GPU (Vulkan)": "gpu", "CPU": cpu_state, _runtime.ARM_CPU: "cpu",
        }.get(engine.backend, "unknown")

    def _report_engine_ready(self, engine, start):
        self._set_backend_status(engine)
        log.info("Phonon %s engine ready: %d voices; load %.3f s.", engine.backend,
                 len(self._voices), time.monotonic() - start)
        if self.backendGpuName:
            log.info("Phonon graphics adapter: %s", self.backendGpuName)

    def terminate(self):
        with self._startupLock:
            if self._stopping.is_set():
                return
            self._stopping.set()
            self._cancel_gpu_startup_timer()
            worker = self._worker
        self.cancel()
        self._jobs.put(None)
        worker.join(timeout=1)
        if worker.is_alive():
            log.warning("Phonon is still completing its current native calculation; NVDA remains available.")
        super().terminate()
