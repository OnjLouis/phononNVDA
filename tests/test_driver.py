"""Speech lifecycle regressions with isolated NVDA interfaces and no playback."""
import builtins
import ctypes
import importlib
import math
import os
import struct
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

ADDON = Path(os.environ.get("PHONON_LOCAL_ADDON_ROOT", Path(__file__).resolve().parents[1] / "addon"))
sys.path.insert(0, str(ADDON))


class Base:
    VoiceSetting = RateSetting = RateBoostSetting = PitchSetting = VolumeSetting = staticmethod(lambda: None)

    def __getattr__(self, name):
        method = getattr(type(self), "_get_" + name, None)
        if method:
            return method(self)
        raise AttributeError(name)

    def __setattr__(self, name, value):
        method = getattr(type(self), "_set_" + name, None) if not name.startswith("_") else None
        method(self, value) if method else object.__setattr__(self, name, value)

    def invalidateCache(self): pass
    def terminate(self): pass
    def initSettings(self): pass
    def saveSettings(self): pass
    def loadSettings(self, onlyChanged=False): pass


class Command:
    def __init__(self, value=None, **values):
        self.index = self.state = self.time = self.newValue = value
        self.isDefault = value is None
        self.__dict__.update(values)


class Notice:
    def __init__(self): self.items = []
    def notify(self, **values): self.items.append(values)


class Player:
    def __init__(self, *args, **kwargs):
        self.audio, self.callbacks = [], []
        self.closed, self.paused = False, False
    def feed(self, data, size=None, onDone=None):
        assert not self.closed
        if data: self.audio.append(bytes(data))
        if onDone: self.callbacks.append(onDone)
    def stop(self): self.callbacks.clear()
    def pause(self, value): self.paused = value
    def idle(self): pass
    def close(self): self.closed = True
    def drain(self):
        while self.callbacks: self.callbacks.pop(0)()


class Config(dict):
    spec = {}


def fixture_setting(id, label, **kw):
    return types.SimpleNamespace(id=id, label=label, **kw)


config = types.SimpleNamespace(conf=Config(audio={"outputDevice": "fixture"}, speech={"phononLocal": {"pitch": 50}},
    phononLocalEngine={"useGpu": False}))
input_manager = types.SimpleNamespace(isInputHelpActive=False)
notice, done = Notice(), Notice()
handler = types.SimpleNamespace(SynthDriver=Base, VoiceInfo=lambda id, name, language=None:
    types.SimpleNamespace(id=id, displayName=name, language=language),
    synthIndexReached=notice, synthDoneSpeaking=done, getSynth=lambda: None)
commands = types.ModuleType("speech.commands")
for name in ("IndexCommand", "PitchCommand", "CharacterModeCommand", "BreakCommand", "LangChangeCommand", "EndUtteranceCommand"):
    setattr(commands, name, type(name, (Command,), {}))
sys.modules.update({"config": config, "globalVars": types.SimpleNamespace(appArgs=types.SimpleNamespace(secure=False)),
    "nvwave": types.SimpleNamespace(WavePlayer=Player), "synthDriverHandler": handler,
    "speech": types.ModuleType("speech"), "speech.commands": commands,
    "inputCore": types.SimpleNamespace(manager=input_manager),
    "keyLabels": types.SimpleNamespace(localizedKeyLabels={"shift": "shift", "control": "control"}),
    "characterProcessing": types.SimpleNamespace(processSpeechSymbol=lambda locale, symbol: "plus"),
    "autoSettingsUtils": types.ModuleType("autoSettingsUtils"),
    "autoSettingsUtils.driverSetting": types.SimpleNamespace(
        DriverSetting=fixture_setting, BooleanDriverSetting=fixture_setting),
    "autoSettingsUtils.utils": types.SimpleNamespace(StringParameterInfo=lambda id, name: types.SimpleNamespace(id=id, displayName=name)),
    "languageHandler": types.SimpleNamespace(getLanguageDescription=lambda code: code),
    "logHandler": types.SimpleNamespace(log=types.SimpleNamespace(**{name: lambda *a, **k: None for name in ("info", "error", "warning", "debug", "debugWarning")}))})
driver_module = importlib.import_module("synthDrivers.phononLocal")
sys.modules["speech"].getCurrentLanguage = lambda: "en_GB"


class AudioRateTests(unittest.TestCase):
    def test_join_trims_only_padding_and_keeps_quiet_speech(self):
        audio = importlib.import_module("synthDrivers.phononLocal._audio")
        padding = bytes(2400 * 2)
        quiet_speech = struct.pack("<h", 140) * 2400
        loud = struct.pack("<h", 3000) * 2400
        for lead, tail, source, target in (
            (True, False, padding + quiet_speech + loud, bytes(1440 * 2) + quiet_speech + loud),
            (False, True, loud + padding + quiet_speech + padding, loud + padding + quiet_speech + bytes(1440 * 2)),
            (True, False, padding, padding),
            (False, True, padding, padding),
        ):
            with self.subTest(lead=lead, tail=tail, target=len(target)):
                edges = audio.JoinedSpeechEdges(100, lead=lead, tail=tail)
                out = [edges.process(source[i:i + 254]) for i in range(0, len(source), 254)]
                self.assertEqual(b"".join(out) + edges.finish(), target)

    def test_treble_shelf_response_and_chunk_boundaries(self):
        for db in (3, 6):
            for hz, gain in ((300, 0), (3500, db / 2), (9000, db)):
                tone = [round(3000 * math.sin(2 * math.pi * hz * i / driver_module.SAMPLE_RATE))
                        for i in range(2400)]
                pcm = struct.pack("<2400h", *tone)
                expected = driver_module.Treble(db).process(pcm)
                filt = driver_module.Treble(db)
                chunks = [filt.process(pcm[i:i + 74]) for i in range(0, len(pcm), 74)]
                self.assertEqual(b"".join(chunks), expected)
                output = struct.unpack("<2400h", expected)
                ratio = sum(x * x for x in output[240:]) / sum(x * x for x in tone[240:])
                self.assertAlmostEqual(10 * math.log10(ratio), gain, delta=0.05)

    def test_treble_preserves_silence_and_limits_peaks(self):
        filt = driver_module.Treble(6)
        self.assertEqual(filt.process(b""), b"")
        self.assertEqual(filt.process(bytes(960)), bytes(960))
        peaks = struct.pack("<hh", -32768, 32767) * 100
        out = struct.unpack("<200h", filt.process(peaks))
        self.assertLessEqual(max(map(abs, out)), 32000)
        self.assertTrue(all(x < 0 < y for x, y in zip(out[::2], out[1::2])))

    def test_volume_boost_is_bounded_monotonic_and_preserves_mute(self):
        audio = importlib.import_module("synthDrivers.phononLocal._audio")
        inputs = tuple(range(-32768, 32768))
        pcm = struct.pack("<65536h", *inputs)
        result = struct.unpack("<65536h", audio.boost_pcm(pcm))
        self.assertEqual(result[32768], 0)
        self.assertEqual(result[32768 + 10000], 15000)
        self.assertEqual(result[32768 - 10000], -15000)
        self.assertTrue(all(a <= b for a, b in zip(result, result[1:])))
        self.assertLessEqual(max(map(abs, result)), 29204)
        self.assertTrue(all(abs(y) <= abs(x) * 1.5 for x, y in zip(inputs, result)))
        self.assertEqual(audio.boost_pcm(b""), b"")
        split = 1920 * 2
        self.assertEqual(audio.boost_pcm(pcm[:split]) + audio.boost_pcm(pcm[split:]),
                         audio.boost_pcm(pcm))

    def test_only_matching_decoder_click_is_suppressed(self):
        audio = importlib.import_module("synthDrivers.phononLocal._audio")
        decoder = (ctypes.c_float * 1920)()
        for index, value in (
            (0, -35), (2, -66), (4, -170), (10, -244), (21, -192), (32, 70),
            (49, 66), (64, 84), (80, 2), (110, -16),
        ):
            decoder[index] = value / 32767
        unknown = (ctypes.c_float * 1920)()
        click = struct.pack("<h", 100) * 60
        quiet = bytes(2 * 120)
        consonant = struct.pack("<h", 90) * 70
        normal = click + quiet + consonant
        loud = struct.pack("<h", 900) + normal
        short = click + quiet[:8]
        for enabled, raw, packets, expected in (
            (True, decoder, [normal, normal], [bytes(len(click)) + quiet + consonant, normal]),
            (True, decoder, [b"", normal], [b"", bytes(len(click)) + quiet + consonant]),
            (True, decoder, [short, normal], [short, normal]),
            (True, decoder, [loud, normal], [loud, normal]),
            (True, unknown, [normal], [normal]),
            (False, decoder, [normal], [normal]),
        ):
            stream = types.SimpleNamespace(writeFloat=lambda *_: None, readShort=iter(packets).__next__)
            sonic = types.SimpleNamespace(initialize=lambda: None, SonicStream=lambda *_: stream)
            with patch.dict(sys.modules, {"synthDrivers._sonic": sonic}):
                processor = audio.Processor(100, 50, 100, False, enabled)
                self.assertEqual([processor.process(raw, len(raw)) for _ in packets], expected)

    def test_normal_rate_has_more_headroom_without_changing_boost(self):
        audio = importlib.import_module("synthDrivers.phononLocal._audio")
        stream = types.SimpleNamespace()
        sonic = types.SimpleNamespace(initialize=lambda: None, SonicStream=lambda *_: stream)
        with patch.dict(sys.modules, {"synthDrivers._sonic": sonic}):
            for rate, boost, speed in (
                (0, False, 0.5), (50, False, 1), (75, False, 3 ** 0.5), (100, False, 3),
                (25, True, 2 ** 0.5), (50, True, 2), (100, True, 4),
            ):
                audio.Processor(rate, 50, 100, boost)
                self.assertAlmostEqual(stream.speed, speed, msg=(rate, boost))
                self.assertEqual((stream.pitch, stream.volume), (1, 1))

    def test_pause_adjustment_is_streamed_and_keeps_speech(self):
        audio = importlib.import_module("synthDrivers.phononLocal._audio")
        frame = audio.SAMPLE_RATE // 200
        speech = struct.pack("<h", 1200) * frame
        quiet = bytes(2 * frame)
        leading = quiet * 32
        short = quiet * 8
        long = quiet * 60
        pcm = leading + speech + short + speech + long + speech
        expected = {
            "shorter": leading + speech + short + speech + quiet * 24 + speech,
            "longer": leading + speech + short + speech + quiet * 76 + speech,
        }
        for mode, want in expected.items():
            adjust = audio.PauseAdjuster(mode, 100)
            outputs = [adjust.process(pcm[i:i + 318]) for i in range(0, len(pcm), 318)]
            self.assertEqual(b"".join(outputs) + adjust.finish(), want, mode)

    def test_shorter_preserves_edges_and_longer_does_not_pad_an_all_quiet_request(self):
        audio = importlib.import_module("synthDrivers.phononLocal._audio")
        frame = audio.SAMPLE_RATE // 200
        speech = struct.pack("<h", 1200) * frame
        pause = b"".join(struct.pack("<h", n) * frame for n in range(60))
        adjust = audio.PauseAdjuster("shorter", 100)
        self.assertEqual(adjust.process(speech + pause) + adjust.finish(),
                         speech + pause[:2 * frame * 19] + pause[-2 * frame * 5:])
        adjust = audio.PauseAdjuster("longer", 100)
        self.assertEqual(adjust.process(pause) + adjust.finish(), pause)


class PolishOnsetTests(unittest.TestCase):
    phrase = "Jutro po południu wyjrzy słońce."

    def test_only_complete_sentences_with_room_for_context(self):
        onsets = driver_module._onsets
        self.assertTrue(onsets.eligible(self.phrase))
        for text in ("", "40", "40.", "OK", "j", "Jutro rano.", "Jutro po południu wyjrzy słońce",
                     "0 1 2 3 4 5 6 7 8 9 10.", "A " * 2047 + "B."):
            self.assertFalse(onsets.eligible(text), text[:20])

    def test_stream_keeps_the_quiet_onset_across_native_block_sizes(self):
        onsets = driver_module._onsets
        context = [0.25] * 12000 + [0.0] * 9600
        quiet = [0.001] * 720
        speech = quiet + [0.125] * 17000
        for step in (131, 1920, 24000, 48000):
            output = []

            def receive(pcm, count):
                output.extend(pcm[:count])
                return True

            gate = onsets._Start(receive)
            samples = context + speech
            for i in range(0, len(samples), step):
                part = samples[i:i + step]
                block = (ctypes.c_float * len(part))(*part)
                self.assertTrue(gate(block, len(part)))
                if i + len(part) <= len(context):
                    self.assertFalse(output)
            self.assertTrue(gate.started)
            self.assertEqual(len(output), 2880 + 17000)
            self.assertEqual(output[:2160], [0.0] * 2160)
            self.assertAlmostEqual(output[2160], 0.001)
            self.assertEqual(output[2880:], [0.125] * 17000)

    def test_allow_a_long_pause_but_never_search_beyond_the_limit(self):
        for onset_ms, expected in ((1310, True), (1350, True), (1355, False)):
            output = []
            gate = driver_module._onsets._Start(lambda p, n: output.append(n) or True)
            samples = [0.25] * 12000 + [0.0] * ((onset_ms - 500) * 24) + [0.125] * 120
            block = (ctypes.c_float * len(samples))(*samples)
            self.assertEqual(gate(block, len(samples)), expected)
            self.assertEqual(output, [2880 + 120] if expected else [])

    def test_ambiguous_audio_retries_only_the_original(self):
        for samples in ([], [0.0] * 30000, [0.15] * 32000,
                        [0.2] * 4000 + [0.0] * 15000 + [0.12] * 4000,
                        [0.15] * 12000 + [0.0] * 2000 + [0.1] * 18000):
            calls, output = [], []

            def render(text, voice, locale, cancel, sink):
                calls.append(text)
                part = [0.125] if text == self.phrase else samples
                sink((ctypes.c_float * len(part))(*part), len(part))

            engine = types.SimpleNamespace(speak=render)
            driver_module._onsets.speak(engine, self.phrase, "test", "pl", threading.Event(),
                                        lambda p, n: output.extend(p[:n]))
            self.assertEqual(calls, ["Uwaga. " + self.phrase, self.phrase])
            self.assertEqual(output, [0.125])

    def test_native_error_before_output_retries_the_original_once(self):
        calls = []

        def render(text, voice, locale, cancel, sink):
            calls.append(text)
            if text != self.phrase:
                raise driver_module.NativeError("Błąd przed pierwszym blokiem")
            return sink((ctypes.c_float * 1)(0.125), 1)

        engine = types.SimpleNamespace(speak=render)
        output = []
        driver_module._onsets.speak(engine, self.phrase, "test", "pl", threading.Event(),
                                    lambda p, n: output.extend(p[:n]))
        self.assertEqual(calls, ["Uwaga. " + self.phrase, self.phrase])
        self.assertEqual(output, [0.125])

    def test_native_error_after_output_is_not_replayed(self):
        calls = []

        def render(text, voice, locale, cancel, sink):
            calls.append(text)
            part = [0.25] * 12000 + [0.0] * 9600 + [0.15] * 120
            sink((ctypes.c_float * len(part))(*part), len(part))
            raise driver_module.NativeError("Błąd po rozpoczęciu mowy")

        engine = types.SimpleNamespace(speak=render)
        with self.assertRaises(driver_module.NativeError):
            driver_module._onsets.speak(engine, self.phrase, "test", "pl", threading.Event(), lambda p, n: True)
        self.assertEqual(calls, ["Uwaga. " + self.phrase])

    def test_cancellation_and_rejected_output_never_replay(self):
        for abort in (True, False):
            calls = []

            def render(text, voice, locale, cancel, sink):
                calls.append(text)
                if abort:
                    cancel.set()
                    return
                part = [0.25] * 12000 + [0.0] * 9600 + [0.15] * 120
                self.assertFalse(sink((ctypes.c_float * len(part))(*part), len(part)))

            engine = types.SimpleNamespace(speak=render)
            driver_module._onsets.speak(engine, self.phrase, "test", "pl", threading.Event(), lambda p, n: False)
            self.assertEqual(calls, ["Uwaga. " + self.phrase])


class FakeEngine:
    calls = []
    temperatures = []
    started = threading.Event()
    closed = []
    models = []

    def __init__(self, use_gpu=False, gpu_adapter="", model=None, locale="en", *, on_gpu_checked=None):
        self.owner = threading.get_ident()
        self.models.append((model, locale))
        self.backend = 'GPU (Vulkan)' if use_gpu else 'CPU'
        self.gpu_name = 'Fixture GPU' if use_gpu else ''

    def set_temperature(self, temperature):
        assert self.owner == threading.get_ident()
        self.temperatures.append(temperature)
    def speak(self, text, voice, locale, cancel, sink):
        self.calls.append((text, voice, locale))
        if text == "block":
            self.started.set()
            cancel.wait(2)
        sink(None, 8)
    def close(self):
        assert self.owner == threading.get_ident()
        self.closed.append(self.owner)


class Processor:
    trim_args = []
    def __init__(self, *args): self.trim_args.append(args[4:])
    def process(self, pcm, count): return b"\1\0" * count
    def finish(self): return b""


class VoiceChoice:
    def __init__(self, voices):
        self.items = [voice.displayName for voice in voices]
        self.selection = 0
        self.refreshes = 0

    def SetItems(self, items):
        self.items = list(items)
        self.refreshes += 1

    def SetSelection(self, index):
        self.selection = index


class VoicePanel:
    def __init__(self, driver):
        self.driver = driver
        self._voices = list(driver.availableVoices.values())
        self.voiceList = VoiceChoice(self._voices)
        self.deleted = False

    def getSettings(self): return self.driver
    def IsBeingDeleted(self): return self.deleted
    def GetParent(self): return None

    def updateDriverSettings(self, changedSetting=None):
        # NVDA updates the selection from this cache, not availableVoices.
        ids = [voice.id for voice in self._voices]
        if self.driver.voice in ids:
            self.voiceList.SetSelection(ids.index(self.driver.voice))


def wait_for(predicate):
    end = time.monotonic() + 3
    while not predicate():
        if time.monotonic() > end: raise AssertionError("Fixture worker timed out")
        time.sleep(0.002)


class DriverTests(unittest.TestCase):
    def test_marked_arabic_and_korean_emoji(self):
        for language, expected in [
            ("ar", "وجه بابتسامة عريضة"),
            ("fi", "leveä hymy"),
            ("hi", "दाँत दिखाता चेहरा"),
            ("it", "faccina con un gran sorriso"),
            ("ja", "にっこり笑う"),
            ("ko", "활짝 웃는 얼굴"),
            ("nl", "grijnzend gezicht"),
            ("no", "glisefjes"),
            ("pl", "szeroko uśmiechnięta twarz"),
            ("sv", "ansikte med stort leende"),
        ]:
            with self.subTest(language=language):
                self.assertEqual(driver_module._prepare_text("😀", language, "text", partial=False), expected)
                self.assertEqual(driver_module._prepare_text("A😀B", language, "text", partial=False), "A " + expected + " B")
                self.assertEqual(driver_module._prepare_text("1 # *", language, "text", partial=False), "1 # *")
        self.assertEqual(driver_module._prepare_text("1️⃣", "ja", "text", partial=False), "囲み数字: 1")
        self.assertEqual(driver_module._prepare_text("👩‍💻", "ar", "text", partial=False), "عالِمة تكنولوجيا")
        from synthDrivers.phononLocal._sequence import isolated_arabic_prompt, character_prompt, events
        for glyph, name in [["بَ","بَاء فَتْحَة!"],["بِ","بَاء كَسْرَة!"],["بُ","بَاء ضَمَّة!"],["بّ","بَاء شَدَّة!"],["بٌ","بَاء تَنْوِين الضَّمّ!"],["بْ","بَاء سُكُون!"],["بًّ","بَاء شَدَّة تَنْوِين الفَتْح!"],["بِّ","بَاء شَدَّة كَسْرَة!"],["ٍ","تَنْوِين الكَسْر!"],["ر","رَاء!"]]:
            self.assertEqual(isolated_arabic_prompt(glyph, "ar"), name)
            self.assertEqual(character_prompt(glyph, "ar"), name)
            self.assertIsNone(isolated_arabic_prompt(glyph, "en"))
        self.assertIsNone(isolated_arabic_prompt("كَتَبَ", "ar"))
        self.assertEqual(events([commands.CharacterModeCommand(True), "بَ بِ بُ بّ بٌ"], 50),
                         [("character", x) for x in "بَ بِ بُ بّ بٌ".split()])
        self.assertEqual(driver_module._prepare_text("안녕😀오늘", "ko", "text", partial=False),
                         "안녕 활짝 웃는 얼굴 오늘")
        self.assertEqual(driver_module._prepare_text("👩🏽‍💻 🇰🇷", "ko", "text", partial=False),
                         "여자 기술 전문가: 갈색 피부 깃발: 대한민국")
        self.assertEqual(driver_module._prepare_text("😀", "en", "text", partial=False), "😀")

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        # Installed language packs must not override the synthetic models in this fixture.
        profile = patch.dict(os.environ, LOCALAPPDATA=str(root), XDG_DATA_HOME=str(root))
        profile.start()
        self.addCleanup(profile.stop)
        (root / "voices").mkdir()
        for name in ("Freya", "Pippa", "Zoey", "Juniper", "Nele", "Noa", "Rafaela"):
            (root / "voices" / (name + ".safetensors")).touch()
        for name, value in (("MODEL", root), ("available", lambda: True), ("Engine", FakeEngine), ("Processor", Processor)):
            patched = patch.object(driver_module, name, value)
            patched.start(); self.addCleanup(patched.stop)
        FakeEngine.calls, FakeEngine.closed = [], []
        FakeEngine.temperatures = []
        FakeEngine.models = []
        Processor.trim_args.clear()
        FakeEngine.started.clear()
        notice.items.clear(); done.items.clear()
        self.driver = driver_module.SynthDriver()
        self.addCleanup(self.driver.terminate)

    def test_driver_uses_only_fixture_language_packs(self):
        from synthDrivers.phononLocal._language_packs import model_root
        self.assertTrue(model_root().is_relative_to(self.folder.name))

    def test_new_english_factory_voices_keep_existing_regional_filters(self):
        uk = ("Reuben", "Tilly")
        us = ("Sterling", "Marlowe", "Brooklyn")
        for name in (*uk, *us):
            (Path(self.folder.name) / "voices" / (name + ".safetensors")).touch()
        with patch.object(driver_module, "language_models", return_value={}):
            fresh = driver_module.SynthDriver()
        try:
            for locale, included, excluded, existing in (
                ("en_GB", uk, us, "Freya"), ("en_US", us, uk, "Zoey"),
            ):
                fresh.locale = locale
                self.assertIn(existing, fresh.availableVoices)
                for name in included:
                    self.assertEqual(fresh.availableVoices[name].language, locale)
                self.assertTrue(set(excluded).isdisjoint(fresh.availableVoices))
        finally:
            fresh.terminate()

    def test_notification_waits_for_playback(self):
        self.driver.speak(["hello", commands.IndexCommand(2)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.assertFalse(notice.items or done.items)
        self.driver._player.drain()
        self.assertEqual(notice.items[0]["index"], 2)
        self.assertEqual(len(done.items), 1)

    def _select_polish_voice(self):
        polish = Path(self.folder.name) / "models" / "pl"
        (polish / "voices").mkdir(parents=True)
        for name in ("voices/Karolina.safetensors", "config.json", "tokenizer.json", "model.safetensors"):
            (polish / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Karolina"

    def test_polish_desktop_position_after_date(self):
        self._select_polish_voice()
        label = "Kopia dodatków 2026-11-14"
        count = "trzy z sześćdziesiąt trzy"
        for items in (
            [label + "  ", "3 z 63  "],
            [label + " 3 z 63"],
            [label + ", 3 z 63"],
            [label + ",", "3 z 63"],
            [label, ",", "3 z 63"],
            [label, "3", "z", "63"],
            [label, "3\u00a0z\u00a063", "  "],
        ):
            with self.subTest(items=items):
                FakeEngine.calls.clear()
                notice.items.clear()
                self.driver.speak([*items, commands.IndexCommand(8)])
                wait_for(lambda: len(self.driver._player.callbacks) == 2)
                self.driver._player.drain()
                self.assertEqual(FakeEngine.calls, [(f"{label}, {count}", "Karolina", "pl")])
                self.assertEqual([item["index"] for item in notice.items], [8])

        FakeEngine.calls.clear()
        notice.items.clear()
        self.driver.speak([label, commands.IndexCommand(7), "3 z 63", commands.IndexCommand(8)])
        wait_for(lambda: len(self.driver._player.callbacks) == 3)
        self.driver._player.drain()
        self.assertEqual(FakeEngine.calls, [(label, "Karolina", "pl"), (count, "Karolina", "pl")])
        self.assertEqual([item["index"] for item in notice.items], [7, 8])

    def test_polish_desktop_positions_are_separate_from_prose(self):
        self._select_polish_voice()
        for items, expected in (
            (["Kosz  ", "31 z 63  "], "Kosz, trzydzieści jeden z-sześćdziesiąt trzy"),
            (["Kosz  ", "3 z 63  "], "Kosz, trzy z sześćdziesiąt trzy"),
            (["Kosz", "3 z 61"], "Kosz, trzy z sześćdziesiąt jeden"),
            (["Kosz", "3 z 69"], "Kosz, trzy z sześćdziesiąt dziewięć"),
            (["Kosz", "3 z 60"], "Kosz, trzy z-sześćdziesiąt"),
            (["Kosz", "3 z 16"], "Kosz, trzy z-szesnaście"),
            (["Komputer", "1 z 63"], "Komputer, jeden z-sześćdziesiąt trzy"),
            (["Folder \U0001F600", "3 z 63"], "Folder szeroko uśmiechnięta twarz, trzy z sześćdziesiąt trzy"),
            (["Phonon 2.0.17", "1 z 2"], "Phonon 2.0.17, jeden z dwa"),
            (["Kosz", "23 z 63"], "Kosz, dwadzieścia trzy z-sześćdziesiąt trzy"),
            (["3 z 63"], "trzy z-sześćdziesiąt trzy"),
            (["Wybrano", "3 z 63"], "Wybrano trzy z sześćdziesięciu trzech"),
            (["Kalkulator", "skrót", "40 z 63"], "Kalkulator skrót, czterdzieści z-sześćdziesiąt trzy"),
            (["Folder 2", "12 z 63"], "Folder dwa, dwanaście z-sześćdziesiąt trzy"),
            (["Windows 11  ", "skrót  ", "22 z 63  "], "Windows jedenaście skrót, dwadzieścia dwa z-sześćdziesiąt trzy"),
            (["REAPER x64", "skrót", "3 z 63"], "REAPER iks sześćdziesiąt cztery skrót, trzy z sześćdziesiąt trzy"),
            (["Program 2.0.16", "3 z 63"], "Program 2.0.16, trzy z sześćdziesiąt trzy"),
            (["Przeczytałem", "2 z 3"], "Przeczytałem dwa z trzech"),
            (["Kupiłem 2 z 6"], "Kupiłem 2 z 6"),
            (["Kupiłem", "2 z 6."], "Kupiłem 2 z 6."),
            (["Kosz", "7 z 6"], "Kosz 7 z 6"),
            (["Kosz", "01 z 63"], "Kosz 01 z 63"),
            (["Rok", "12 z 2026"], "Rok 12 z 2026"),
            (["Pulpit", "lista", "z 63 elementami"], "Pulpit lista z sześćdziesięcioma trzema elementami"),
            (["Kupiłem", "2 z 3", "produktów"], "Kupiłem 2 z 3 produktów"),
            (["Wydano 2026-11-14 3 z 63."], "Wydano 2026-11-14 3 z 63."),
            (["Kopia 2026-02-29 3 z 63"], "Kopia 2026-02-29 3 z 63"),
            (["Kopia 2026-11-14 65 z 63"], "Kopia 2026-11-14 65 z 63"),
            (["Kopia 2026-11-14 3 z 2026"], "Kopia 2026-11-14 3 z 2026"),
            (["Kopia 2026-11-14", "3 z 63", "bajty"], "Kopia 2026-11-14 3 z 63 bajty"),
            ([commands.LangChangeCommand(lang="en_GB"), "Copy 2026-11-14", "3 z 63"], "Copy 2026-11-14 3 z 63"),
            ([commands.LangChangeCommand(lang="en_GB"), "Kosz", "31 z 63"], "Kosz 31 z 63"),
        ):
            with self.subTest(items=items):
                FakeEngine.calls.clear()
                notice.items.clear()
                self.driver.speak([*items, commands.IndexCommand(17)])
                wait_for(lambda: len(self.driver._player.callbacks) == 2)
                self.driver._player.drain()
                self.assertEqual(FakeEngine.calls, [(expected, "Karolina", "pl")])
                self.assertEqual([item["index"] for item in notice.items], [17])

        FakeEngine.calls.clear()
        notice.items.clear()
        self.driver.speak(["Folder 2", commands.IndexCommand(7), "12 z 63", commands.IndexCommand(8)])
        wait_for(lambda: len(self.driver._player.callbacks) == 3)
        self.driver._player.drain()
        self.assertEqual([call[0] for call in FakeEngine.calls], ["Folder 2", "dwanaście z-sześćdziesiąt trzy"])
        self.assertEqual([item["index"] for item in notice.items], [7, 8])

    def test_polish_desktop_counter_does_not_change_other_voices(self):
        self.driver.voice = "Freya"
        self.driver.speak(["Folder 2", "12 z 63", commands.IndexCommand(2)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.driver._player.drain()
        self.assertEqual([call[0] for call in FakeEngine.calls], ["Folder 2 12 z 63"])

    def test_portuguese_desktop_count_is_a_separate_request_before_the_index(self):
        self.driver.voice = "Rafaela"
        with patch.object(sys.modules["languageHandler"], "getLanguage", return_value="pt_PT", create=True), \
             patch.object(builtins, "_", lambda text: text.replace(" of ", " de "), create=True):
            self.driver.speak(["Thunderbird", "27 de 39", commands.IndexCommand(7)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.assertEqual(FakeEngine.calls, [("Thunderbird", "Rafaela", "pt"), ("27 de 39", "Rafaela", "pt")])
        self.assertFalse(notice.items)
        self.driver._player.drain()
        self.assertEqual([item["index"] for item in notice.items], [7])

    def test_portuguese_count_split_respects_prose_voice_ui_and_language_tags(self):
        for ui, voice, sequence, expected in (
            ("pt_BR", "Rafaela", ["Leia", "2 de 3 capitulos"], "Leia 2 de 3 capitulos"),
            ("pt_PT", "Rafaela", ["Thunderbird 27 de 39"], "Thunderbird 27 de 39"),
            ("pt_PT", "Rafaela", ["27 de 39"], "27 de 39"),
            ("en_GB", "Rafaela", ["Thunderbird", "27 de 39"], "Thunderbird 27 de 39"),
            ("pt_PT", "Freya", ["Thunderbird", "27 de 39"], "Thunderbird 27 de 39"),
            ("pt_PT", "Rafaela", [commands.LangChangeCommand(lang="en_GB"), "Thunderbird", "27 de 39"],
             "Thunderbird 27 de 39"),
        ):
            with self.subTest(ui=ui, voice=voice, sequence=sequence), \
                 patch.object(sys.modules["languageHandler"], "getLanguage", return_value=ui, create=True), \
                 patch.object(builtins, "_", lambda text: text.replace(" of ", " de "), create=True):
                FakeEngine.calls.clear()
                self.driver.voice = voice
                self.driver.speak(sequence)
                wait_for(lambda: bool(self.driver._player.callbacks))
                self.driver._player.drain()
                self.assertEqual([call[0] for call in FakeEngine.calls], [expected])

    def test_cancelling_a_portuguese_title_drops_its_position_and_index(self):
        self.driver.voice = "Rafaela"
        with patch.object(sys.modules["languageHandler"], "getLanguage", return_value="pt_PT", create=True), \
             patch.object(builtins, "_", lambda text: text.replace(" of ", " de "), create=True):
            self.driver.speak(["block", "27 de 39", commands.IndexCommand(1)])
            self.assertTrue(FakeEngine.started.wait(2))
            self.driver.cancel()
            self.driver.speak(["next", "28 de 39", commands.IndexCommand(2)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.driver._player.drain()
        self.assertEqual([call[0] for call in FakeEngine.calls], ["block", "next", "28 de 39"])
        self.assertEqual([item["index"] for item in notice.items], [2])

    def test_portuguese_large_position_counts_use_number_words(self):
        self.driver.voice = "Rafaela"
        cases = (
            (["Thunderbird", "10 de 495"], ["Thunderbird", "10 de quatrocentos e noventa e cinco"]),
            (["testing_documents.txt", "10 de 595"], ["testing_documents.txt", "10 de quinhentos e noventa e cinco"]),
            (["Dropbox", "100 de 1505"], ["Dropbox", "cem de mil quinhentos e cinco"]),
            (["Dropbox", "16 de 116"], ["Dropbox", "16 de cento e dezasseis"]),
            (["10 de 595"], ["10 de quinhentos e noventa e cinco"]),
            (["Leio 10 de 595 registos."], ["Leio 10 de 595 registos."]),
            (["Dropbox", "3 de 7"], ["Dropbox", "3 de 7"]),
        )
        with patch.object(sys.modules["languageHandler"], "getLanguage", return_value="pt_PT", create=True), \
             patch.object(builtins, "_", lambda text: text.replace(" of ", " de "), create=True):
            for chunks, expected in cases:
                with self.subTest(chunks=chunks):
                    FakeEngine.calls.clear()
                    self.driver.speak([*chunks, commands.IndexCommand(17)])
                    wait_for(lambda: len(self.driver._player.callbacks) == 2)
                    self.driver._player.drain()
                    self.assertEqual([call[0] for call in FakeEngine.calls], expected)

    def test_treble_ring_is_neutral_by_default_and_remembers_each_voice(self):
        setting = next(s for s in self.driver.supportedSettings if s and s.id == "treble")
        self.assertTrue(setting.availableInSettingsRing)
        choices = getattr(self.driver, f"available{setting.id.capitalize()}s")
        self.assertEqual([s.displayName for s in choices.values()], ["0 dB", "+3 dB", "+6 dB"])
        self.assertEqual(self.driver.treble, "0")
        self.driver.treble = "6"
        self.driver.voice = "Pippa"
        self.assertEqual(self.driver.treble, "0")
        self.driver.treble = "3"
        with patch.dict(config.conf["speech"], {"phononLocal": {"voice": "Pippa"}}):
            self.driver.saveSettings()
            self.driver.treble = "0"
            self.driver.loadSettings()
            self.assertEqual(self.driver.treble, "3")
            self.driver.voice = "Freya"
            self.assertEqual(self.driver.treble, "6")
            self.driver.treble = "invalid"
            self.assertEqual(self.driver.treble, "0")

    def test_treble_ignores_invalid_saved_levels(self):
        for raw in ("{", "[]", None, '{"Freya": "0", "Zoey": "24", "Pippa": []}'):
            self.assertEqual(driver_module._voice_treble(raw), {})

    def test_treble_saves_to_the_profile_the_driver_loaded(self):
        old_stack = []
        old = {"speech": {"phononLocal": {}}}
        active = Config(speech={"phononLocal": {}})
        active.rootSection = types.SimpleNamespace(profiles=[], _cache={"old": True})
        active.spec = {}
        self.driver._settingsProfiles = old_stack
        self.driver.treble = "6"

        def section(manager, path, spec, profiles):
            self.assertIs(manager, active)
            self.assertIs(profiles, old_stack)
            return old

        with patch.object(config, "conf", active), patch.object(config, "AggregatedSection", section, create=True):
            self.driver.saveSettings()
        self.assertEqual(driver_module._voice_treble(old["speech"]["phononLocal"]["trebleByVoice"]), {"Freya": "6"})
        self.assertNotIn("trebleByVoice", active["speech"]["phononLocal"])
        self.assertFalse(active.rootSection._cache)

    def test_treble_ring_override_does_not_transfer_from_a_missing_voice(self):
        def load(driver, onlyChanged):
            driver.voice = saved["voice"]
            driver.treble = saved["treble"]

        saved = {"voice": "Freya", "treble": "6", "trebleByVoice": '{"Freya":"3"}'}
        with patch.dict(config.conf["speech"], {"phononLocal": saved}), patch.object(Base, "loadSettings", load):
            self.driver.loadSettings()
            self.assertEqual(self.driver.treble, "6")
            saved["voice"] = "missing"
            self.driver.loadSettings()
            self.assertNotEqual(self.driver.voice, "missing")
            self.assertNotEqual(self.driver.treble, "6")

    def test_treble_covers_tail_but_not_breaks_and_bypasses_neutral_pcm(self):
        pcm = struct.pack("<hh", 12000, -12000) * 4
        tail = bytes(32)
        with patch.object(Processor, "process", return_value=pcm), patch.object(Processor, "finish", return_value=tail):
            for level in ("0", "6", "0"):
                self.driver.treble = level
                self.driver.speak(["test", commands.BreakCommand(20), commands.IndexCommand(3)])
                wait_for(lambda: len(self.driver._player.callbacks) == 2)
                data, end, gap = self.driver._player.audio[-3:]
                expected = driver_module.Treble(6).process(pcm + tail) if level == "6" else pcm + tail
                self.assertEqual(data + end, expected)
                self.assertEqual(gap, bytes(2 * driver_module.SAMPLE_RATE // 50))
                self.driver._player.drain()
                self.assertEqual(notice.items[-1]["index"], 3)

    def test_treble_follows_the_fallback_voice(self):
        self._arabic_pack()
        self.driver.voice = "Asma"
        self.driver.treble = "6"
        self.driver._fallbackVoice = "Freya"
        pcm = struct.pack("<hh", 2000, -2000) * 4
        with patch.object(Processor, "process", return_value=pcm):
            self.driver.speak(["\u0645\u0631\u062d\u0628\u0627 Windows"])
            wait_for(lambda: len(self.driver._player.callbacks) == 1)
        self.assertEqual(self.driver._player.audio, [driver_module.Treble(6).process(pcm), pcm])

    def test_treble_follows_a_tagged_voice_and_reverts_if_its_model_fails(self):
        self._arabic_pack()
        self.driver.voice = "Asma"
        self.driver.treble = "3"
        self.driver.voice = "Freya"
        self.driver.treble = "6"
        self.driver.setTaggedVoices({"ar": "Asma"})
        pcm = struct.pack("<hh", 2000, -2000) * 4
        sequence = [commands.LangChangeCommand(lang="ar"), "test"]
        with patch.object(Processor, "process", return_value=pcm), patch.object(
                driver_module.TaggedEngines, "speak", side_effect=lambda *args, **kwargs: args[-1](None, 8)) as tagged:
            self.driver.speak(sequence)
            wait_for(lambda: len(self.driver._player.callbacks) == 1)
            tagged.side_effect = None
            tagged.return_value = False
            self.driver.speak(sequence)
            wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.assertEqual(tagged.call_count, 2)
        self.assertEqual(self.driver._player.audio, [driver_module.Treble(db).process(pcm) for db in (3, 6)])

    def test_pause_ring_defaults_and_leaves_explicit_break_unchanged(self):
        self.assertEqual(self.driver.pauseLength, "default")
        setting = next(s for s in self.driver.supportedSettings if s and s.id == "pauseLength")
        choices = getattr(self.driver, f"available{setting.id.capitalize()}s")
        self.assertEqual([option.displayName for option in choices.values()], ["Shorter", "Default", "Longer"])
        for mode in ("shorter", "longer"):
            self.driver.pauseLength = mode
            self.assertEqual(self.driver.pauseLength, mode)
            self.driver.speak([commands.BreakCommand(250), commands.IndexCommand(7)])
            wait_for(lambda: len(self.driver._player.callbacks) == 2)
            self.assertEqual(self.driver._player.audio[-1], bytes(driver_module.SAMPLE_RATE // 2))
            self.driver._player.drain()
            self.assertEqual(notice.items[-1]["index"], 7)

    def test_polish_sentence_starts_are_opt_in_and_skip_navigation(self):
        setting = next(s for s in self.driver.supportedSettings if s and s.id == "polishSentenceStarts")
        self.assertFalse(setting.defaultVal)
        self.assertEqual(setting.label, "Full Polish sentence starts")
        self.assertFalse(getattr(setting, "availableInSettingsRing", False))
        self.assertFalse(self.driver.polishSentenceStarts)
        polish = Path(self.folder.name) / "models" / "pl"
        (polish / "voices").mkdir(parents=True)
        for name in ("voices/Karolina.safetensors", "config.json", "tokenizer.json", "model.safetensors"):
            (polish / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Karolina"
        phrase = PolishOnsetTests.phrase
        self.driver.speak([phrase])
        self.driver.polishSentenceStarts = True
        self.driver.speak(["40", commands.IndexCommand(3), "Menu", commands.IndexCommand(4),
                           commands.CharacterModeCommand(True), "j", commands.CharacterModeCommand(False),
                           phrase, commands.IndexCommand(5)])
        self.driver.volume = 0
        self.driver.speak([phrase])
        self.driver.volume = 100
        self.driver.voice = "Freya"
        self.driver.speak(["Another sentence in English."])
        wait_for(lambda: len(self.driver._player.callbacks) == 7)
        self.driver._player.drain()
        self.assertEqual([x["index"] for x in notice.items], [3, 4, 5])
        self.assertEqual([x[0] for x in FakeEngine.calls], [
            phrase, "czterdzie\u015bci", "Menu", "jot!", "Uwaga. " + phrase, phrase, phrase, "Another sentence in English.",
        ])

    def test_startup_cleanup_follows_trim_setting_and_explicit_breaks(self):
        for trim, sequence, expected in (
            (True, [commands.IndexCommand(3), "focus", commands.IndexCommand(4), "more"], [(True,), (False,)]),
            (False, ["no trim"], [(False,)]),
            (True, [commands.BreakCommand(200), "keep the pause"], [(False,)]),
        ):
            with patch.dict(config.conf["speech"], {"trimLeadingSilence": trim}):
                synth = driver_module.SynthDriver()
            try:
                Processor.trim_args.clear()
                synth.speak(sequence)
                wait_for(lambda: len(synth._player.callbacks) == 1 + sum(
                    isinstance(item, commands.IndexCommand) for item in sequence))
                self.assertEqual(Processor.trim_args, expected)
                if isinstance(sequence[0], commands.BreakCommand):
                    self.assertEqual(synth._player.audio[0], bytes(driver_module.SAMPLE_RATE * 2 // 5))
            finally:
                synth.terminate()

    def test_voice_variation_is_named_and_captured_with_each_request(self):
        self.assertEqual(self.driver.voiceVariation, "default")
        setting = next(s for s in self.driver.supportedSettings if s and s.id == "voiceVariation")
        self.assertTrue(setting.availableInSettingsRing)
        choices = getattr(self.driver, f"available{setting.id.capitalize()}s")
        self.assertEqual(list(choices), ["less", "default", "more"])
        self.assertEqual([item.displayName for item in choices.values()], ["Less", "Default", "More"])
        self.driver.speak(["block"])
        self.assertTrue(FakeEngine.started.wait(2))
        for mode in ("less", "more", "unrecognized"):
            self.driver.voiceVariation = mode
            self.driver.speak(["next"])
        wait_for(lambda: len(FakeEngine.calls) == 4)
        self.assertEqual(self.driver.voiceVariation, "default")
        self.assertEqual(FakeEngine.temperatures, [0.3, 0.1, 0.7, 0.3])

    def test_backend_status_reports_initialized_cpu(self):
        self.assertTrue(hasattr(self.driver, "backendStatus"))
        wait_for(lambda: self.driver.backendStatus != "starting")
        self.assertEqual(self.driver.backendStatus, "cpu")

    def test_norwegian_single_words_do_not_use_high_variation(self):
        norwegian = Path(self.folder.name) / "models" / "no"
        (norwegian / "voices").mkdir(parents=True)
        (norwegian / "voices" / "Hanne.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (norwegian / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Hanne"
        self.driver.voiceVariation = "more"
        self.driver.speak(["blank", commands.IndexCommand(2), "Tom!",
                           commands.IndexCommand(3), "tom linje",
                           commands.IndexCommand(4), "next",
                           commands.IndexCommand(5), "78"])
        wait_for(lambda: len(self.driver._player.callbacks) == 5)
        self.driver._player.drain()
        self.assertEqual(FakeEngine.calls, [(word, "Hanne", "no") for word in
                                          ("blank", "Tom!", "tom linje", "next", "78")])
        self.assertEqual([item["index"] for item in notice.items], [2, 3, 4, 5])
        self.assertEqual(FakeEngine.temperatures, [0.3, 0.7, 0.3, 0.7])
        self.assertEqual(self.driver.voiceVariation, "more")

        self.driver.voiceVariation = "less"
        self.driver.speak(["blank"])
        wait_for(lambda: len(FakeEngine.calls) == 6)
        self.assertEqual(FakeEngine.temperatures[-1], 0.1)

    def test_backend_status_distinguishes_gpu_and_cpu_fallback(self):
        class CpuFallback(FakeEngine):
            def __init__(self, use_gpu=False, gpu_adapter="", model=None, locale="en", *, on_gpu_checked=None):
                super().__init__(use_gpu=False, model=model, locale=locale)
        for engine, expected in ((FakeEngine, "gpu"), (CpuFallback, "cpu-fallback")):
            with self.subTest(expected=expected), patch.object(driver_module, "Engine", engine), \
                    patch.object(driver_module._settings, "use_gpu", return_value=True):
                driver = driver_module.SynthDriver()
                try:
                    self.assertTrue(hasattr(driver, "backendStatus"))
                    wait_for(lambda: driver.backendStatus != "starting")
                    self.assertEqual(driver.backendStatus, expected)
                finally:
                    driver.terminate()

    def test_backend_status_reports_stop_without_native_calls(self):
        self.driver.terminate()
        self.assertEqual(self.driver.backendStatus, "stopped")

    def test_stalled_gpu_startup_keeps_current_speech_on_cpu(self):
        runtime = importlib.import_module("synthDrivers.phononLocal._runtime")
        entered, release = threading.Event(), threading.Event()
        attempts = []

        class SlowGpu(FakeEngine):
            def __init__(self, use_gpu=False, **kwargs):
                attempts.append(use_gpu)
                if use_gpu:
                    entered.set()
                    release.wait(3)
                super().__init__(use_gpu=use_gpu, **kwargs)

        with (patch.object(runtime, "gpu_supported", return_value=True),
              patch.object(driver_module, "GPU_STARTUP_TIMEOUT", 0.15),
              patch.object(driver_module, "Engine", SlowGpu),
              patch.object(runtime, "_GPU_STARTUP_QUARANTINED", threading.Event()),
              patch.object(runtime, "_GPU_RETIRED_WORKERS", set(), create=True),
              patch.object(driver_module._settings, "use_gpu", return_value=True)):
            driver = driver_module.SynthDriver()
            original_worker = driver._worker
            try:
                self.assertTrue(entered.wait(1))
                driver.speak(["cancelled", commands.IndexCommand(3)])
                driver.cancel()
                driver.speak(["after timeout", commands.IndexCommand(8)])
                wait_for(lambda: len(driver._player.callbacks) == 2)
                self.assertTrue(original_worker.is_alive())
                self.assertEqual(driver.backendStatus, "cpu-fallback")
                self.assertEqual(attempts, [True, False])
                self.assertFalse(runtime.prepare_gpu_retry(""))
                driver._player.drain()
                self.assertEqual([row["index"] for row in notice.items], [8])
                self.assertEqual([call[0] for call in FakeEngine.calls], ["after timeout"])
                release.set()
                original_worker.join(1)
                self.assertFalse(original_worker.is_alive())
                self.assertFalse(driver._player.closed)
                self.assertEqual(driver.backendStatus, "cpu-fallback")
                replacement = driver_module.SynthDriver()
                try:
                    wait_for(lambda: replacement.backendStatus != "starting")
                    self.assertEqual(attempts, [True, False, False])
                    self.assertEqual(replacement.backendStatus, "cpu-fallback")
                finally:
                    replacement.terminate()
                self.assertTrue(runtime.prepare_gpu_retry(""))
                replacement = driver_module.SynthDriver()
                try:
                    replacement.speak(["after retry", commands.IndexCommand(9)])
                    wait_for(lambda: len(replacement._player.callbacks) == 2)
                    replacement._player.drain()
                    self.assertEqual(attempts, [True, False, False, True])
                    self.assertEqual(replacement.backendStatus, "gpu")
                    self.assertEqual([row["index"] for row in notice.items], [8, 9])
                finally:
                    replacement.terminate()
            finally:
                release.set()
                original_worker.join(1)
                driver.terminate()

    def test_termination_during_gpu_startup_does_not_start_a_cpu_worker(self):
        runtime = importlib.import_module("synthDrivers.phononLocal._runtime")
        entered, release = threading.Event(), threading.Event()
        attempts = []

        class SlowGpu(FakeEngine):
            def __init__(self, use_gpu=False, **kwargs):
                attempts.append(use_gpu)
                if use_gpu:
                    entered.set()
                    release.wait(2)
                super().__init__(use_gpu=use_gpu, **kwargs)

        with (patch.object(runtime, "gpu_supported", return_value=True),
              patch.object(driver_module, "GPU_STARTUP_TIMEOUT", 0.25),
              patch.object(driver_module, "Engine", SlowGpu),
              patch.object(runtime, "_GPU_STARTUP_QUARANTINED", threading.Event()) as blocked,
              patch.object(driver_module._settings, "use_gpu", return_value=True)):
            driver = driver_module.SynthDriver()
            worker = driver._worker
            try:
                self.assertTrue(entered.wait(1))
                driver.terminate()
                self.assertIs(worker, driver._worker)
                self.assertFalse(blocked.is_set())
            finally:
                release.set()
                worker.join(1)
                driver.terminate()
            self.assertEqual(attempts, [True])
            self.assertTrue(driver._player.closed)

    def test_cancel_discards_old_audio_and_keeps_new_utterance(self):
        self.driver.speak(["block", commands.IndexCommand(1)])
        self.assertTrue(FakeEngine.started.wait(2))
        self.driver.cancel()
        self.driver.speak(["next", commands.IndexCommand(2)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.driver._player.drain()
        self.assertEqual([item["index"] for item in notice.items], [2])
        self.assertEqual(len(self.driver._player.audio), 1)
        self.assertEqual(FakeEngine.calls[-1][0], "next")

    def test_spelling_punctuation_and_all_indices_survive(self):
        self.driver.speak([commands.CharacterModeCommand(True), "1", commands.CharacterModeCommand(False),
            "dot", commands.IndexCommand(1), commands.CharacterModeCommand(True), "AB",
            commands.CharacterModeCommand(False), "space", commands.IndexCommand(2)])
        wait_for(lambda: len(self.driver._player.callbacks) == 3)
        self.driver._player.drain()
        self.assertEqual([item[0] for item in FakeEngine.calls], ["one!", "dot", "A B", "space"])
        self.assertEqual([item["index"] for item in notice.items], [1, 2])

    def test_english_letters_and_digits_use_same_names_in_spelling_and_input_help(self):
        from synthDrivers.phononLocal._sequence import character_prompt

        for input_help in (False, True):
            for key, expected in (("G", "jee!"), ("U", "you!"), ("4", "four!")):
                self.assertEqual(character_prompt(key, "en", input_help=input_help), expected)
            self.assertEqual(character_prompt("z", "en", voice_locale="en-US", input_help=input_help), "zee!")
            self.assertEqual(character_prompt("z", "en", voice_locale="en_GB", input_help=input_help), "zed!")
        self.driver.speak([commands.CharacterModeCommand(True), "G", commands.EndUtteranceCommand(),
                           "U", commands.EndUtteranceCommand(), "4", commands.CharacterModeCommand(False),
                           commands.IndexCommand(1), "G", commands.IndexCommand(2), "U", commands.IndexCommand(3),
                           "4", commands.IndexCommand(4), "Gee, you have 42.", commands.IndexCommand(5)])
        wait_for(lambda: len(self.driver._player.callbacks) == 6)
        self.driver._player.drain()
        self.assertEqual([row[0] for row in FakeEngine.calls],
                         ["jee!", "you!", "four!", "G", "U", "4", "Gee, you have 42."])
        self.assertEqual([row["index"] for row in notice.items], [1, 2, 3, 4, 5])

    def test_letter_and_decimal_names_cover_all_model_languages(self):
        from synthDrivers.phononLocal._sequence import character_prompt

        locales = "en fr de es pt ar hi ko pl sv fi no it nl ja".split()
        for locale in locales:
            with self.subTest(locale=locale):
                for key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
                    self.assertIsNotNone(character_prompt(key, locale), key)
        self.assertEqual(character_prompt("F", "fi"), "\u00e4ff\u00e4!")
        self.assertEqual(character_prompt("L", "sv"), "ell?")
        self.assertEqual(character_prompt("\u0665", "ar"), character_prompt("5", "ar"))
        self.assertEqual(character_prompt("\u096b", "hi"), character_prompt("5", "hi"))
        self.assertEqual(character_prompt("\u0905", "hi"), "\u0905!")
        self.assertIsNone(character_prompt("\u0915\u093e", "hi"))
        self.assertEqual(character_prompt("\uff15", "ja"), character_prompt("5", "ja"))
        self.assertEqual(character_prompt("\u0645", "ar"), "\u0645\u0650\u064a\u0645\u0652!")
        self.assertIsNone(character_prompt("23", "en"))
        self.assertIsNone(character_prompt(".", "ar"))
        self.assertIsNone(character_prompt("G", "zz"))

    def test_isolated_spelling_uses_the_final_routed_voice_language(self):
        polish = Path(self.folder.name) / "models" / "pl"
        (polish / "voices").mkdir(parents=True)
        (polish / "voices" / "Karolina.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (polish / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Freya"
        self.driver.voiceVariation = "more"
        self.driver.speak([commands.LangChangeCommand(lang="pl_PL"),
            commands.CharacterModeCommand(True), "A\u0328", commands.EndUtteranceCommand(),
            commands.PitchCommand(newValue=60), "\u0143", commands.IndexCommand(2),
            commands.PitchCommand(), "i", commands.EndUtteranceCommand(), "\u0119",
            commands.CharacterModeCommand(False), "i mam \u0105", commands.IndexCommand(3), "i", commands.IndexCommand(4)])
        wait_for(lambda: len(self.driver._player.callbacks) == 4)
        self.driver._player.drain()
        self.assertEqual(FakeEngine.calls, [("'\u0105?", "Karolina", "pl"), ("e\u0144!!", "Karolina", "pl"),
            ("i!", "Karolina", "pl"), ("e z ogonkiem!", "Karolina", "pl"), ("i mam \u0105", "Karolina", "pl"), ("i!", "Karolina", "pl")])
        self.assertEqual([item["index"] for item in notice.items], [2, 3, 4])
        self.assertEqual(FakeEngine.temperatures, [0.3, 0.7, 0.3])
        self.assertEqual(self.driver.voice, "Freya")

    def test_arabic_letter_names_in_typing_echo_and_spelling_preserve_prose_and_indexes(self):
        arabic = Path(self.folder.name) / "models" / "ar"
        (arabic / "voices").mkdir(parents=True)
        (arabic / "voices" / "Asma.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (arabic / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Asma"
        raw, decomposed = "\u0623", "\u0627\u0654"
        taa, alif = "\u0629", "\u0649"
        line = "\u0621"
        phrase = "\u0623\u0633\u062a\u0627\u0630 \u0645\u062f\u0631\u0633\u0629 \u062d\u062a\u0649 \u0634\u064a\u0621"
        hamza_name = "\u0647\u064e\u0645\u0652\u0632\u064e\u0629 \u0641\u064e\u0648\u0652\u0642\u064e \u0627\u0644\u0623\u064e\u0644\u0650\u0641!"
        taa_name = "\u062a\u064e\u0627\u0621\u0652 \u0645\u064e\u0631\u0652\u0628\u064f\u0648\u0637\u064e\u0629!"
        alif_name = "\u0623\u064e\u0644\u0650\u0641\u0652 \u0645\u064e\u0642\u0652\u0635\u064f\u0648\u0631\u064e\u0629!"
        line_name = "\u0647\u064e\u0645\u0652\u0632\u064e\u0629 \u0639\u064e\u0644\u064e\u0649 \u0627\u0644\u0633\u0651\u064e\u0637\u0652\u0631!"
        self.driver.speak([raw, commands.IndexCommand(1), commands.CharacterModeCommand(True),
                           decomposed, commands.CharacterModeCommand(False), commands.IndexCommand(2),
                           taa, commands.IndexCommand(3), alif, commands.IndexCommand(4),
                           commands.CharacterModeCommand(True), taa, commands.IndexCommand(5),
                           alif, commands.CharacterModeCommand(False), commands.IndexCommand(6),
                           phrase, commands.IndexCommand(7), line, commands.IndexCommand(8),
                           commands.CharacterModeCommand(True), line, commands.CharacterModeCommand(False),
                           commands.IndexCommand(9)])
        wait_for(lambda: len(self.driver._player.callbacks) == 10)
        self.driver._player.drain()
        self.assertEqual(FakeEngine.calls, [(text, "Asma", "ar") for text in
                         (hamza_name, hamza_name, taa_name, alif_name, taa_name, alif_name, phrase, line_name, line_name)])
        self.assertEqual([item["index"] for item in notice.items], list(range(1, 10)))

    def test_character_names_do_not_apply_to_a_language_that_failed_to_load(self):
        polish = Path(self.folder.name) / "models" / "pl"
        (polish / "voices").mkdir(parents=True)
        (polish / "voices" / "Karolina.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (polish / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Freya"

        class MissingModel(FakeEngine):
            def __init__(self, *args, model=None, **kwargs):
                if model == polish:
                    raise driver_module.NativeError("test model load failure")
                super().__init__(*args, model=model, **kwargs)

        with patch.object(driver_module, "Engine", MissingModel):
            self.driver.speak([commands.LangChangeCommand(lang="pl_PL"), commands.CharacterModeCommand(True),
                "\u0105", commands.CharacterModeCommand(False)])
            wait_for(lambda: bool(self.driver._player.callbacks))
        self.assertEqual(FakeEngine.calls, [("\u0105", "Freya", "en")])

    def test_polish_digits_use_names_only_for_isolated_keys(self):
        polish = Path(self.folder.name) / "models" / "pl"
        (polish / "voices").mkdir(parents=True)
        (polish / "voices" / "Karolina.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (polish / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Freya"
        sequence = [commands.LangChangeCommand(lang="pl_PL"), commands.CharacterModeCommand(True)]
        for digit in "0123456789":
            sequence.extend((digit, commands.EndUtteranceCommand()))
        sequence.extend((commands.CharacterModeCommand(False), "1.", commands.IndexCommand(1),
                         "Ch-101", commands.IndexCommand(2)))
        self.driver.speak(sequence)
        wait_for(lambda: len(self.driver._player.callbacks) == 3)
        self.driver._player.drain()
        self.assertEqual(FakeEngine.calls, [
            (text, "Karolina", "pl") for text in (
                "zero!", "jeden!", "dwa!", "trzy!", "cztery!", "pi\u0119\u0107!", "sze\u015b\u0107!",
                "siedem!", "osiem!", "dziewi\u0119\u0107!", "1.", "Ch-101")])
        self.assertEqual([row["index"] for row in notice.items], [1, 2])

    def test_input_help_pronounces_key_names_without_rewriting_normal_text(self):
        self.driver.voice = "Freya"
        self.driver.speak(["shift plus t", commands.IndexCommand(1)])
        with patch.object(input_manager, "isInputHelpActive", True):
            self.driver.speak(["shift plus t", commands.IndexCommand(2), "control+shift+c", commands.IndexCommand(3),
                               "c", commands.IndexCommand(4), "C plus T", commands.IndexCommand(5),
                               "The shortcut is shift plus t", commands.IndexCommand(6)])
        wait_for(lambda: len(self.driver._player.callbacks) == 8)
        self.driver._player.drain()
        self.assertEqual([call[0] for call in FakeEngine.calls], ["shift plus t", "shift plus tee!",
            "control plus shift plus see!", "see!", "C plus T", "The shortcut is shift plus t"])
        self.assertEqual([row["index"] for row in notice.items], [1, 2, 3, 4, 5, 6])

    def test_input_help_expands_ctrl_in_letter_and_digit_shortcuts(self):
        self.driver.voice = "Freya"
        self.driver.speak(["ctrl+a", commands.IndexCommand(1)])
        with patch.object(input_manager, "isInputHelpActive", True):
            self.driver.speak(["ctrl+a", commands.IndexCommand(2), "CTRL + 7", commands.IndexCommand(3),
                               "shift plus Ctrl plus 2", commands.IndexCommand(4), "control+g", commands.IndexCommand(5),
                               "Ctrl+F12", commands.IndexCommand(6), "Type ctrl+a to select all", commands.IndexCommand(7),
                               "Ctrl", commands.IndexCommand(8)])
        wait_for(lambda: len(self.driver._player.callbacks) == 10)
        self.driver._player.drain()
        self.assertEqual([row[0] for row in FakeEngine.calls], [
            "ctrl+a", "Control plus A!", "Control plus seven!", "shift plus Control plus two!",
            "control plus jee!", "Ctrl+F12", "Type ctrl+a to select all", "Control"])
        self.assertEqual([row["index"] for row in notice.items], list(range(1, 9)))

    def test_standalone_ctrl_expands_only_in_english_prose(self):
        self.driver.voice = "Freya"
        self.driver.speak(["Hold CTRL (or tap Ctrl).", commands.IndexCommand(1),
                           "ctrl+a Ctrl + A ctrl.exe ctrl_name disk/ctrl https://example.org/?q=ctrl",
                           commands.IndexCommand(2), "Dr Smith on Lake Dr, near St John's.", commands.IndexCommand(3)])
        wait_for(lambda: len(self.driver._player.callbacks) == 4)
        self.driver._player.drain()
        self.assertEqual([row[0] for row in FakeEngine.calls], [
            "Hold Control (or tap Control).",
            "ctrl+a Ctrl + A ctrl.exe ctrl_name disk/ctrl https://example.org/?q=ctrl",
            "Dr Smith on Lake Dr, near St John's."])
        self.driver.locale = "de_DE"
        self.driver.voice = "Nele"
        self.driver.speak(["Druecke Ctrl.", commands.IndexCommand(4)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.assertEqual(FakeEngine.calls[-1], ("Druecke Ctrl.", "Nele", "de"))

    def test_input_help_uses_localized_modifier_labels_and_voice_letter_names(self):
        self.driver.locale = "de_DE"
        self.driver.voice = "Nele"
        with (patch.object(input_manager, "isInputHelpActive", True),
              patch.dict(sys.modules["keyLabels"].localizedKeyLabels, {"shift": "Umschalt", "control": "Strg"}),
              patch.object(sys.modules["characterProcessing"], "processSpeechSymbol", return_value="plus Zeichen")):
            self.driver.speak(["Umschalt plus Zeichen C", commands.IndexCommand(1), "umschalt+t", commands.IndexCommand(2),
                               "umschalt+r", commands.IndexCommand(3), "Strg+2", commands.IndexCommand(4)])
        wait_for(lambda: len(self.driver._player.callbacks) == 5)
        self.assertEqual(FakeEngine.calls, [("Umschalt plus Zeichen zeh!", "Nele", "de"),
                                           ("umschalt plus Zeichen tee!", "Nele", "de"),
                                           ("umschalt plus Zeichen err!", "Nele", "de"),
                                           ("Strg plus Zeichen zwei!", "Nele", "de")])

    def test_english_input_help_keeps_a_distinct_from_i_and_uses_soft_g(self):
        self.driver.voice = "Freya"
        with patch.object(input_manager, "isInputHelpActive", True):
            self.driver.speak(["A", commands.IndexCommand(1), "shift+G", commands.IndexCommand(2),
                               "i", commands.IndexCommand(3)])
        wait_for(lambda: len(self.driver._player.callbacks) == 4)
        self.assertEqual([call[0] for call in FakeEngine.calls], ["A!", "shift plus jee!", "eye!"])

    def test_norwegian_spelling_and_shortcuts_use_only_tested_replacements(self):
        norwegian = Path(self.folder.name) / "models" / "no"
        (norwegian / "voices").mkdir(parents=True)
        (norwegian / "voices" / "Hanne.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (norwegian / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Hanne"
        self.driver.speak([commands.CharacterModeCommand(True), "Q", commands.EndUtteranceCommand(),
                           "I", commands.EndUtteranceCommand(), "u", commands.CharacterModeCommand(False),
                           commands.IndexCommand(1), "u er en bokstav", commands.IndexCommand(2), "6",
                           commands.IndexCommand(3), commands.CharacterModeCommand(True), "6",
                           commands.CharacterModeCommand(False), commands.IndexCommand(4)])
        with patch.object(input_manager, "isInputHelpActive", True):
            self.driver.speak(["shift plus x", commands.IndexCommand(5), "shift plus w", commands.IndexCommand(6),
                               "shift plus 4", commands.IndexCommand(7)])
        wait_for(lambda: len(self.driver._player.callbacks) == 9)
        self.assertEqual(FakeEngine.calls, [("ku!", "Hanne", "no"), ("i!!", "Hanne", "no"),
                                           ("u!", "Hanne", "no"), ("u er en bokstav", "Hanne", "no"),
                                           ("6", "Hanne", "no"), ("seks!!", "Hanne", "no"),
                                           ("shift plus eks!", "Hanne", "no"), ("shift plus dobbelt ve!", "Hanne", "no"),
                                           ("shift plus fire!", "Hanne", "no")])

    def test_language_filter_has_no_model_selector(self):
        self.driver.locale = "de_DE"
        self.assertEqual(list(self.driver.availableVoices), ["Nele"])
        self.assertEqual(self.driver.voice, "Nele")
        self.assertEqual(self.driver.language, "de_DE")
        self.assertNotIn("model", [getattr(s, "id", None) for s in self.driver.supportedSettings])

    def test_import_refresh_filters_and_removal_restores_stock_voice(self):
        voice = driver_module._imports.Voice("imported-" + "a" * 32, "Test voice", "de_DE")
        self.driver.locale = "de_DE"
        with patch.object(self.driver, "_refreshControls") as refresh, \
                patch.object(driver_module._imports, "list_voices", return_value=(voice,)) as catalogue:
            self.driver.refreshImportedVoices()
            self.assertEqual(list(self.driver.availableVoices), ["Nele", voice.id])
            self.driver.voice = voice.id
            self.driver.speak(["Test"])
            wait_for(lambda: FakeEngine.calls and FakeEngine.calls[-1] == ("Test", voice.id, "de"))
            catalogue.return_value = ()
            self.driver.refreshImportedVoices()
            self.assertEqual(self.driver.voice, "Nele")
            self.assertEqual(list(self.driver.availableVoices), ["Nele"])
            self.assertEqual(refresh.call_count, 2)

    def test_reopened_speech_panel_refreshes_voice_choices_after_filter_change(self):
        self.driver.locale = 'en_GB'
        panel = VoicePanel(self.driver)
        pending = []
        gui = types.ModuleType('gui')
        dialogs = types.ModuleType('gui.settingsDialogs')
        dialogs.VoiceSettingsPanel = VoicePanel
        gui.settingsDialogs = dialogs
        modules = {'gui': gui, 'gui.settingsDialogs': dialogs,
            'wx': types.SimpleNamespace(CallAfter=lambda fn: pending.append(fn),
                Window=types.SimpleNamespace(FindFocus=lambda: panel))}
        with patch.dict(sys.modules, modules), patch.object(handler, 'getSynth', lambda: self.driver), \
                patch.object(handler, 'changeVoice', lambda *args: None, create=True):
            self.driver.locale = 'en_US'
            self.assertEqual(len(pending), 1)
            pending.pop()()
            self.assertEqual([voice.id for voice in panel._voices], ['Zoey', 'Juniper'])
            self.assertEqual(panel.voiceList.items, ['Zoey', 'Juniper'])
            self.assertEqual(panel._voices[panel.voiceList.selection].id, self.driver.voice)
            self.driver.voice = panel._voices[1].id
            self.assertEqual(self.driver.voice, 'Juniper')

    def test_speech_panel_does_not_rebuild_unchanged_voice_choices(self):
        self.driver.locale = 'en_US'
        panel = VoicePanel(self.driver)
        gui = types.ModuleType('gui')
        dialogs = types.ModuleType('gui.settingsDialogs')
        dialogs.VoiceSettingsPanel = VoicePanel
        gui.settingsDialogs = dialogs
        modules = {'gui': gui, 'gui.settingsDialogs': dialogs,
            'wx': types.SimpleNamespace(Window=types.SimpleNamespace(FindFocus=lambda: panel))}
        with patch.dict(sys.modules, modules), patch.object(handler, 'getSynth', lambda: self.driver), \
                patch.object(handler, 'changeVoice', lambda *args: None, create=True):
            self.driver._refreshControls()
            self.driver._refreshControls()
        self.assertEqual(panel.voiceList.refreshes, 0)

    def test_language_command_and_restore(self):
        self.driver.speak([commands.LangChangeCommand(lang="fr_FR"), "bonjour", commands.LangChangeCommand(lang=None), "hello"])
        wait_for(lambda: len(FakeEngine.calls) == 2)
        self.assertEqual([item[2] for item in FakeEngine.calls], ["fr", "en"])

    def test_only_installed_language_models_are_used_and_switch_back(self):
        self.driver.terminate()
        FakeEngine.models.clear()
        FakeEngine.closed.clear()
        root = Path(self.folder.name)
        dutch = root / "models" / "nl"
        finnish = root / "models" / "fi"
        for model, name in ((dutch, "Ingrid"), (finnish, "Emmi")):
            (model / "voices").mkdir(parents=True)
            (model / "voices" / (name + ".safetensors")).touch()
            for file in ("config.json", "tokenizer.json"):
                (model / file).touch()
        (dutch / "model.q8.gguf").touch()
        driver = driver_module.SynthDriver()
        self.addCleanup(driver.terminate)
        self.assertIn("Ingrid", driver.availableVoices)
        self.assertNotIn("Emmi", driver.availableVoices)
        driver.voice = "Ingrid"
        driver.speak([commands.LangChangeCommand(lang="en_GB"), "goede morgen"])
        wait_for(lambda: len(FakeEngine.calls) == 1)
        driver.speak(["dag"])
        wait_for(lambda: len(FakeEngine.calls) == 2)
        driver.voice = "Freya"
        driver.speak(["hello"])
        wait_for(lambda: len(FakeEngine.calls) == 3)
        self.assertEqual(FakeEngine.calls, [("goede morgen", "Ingrid", "nl"),
                           ("dag", "Ingrid", "nl"), ("hello", "Freya", "en")])
        self.assertEqual(FakeEngine.models[1], (dutch, "nl"))
        self.assertEqual(len(FakeEngine.models), 3)
        self.assertEqual(len(FakeEngine.closed), 2)

    def test_pause_and_close_are_owned_by_worker(self):
        self.driver.pause(True)
        self.assertTrue(self.driver._player.paused)
        self.driver.pause(False)
        self.assertFalse(self.driver._player.paused)
        self.driver.terminate()
        self.assertFalse(self.driver._worker.is_alive())
        self.assertTrue(self.driver._player.closed)
        self.assertEqual(len(FakeEngine.closed), 1)

    def test_add_and_remove_language_keeps_the_same_driver_speaking(self):
        root = Path(self.folder.name)
        dutch = root / "models" / "nl"
        (dutch / "voices").mkdir(parents=True)
        (dutch / "voices" / "Ingrid.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (dutch / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.locale = "nl_NL"
        self.assertIn("Ingrid", self.driver.availableVoices)
        self.driver.voice = "Ingrid"
        self.driver.speak(["Goedemorgen"])
        wait_for(lambda: len(FakeEngine.calls) == 1)
        dutch.rename(root / "retired")
        self.driver.refreshLanguagePacks()
        self.assertEqual(self.driver.locale, "all")
        self.assertNotIn("Ingrid", self.driver.availableVoices)
        self.driver.speak(["Speech still works"])
        wait_for(lambda: len(FakeEngine.calls) == 2)
        self.assertEqual(FakeEngine.calls[1][2], "en")
        self.assertEqual(FakeEngine.models[-2:], [(dutch, "nl"), (root, "en")])
        self.assertEqual(len(FakeEngine.closed), 2)

    def test_tagged_downloaded_language_switches_model_without_changing_selected_voice(self):
        root = Path(self.folder.name)
        dutch = root / "models" / "nl"
        (dutch / "voices").mkdir(parents=True)
        (dutch / "voices" / "Ingrid.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (dutch / name).touch()
        self.driver.refreshLanguagePacks()
        self.driver.voice = "Freya"
        self.driver.speak(["Hello", commands.LangChangeCommand(lang="nl_NL"), "Goedemorgen",
                           commands.LangChangeCommand(lang="sv_SE"), "No Swedish pack",
                           commands.LangChangeCommand(lang=None), "Back"])
        wait_for(lambda: len(FakeEngine.calls) == 4)
        self.assertEqual(FakeEngine.calls, [("Hello", "Freya", "en"), ("Goedemorgen", "Ingrid", "nl"),
                           ("No Swedish pack", "Freya", "en"), ("Back", "Freya", "en")])
        self.assertEqual(self.driver.voice, "Freya")

    def _arabic_pack(self, voice="Asma"):
        model = Path(self.folder.name) / "models" / "ar"
        (model / "voices").mkdir(parents=True)
        (model / "voices" / (voice + ".safetensors")).touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (model / name).touch()
        self.driver.refreshLanguagePacks()
        return model

    def test_reading_fallback_uses_distinct_scripts_or_an_explicit_tag(self):
        route = driver_module.route_fallback
        language = driver_module.language
        for primary, fallback, word in (
            ("sv", "ja", "\u3053\u3093\u306b\u3061\u306f"),
            ("fr", "hi", "\u0928\u092e\u0938\u094d\u0924\u0947"),
            ("pl", "ko", "\uc548\ub155\ud558\uc138\uc694"),
        ):
            self.assertEqual(list(route([("text", word)], primary, fallback, language)), [("fallback", word)])
        self.assertEqual(list(route([("text", "Guten Morgen")], "en", "de", language)),
                         [("text", "Guten Morgen")])
        tagged = [("language", "de-DE"), ("text", "Guten Morgen")]
        self.assertEqual(list(route(tagged, "en", "de", language)),
                         [("language", "de-DE"), ("fallback", "Guten Morgen")])

    def test_mixed_arabic_english_keeps_two_engines_and_indexes(self):
        model = self._arabic_pack()
        self.driver.voice = "Asma"
        self.driver._fallbackVoice = "Freya"
        arabic = "\u0645\u0631\u062d\u0628\u0627"
        line = f"{arabic} Windows 11 {arabic} https://example.com/a1 {arabic}"
        self.driver.speak([commands.LangChangeCommand(lang="en_GB"), line, commands.IndexCommand(4)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.driver._player.drain()
        self.assertEqual([(voice, locale) for _, voice, locale in FakeEngine.calls],
                         [("Asma", "ar"), ("Freya", "en"), ("Asma", "ar"), ("Freya", "en"), ("Asma", "ar")])
        self.assertEqual("".join(text for text, _, _ in FakeEngine.calls), line)
        self.assertEqual(FakeEngine.models, [(Path(self.folder.name), "en"), (model, "ar")])
        self.assertEqual([row["index"] for row in notice.items], [4])
        self.assertEqual(self.driver.voice, "Asma")

    def test_english_desktop_label_with_arabic_fallback_routes_once(self):
        (Path(self.folder.name) / "voices" / "Edwin.safetensors").touch()
        self._arabic_pack("Zainab")
        self.driver.voice = "Zainab"
        self.driver._fallbackVoice = "Edwin"
        self.driver.speak(["Game Board", commands.IndexCommand(9)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.driver._player.drain()
        self.assertEqual(FakeEngine.calls, [("Game Board", "Edwin", "en")])
        self.assertEqual([item["index"] for item in notice.items], [9])

    def test_arabic_character_mode_uses_reading_fallback_without_changing_primary(self):
        self._arabic_pack()
        self.driver._fallbackVoice = "Asma"
        self.driver.speak([commands.CharacterModeCommand(True), "\u0623", commands.IndexCommand(1),
                           "A", commands.IndexCommand(2), commands.CharacterModeCommand(False)])
        wait_for(lambda: len(self.driver._player.callbacks) == 3)
        self.driver._player.drain()
        self.assertEqual([(voice, locale) for _, voice, locale in FakeEngine.calls],
                         [("Asma", "ar"), ("Freya", "en")])
        self.assertEqual(FakeEngine.calls[0][0], driver_module.character_prompt("\u0623", "ar"))
        self.assertEqual([item["index"] for item in notice.items], [1, 2])
        self.assertEqual(self.driver.voice, "Freya")

    def test_unavailable_fallback_pack_does_not_replace_the_primary_voice(self):
        self._arabic_pack()
        self.driver.voice = "Asma"
        self.driver._fallbackVoice = "removed-voice"
        self.driver.speak(["Windows", commands.IndexCommand(7)])
        wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.assertEqual(FakeEngine.calls, [("Windows", "Asma", "ar")])

    def test_reading_fallback_coexists_with_tagged_mappings(self):
        (Path(self.folder.name) / "voices" / "Coralie.safetensors").touch()
        self._arabic_pack()
        self.driver.setFallbackVoice("Asma")
        self.driver.setTaggedVoices({"fr": "Coralie"})
        self.driver.speak([commands.CharacterModeCommand(True), "\u0623", commands.IndexCommand(3),
                           commands.CharacterModeCommand(False), commands.LangChangeCommand(lang="fr_FR"),
                           "Bonjour", commands.IndexCommand(4)])
        wait_for(lambda: len(self.driver._player.callbacks) == 3)
        self.driver._player.drain()
        self.assertEqual([(voice, locale) for _, voice, locale in FakeEngine.calls],
                         [("Asma", "ar"), ("Coralie", "fr")])
        self.assertEqual([item["index"] for item in notice.items], [3, 4])

    def test_arabic_alternate_can_share_vulkan_without_changing_primary(self):
        self._arabic_pack()
        opens = []

        class RecordingEngine(FakeEngine):
            def __init__(self, use_gpu=False, locale="en", **kwargs):
                opens.append((locale, use_gpu))
                super().__init__(use_gpu=use_gpu, locale=locale, **kwargs)

        for gpu in (True, False):
            for tagged in (True, False):
                with self.subTest(gpu=gpu, tagged=tagged):
                    opens.clear()
                    with (patch.dict(config.conf, {"phononLocalEngine": {"useGpu": gpu}}),
                          patch.object(driver_module, "Engine", RecordingEngine)):
                        candidate = driver_module.SynthDriver()
                        try:
                            if tagged:
                                candidate.setTaggedVoices({"ar": "Asma"})
                            else:
                                candidate.setFallbackVoice("Asma")
                            for index in range(2):
                                candidate.speak([commands.LangChangeCommand(lang="ar" if tagged else None),
                                                 commands.CharacterModeCommand(True), "\u0645", commands.IndexCommand(index)])
                                wait_for(lambda: len(candidate._player.callbacks) == 2)
                                candidate._player.drain()
                            self.assertEqual(opens, [("en", gpu), ("ar", gpu)])
                            self.assertEqual(candidate.voice, "Freya")
                        finally:
                            candidate.terminate()

    def test_non_arabic_fallback_gets_the_single_vulkan_alternate(self):
        for code, voice in (("ja", "Haruka"), ("sv", "Maja"), ("nl", "Maarten")):
            model = Path(self.folder.name) / "models" / code
            (model / "voices").mkdir(parents=True)
            (model / "voices" / (voice + ".safetensors")).touch()
            for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
                (model / name).touch()
        self.driver.refreshLanguagePacks()
        opens = []

        class RecordingEngine(FakeEngine):
            def __init__(self, use_gpu=False, locale="en", **kwargs):
                opens.append((locale, use_gpu))
                super().__init__(use_gpu=use_gpu, locale=locale, **kwargs)

        with (patch.dict(config.conf, {"phononLocalEngine": {"useGpu": True}}),
              patch.object(driver_module, "Engine", RecordingEngine)):
            candidate = driver_module.SynthDriver()
            try:
                candidate.setFallbackVoice("Haruka")
                candidate.setTaggedVoices({"sv": "Maja", "ja": "Haruka", "nl": "Maarten"})
                for index, (code, text) in enumerate((
                    ("sv", "Hej"), ("ja", "\u3053\u3093\u306b\u3061\u306f"),
                    ("sv", "Hej igen"), ("nl", "Hallo"), ("sv", "Hej igen"),
                    ("ja", "\u3053\u3093\u306b\u3061\u306f"),
                )):
                    candidate.speak([commands.LangChangeCommand(lang=code), text, commands.IndexCommand(index)])
                    wait_for(lambda: len(candidate._player.callbacks) == 2)
                    candidate._player.drain()
                    self.assertEqual(notice.items[-1]["index"], index)
                self.assertEqual(opens, [("en", True), ("sv", False), ("ja", True), ("nl", False), ("sv", False)])
                self.assertEqual(candidate.voice, "Freya")
            finally:
                candidate.terminate()

    def test_failed_fallback_model_does_not_retry_on_each_word(self):
        arabic_model = self._arabic_pack()
        self.driver._fallbackVoice = "Asma"
        arabic = "\u0645\u0631\u062d\u0628\u0627"
        attempts = []

        class UnavailableArabic(FakeEngine):
            def __init__(self, *args, model=None, **kwargs):
                if model == arabic_model:
                    attempts.append(model)
                    raise driver_module.NativeError("test Arabic model unavailable")
                super().__init__(*args, model=model, **kwargs)

        with patch.object(driver_module, "Engine", UnavailableArabic):
            self.driver.speak([f"{arabic} Windows {arabic}", commands.IndexCommand(13)])
            wait_for(lambda: len(self.driver._player.callbacks) == 2)
        self.driver._player.drain()
        self.assertEqual(attempts, [arabic_model])
        self.assertEqual({voice for _, voice, _ in FakeEngine.calls}, {"Freya"})
        self.assertEqual([item["index"] for item in notice.items], [13])

    def test_pack_removal_hides_an_import_without_deleting_it(self):
        from synthDrivers.phononLocal import _imports
        root = Path(self.folder.name)
        imports = root / "imported-voices"
        voice = _imports.save_voice(imports, b"voice fixture", "Dutch clone", "nl_NL", lambda _: None)
        dutch = root / "models" / "nl"
        (dutch / "voices").mkdir(parents=True)
        (dutch / "voices" / "Ingrid.safetensors").touch()
        for name in ("config.json", "tokenizer.json", "model.q8.gguf"):
            (dutch / name).touch()
        with patch.object(_imports, "profile_root", return_value=imports):
            self.driver.refreshLanguagePacks()
            self.assertIn(voice.id, self.driver.availableVoices)
            self.driver.voice = voice.id
            dutch.rename(root / "retired")
            self.driver.refreshLanguagePacks()
            self.assertNotIn(voice.id, self.driver.availableVoices)
            self.assertEqual(self.driver.voice, "Freya")
            self.assertEqual(_imports.list_voices(imports), (voice,))
            (root / "retired").rename(dutch)
            self.driver.refreshLanguagePacks()
            self.assertIn(voice.id, self.driver.availableVoices)

    def test_numeric_controls_clamp_and_persist_values(self):
        self.driver.rate = 150
        self.driver.pitch = -10
        self.driver.volume = 65
        self.driver.rateBoost = True
        self.assertEqual((self.driver.rate, self.driver.pitch, self.driver.volume, self.driver.rateBoost), (100, 0, 65, True))

    def test_volume_boost_is_an_opt_in_voice_setting_that_does_not_change_breaks(self):
        self.assertIs(self.driver.volumeBoost, False)
        setting = next(s for s in self.driver.supportedSettings if s and s.id == "volumeBoost")
        self.assertIs(setting.defaultVal, False)
        self.assertTrue(setting.availableInSettingsRing)
        payload = struct.pack("<h", 10000) * 8
        with patch.object(Processor, "process", return_value=payload):
            for enabled, amplitude in ((False, 10000), (True, 15000), (False, 10000)):
                self.driver.volumeBoost = enabled
                self.driver.speak(["test", commands.BreakCommand(20), commands.IndexCommand(12)])
                wait_for(lambda: len(self.driver._player.callbacks) == 2)
                self.assertEqual(self.driver._player.audio[-2], struct.pack("<h", amplitude) * 8)
                self.assertEqual(self.driver._player.audio[-1], bytes(2 * driver_module.SAMPLE_RATE // 50))
                self.driver._player.drain()
                self.assertEqual(notice.items[-1]["index"], 12)

    def test_invalid_saved_filter_falls_back_to_all(self):
        self.driver.locale = "invalid"
        self.assertEqual(self.driver.locale, "all")

    def test_new_driver_is_safe_while_old_worker_finishes_after_shutdown_wait(self):
        entered, release = threading.Event(), threading.Event()
        original = FakeEngine.speak
        def slow(engine, text, voice, locale, cancel, sink):
            if text == 'slow native request':
                entered.set()
                release.wait(4)
            original(engine, text, voice, locale, cancel, sink)
        with patch.object(FakeEngine, 'speak', slow):
            self.driver.speak(['slow native request', commands.IndexCommand(10)])
            self.assertTrue(entered.wait(1))
            self.driver.terminate()
            self.assertTrue(self.driver._worker.is_alive())
            replacement = driver_module.SynthDriver()
            try:
                replacement.speak(['replacement', commands.IndexCommand(99)])
                wait_for(lambda: len(replacement._player.callbacks) == 2)
                replacement._player.drain()
                self.assertEqual([item['index'] for item in notice.items], [99])
                release.set()
                self.driver._worker.join(2)
                self.assertFalse(self.driver._worker.is_alive())
                self.assertFalse(self.driver._player.audio)
                self.assertFalse(replacement._player.closed)
                self.assertEqual([item['index'] for item in notice.items], [99])
            finally:
                release.set()
                self.driver._worker.join(2)
                replacement.terminate()


if __name__ == "__main__": unittest.main()
