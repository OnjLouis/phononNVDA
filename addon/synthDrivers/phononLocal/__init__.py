# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline Phonon speech with NVDA playback-timed notifications."""
from collections import OrderedDict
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

from ._audio import PAUSE_LENGTHS, PauseAdjuster, Processor, boost_pcm, percent, prepare_volume_boost
from ._runtime import BASE_LANGUAGES, Engine, MODEL, NativeError, SAMPLE_RATE, WINDOWS, available, import_locales, language, language_models
from ._sequence import events
from . import _imports, _settings
from ._voice_languages import GROUPS, MODEL_GROUPS, normalise


# Temperature scales sampling variation; it does not select a speaking style.
VOICE_VARIATIONS = {
    "less": ("Less", 0.1),
    "default": ("Default", 0.3),
    "more": ("More", 0.7),
}


def stock_voice_files(models=None):
    if models is None:
        models = language_models(MODEL)
    return {normalise(path.stem): path.stem for root in (MODEL, *models.values())
            for path in (root / "voices").glob("*.safetensors")}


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
        DriverSetting("voiceVariation", "Voice variatio&n", availableInSettingsRing=True, defaultVal="default"),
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
        self._stock_voices = self._stockCatalogue(self._models)
        if not self._stock_voices:
            raise RuntimeError("Phonon has no installed catalogue voices.")
        self._voices = self._catalogue()
        self._voice = "Freya" if "Freya" in self._voices else next(iter(self._voices))
        self._locale = "all"
        self._rate, self._pitch, self._volume, self._rateBoost = 50, 50, 100, False
        self._volumeBoost = False
        self._pauseLength = "default"
        self._smoothSayAll = False
        self._voiceVariation = "default"
        self._lock = threading.Lock()
        self._control = threading.RLock()
        self._epoch = threading.Event()
        self._stopping = threading.Event()
        self._fallbackPending = threading.Event()
        self._latest_job = 0
        self._jobs = queue.Queue()
        self._useGpu = WINDOWS and _settings.use_gpu()
        self._gpuAdapter = _settings.gpu_adapter()
        self.backendGpuName = ""
        self._backendState = "starting"
        self._trim_leading_silence = config.conf["speech"].get("trimLeadingSilence", True)
        self._player = nvwave.WavePlayer(1, SAMPLE_RATE, 16, outputDevice=config.conf["audio"]["outputDevice"])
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

    def loadSettings(self, onlyChanged=False):
        self.locale = config.conf["speech"][self.name].get("locale") or "all"
        super().loadSettings(onlyChanged)

    def _get_availableVoices(self):
        if self._locale == "all":
            return self._voices
        return OrderedDict((name, info) for name, info in self._voices.items() if info.language == self._locale)

    def _catalogue(self):
        voices = self._stock_voices.copy()
        try:
            imported = _imports.list_voices(_imports.profile_root())
        except OSError:
            log.warning("Phonon could not read its imported voice catalogue.")
            return voices
        available_locales = import_locales(self._models)
        voices.update((voice.id, VoiceInfo(voice.id, voice.name, language=voice.locale))
                      for voice in imported if voice.locale in available_locales)
        return voices

    @staticmethod
    def _stockCatalogue(models):
        files = stock_voice_files(models)
        groups = {**GROUPS, **{key: names for key, names in MODEL_GROUPS.items() if language(key) in models}}
        return OrderedDict((files[normalise(name)], VoiceInfo(files[normalise(name)], name, language=locale))
                           for locale, names in groups.items() for name in names if normalise(name) in files)

    def refreshLanguagePacks(self):
        models = language_models(MODEL)
        if models == self._models:
            return
        stock = self._stockCatalogue(models)
        if not stock:
            return
        with self._control:
            self._models = models
            self._stock_voices = stock
            self.refreshImportedVoices(fallback=self._bundledVoice())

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
        prepared = events(speechSequence, self._pitch)
        with self._control:
            with self._lock:
                if self._stopping.is_set():
                    return
                self._latest_job += 1
                settings = (self._voice, self._rate, self._pitch, self._volume, self._rateBoost,
                            self._volumeBoost, self._pauseLength, self._voiceVariation)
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

    def _render(self, engine_for, primary_model, epoch, job, settings, prepared):
        if not self._current(epoch):
            return
        voice, rate, pitch, volume, boost, volume_boost, pause_length, voice_variation = settings
        previous_engine = None
        voice_locale = self._voice_language(voice)
        locale = voice_locale
        trim_leading_silence = self._trim_leading_silence

        def feed_audio(data):
            if not data:
                return self._current(epoch)
            return self._feed(epoch, boost_pcm(data) if volume_boost else data)

        for kind, value in prepared:
            if not self._current(epoch):
                return
            if kind == "pitch":
                pitch = percent(value)
            elif kind == "language":
                requested = language(value or voice_locale)
                # Keep an explicitly selected dedicated voice, even if the host labels plain text as English.
                locale = requested if voice_locale in BASE_LANGUAGES else voice_locale
            elif kind == "index":
                self._feed(epoch, callback=lambda index=value: self._index(epoch, index))
            elif kind == "break":
                trim_leading_silence = False
                self._feed(epoch, b"\0\0" * (SAMPLE_RATE * value // 1000))
            elif kind == "text":
                target_model, target_voice, target_locale = primary_model, voice, locale
                if locale not in BASE_LANGUAGES and voice_locale in BASE_LANGUAGES:
                    target_model = self._models.get(locale)
                    candidate = next((item for item in self._stock_voices.values() if language(item.language) == locale), None)
                    if target_model is not None and candidate is not None:
                        target_voice = candidate.id
                    else:
                        target_model, target_locale = primary_model, voice_locale
                try:
                    engine = engine_for(target_model, target_locale)
                except (OSError, NativeError):
                    if target_model == primary_model:
                        raise
                    log.warning("Phonon could not open a tagged optional language; using the selected voice.")
                    target_voice, target_locale = voice, voice_locale
                    engine = engine_for(primary_model, voice_locale)
                if not self._current(epoch):
                    return
                if engine is not previous_engine:
                    engine.set_temperature(VOICE_VARIATIONS[voice_variation][1])
                    previous_engine = engine
                processor = Processor(rate, pitch, volume, boost, trim_leading_silence)
                trim_leading_silence = False
                pauses = PauseAdjuster(pause_length, volume) if volume and pause_length != "default" else None

                def consume(pcm, count):
                    if not self._current(epoch):
                        return False
                    data = processor.process(pcm, count)
                    if pauses is not None:
                        data = pauses.process(data)
                    return feed_audio(data)

                engine.speak(value, target_voice, target_locale, epoch, consume)
                if self._current(epoch):
                    tail = processor.finish()
                    if pauses is not None:
                        tail = pauses.process(tail) + pauses.finish()
                    if tail:
                        feed_audio(tail)
        self._feed(epoch, callback=lambda: self._done(epoch, job))

    def _voice_language(self, voice):
        info = self._voices.get(voice)
        return language(info.language if info else "en")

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

    def _run(self):
        engine = None
        current_model = None

        def engine_for(model, locale):
            nonlocal engine, current_model
            if engine is None or current_model != model:
                if engine is not None:
                    engine.close()
                    engine = None
                engine = self._open_model(model, locale if model != MODEL else "en")
                current_model = model
            return engine

        try:
            engine_for(MODEL, "en")
            while True:
                job = self._jobs.get()
                try:
                    if job is None:
                        return
                    if self._current(job[0]) and not self._fallbackPending.is_set():
                        epoch, index, settings, prepared = job
                        locale = self._voice_language(settings[0])
                        requested_model = self._models.get(locale, MODEL)
                        if requested_model == MODEL and (locale not in BASE_LANGUAGES or settings[0] not in self._voices):
                            settings = (self._bundledVoice(), *settings[1:])
                        try:
                            engine_for(requested_model, locale)
                        except (OSError, NativeError):
                            if requested_model == MODEL or requested_model.exists():
                                raise
                            # A pack may be retired after the request was queued.
                            requested_model = MODEL
                            engine_for(MODEL, "en")
                            settings = (self._bundledVoice(), *settings[1:])
                        self._render(engine_for, requested_model, epoch, index, settings, prepared)
                finally:
                    self._jobs.task_done()
                if self._jobs.empty():
                    self._player.idle()
        except Exception:
            self._backendState = "failed"
            log.error("Phonon native speech worker failed.", exc_info=True)
            self._failure()
        finally:
            if engine is not None:
                engine.close()
            self._player.close()

    def _open_model(self, path, locale):
        start = time.monotonic()
        engine = Engine(model=path, locale=locale, use_gpu=self._useGpu, gpu_adapter=self._gpuAdapter)
        self.backendGpuName = engine.gpu_name
        self._backendState = {"GPU (Vulkan)": "gpu", "CPU": "cpu-fallback" if self._useGpu else "cpu"}.get(engine.backend, "unknown")
        log.info("Phonon %s engine ready: %d voices; load %.3f s.", engine.backend,
                 len(self._voices), time.monotonic() - start)
        if self.backendGpuName:
            log.info("Phonon graphics adapter: %s", self.backendGpuName)
        return engine

    def terminate(self):
        if self._stopping.is_set():
            return
        self._stopping.set()
        self.cancel()
        self._jobs.put(None)
        self._worker.join(timeout=1)
        if self._worker.is_alive():
            log.warning("Phonon is still completing its current native calculation; NVDA remains available.")
        super().terminate()
