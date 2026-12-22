"""Bounded alternate worker and explicit language selection."""
import ctypes as c
import threading
import time
import types
import unittest
from unittest.mock import patch

import test_driver as fixture
from synthDrivers.phononLocal import _settings
from synthDrivers.phononLocal._tagged import TaggedEngines, NativeError, resolve_voice


class Engine:
    def __init__(self, model, audit):
        self.owner = threading.get_ident()
        self.model = model
        self.audit = audit
        audit.append(('open', model))

    def set_temperature(self, value):
        if threading.get_ident() != self.owner:
            raise RuntimeError('Wrong thread')

    def speak(self, text, voice, locale, token, sink):
        self.set_temperature(0)
        self.audit.append(('speak', text))
        samples = (c.c_float * 4)(0.1, 0.2, 0.3, 0.4)
        for _ in range(8):
            if not sink(samples, 4):
                break
        if text == 'partial':
            raise NativeError('Short stream')

    def close(self):
        self.set_temperature(0)
        self.audit.append(('close', self.model))


class TaggedTests(unittest.TestCase):
    def setUp(self):
        self.audit = []
        self.release = threading.Event()
        self.started = threading.Event()

        def open_engine(model, locale):
            if model == 'slow':
                self.started.set()
                self.release.wait(2)
            if model == 'bad':
                self.audit.append(('bad', model))
                raise OSError('No model')
            return Engine(model, self.audit)

        self.cache = TaggedEngines(open_engine)
        self.addCleanup(self.stop_worker)

    def stop_worker(self):
        self.release.set()
        self.cache.close()
        self.cache._thread.join(2)
        self.assertFalse(self.cache._thread.is_alive())

    def speak(self, model, text='sample', epoch=None, sink=None):
        return self.cache.speak((model, 'voice', 'it'), text, 0.3, epoch or threading.Event(), sink or (lambda *_: True))

    def test_lru_reuse_and_clean_shutdown_on_owner_thread(self):
        for model in ('base', 'nl', 'base', 'ar', 'nl'):
            self.assertTrue(self.speak(model))
        self.assertEqual([name for kind, name in self.audit if kind == 'open'], ['base', 'nl', 'ar', 'nl'])
        self.assertEqual([name for kind, name in self.audit if kind == 'close'], ['nl', 'base'])
        self.stop_worker()
        self.assertEqual(sum(kind == 'close' for kind, _ in self.audit), 4)

    def test_onset_protection_uses_the_tagged_voice_and_retries_before_output(self):
        phrase = "Mi piace leggere la sera."
        output = []
        for flag in (True, False):
            self.assertTrue(self.cache.speak(
                ("italian", "Giulia", "it"), phrase, 0.3, threading.Event(),
                lambda p, n: output.append(n) or True, protect=flag))
        self.assertEqual([text for kind, text in self.audit if kind == "speak"],
                         ["Avviso. " + phrase, phrase, phrase])
        self.assertEqual(output, [4] * 16)

    def test_cancel_cold_open_does_not_wait_or_emit_audio(self):
        epoch = threading.Event()
        output = []
        runner = threading.Thread(target=lambda: output.append(self.speak('slow', epoch=epoch,
                                                                          sink=lambda *_: output.append('audio'))))
        runner.start()
        try:
            self.assertTrue(self.started.wait(1))
            epoch.set()
            runner.join(0.4)
            self.assertFalse(runner.is_alive())
            self.assertEqual(output, [False])
        finally:
            self.release.set()
            runner.join(2)
        self.assertTrue(self.speak('slow', 'replacement'))
        self.assertNotIn(('speak', 'sample'), self.audit)

    def test_failed_pack_is_not_reopened_until_clear(self):
        self.assertFalse(self.speak('bad'))
        self.assertFalse(self.speak('bad'))
        self.assertEqual(self.audit.count(('bad', 'bad')), 1)
        self.cache.clear()
        self.assertFalse(self.speak('bad'))
        self.assertEqual(self.audit.count(('bad', 'bad')), 2)

    def test_clear_keeps_cache_marked_busy_until_native_open_drains(self):
        runner = threading.Thread(target=lambda: self.speak('slow'))
        runner.start()
        try:
            self.assertTrue(self.started.wait(1))
            self.cache.clear()
            self.assertFalse(self.cache.drained)
        finally:
            self.release.set()
            runner.join(2)
        self.assertTrue(self.cache._drained.wait(1))
        self.assertIn(('close', 'slow'), self.audit)

    def test_partial_audio_is_not_replayed_and_sink_stays_on_caller(self):
        output = []

        def sink(pcm, count):
            output.append((threading.get_ident(), list(pcm), count))
            return True

        self.assertTrue(self.speak('nl', 'partial', sink=sink))
        self.assertEqual(len(output), 8)
        self.assertTrue(all(owner == threading.get_ident() and count == 4 for owner, _, count in output))
        self.assertAlmostEqual(output[0][1][2], 0.3)

    def test_open_timeout_returns_without_emitting_late_audio(self):
        with patch('synthDrivers.phononLocal._tagged.OPEN_TIMEOUT', 0.06):
            start = time.monotonic()
            self.assertFalse(self.speak('slow'))
            self.assertLess(time.monotonic() - start, 0.4)
        self.release.set()
        self.assertTrue(self.speak('slow', 'retry'))
        self.assertNotIn(('speak', 'sample'), self.audit)

    def test_exact_base_missing_untagged_and_primary(self):
        catalogue = {key: types.SimpleNamespace(id=key, language=locale) for key, locale in
                     (('a', 'en_US'), ('b', 'en_GB'), ('c', 'it_IT'), ('f', 'fr_FR'), ('n', 'nb_NO'))}
        mappings = {'en': 'a', 'en_gb': 'b', 'fr': 'f', 'it': 'c', 'nl': 'missing', 'sv': 'a', 'nb': 'n'}
        resolve = lambda tag: resolve_voice(tag, 'it_IT', catalogue, mappings)
        self.assertEqual(resolve('en-GB').id, 'b')
        self.assertEqual(resolve('en-AU').id, 'a')
        self.assertEqual(resolve('fr').id, 'f')
        self.assertEqual(resolve('no-NO').id, 'n')
        for tag in (None, 'it', 'it-IT', 'nl-NL', 'sv', 'x-unknown'):
            self.assertIsNone(resolve(tag))

    def test_settings_preserve_previous_fallback_and_reject_bad_mappings(self):
        section = {'fallbackVoice': 'Asma'}
        with patch.dict(fixture.config.conf, {'phononLocalEngine': section}):
            _settings.save_tagged_voices({'fr': 'Elodie-Rose', 'not valid': 'x', 'sv': None})
            self.assertEqual(_settings.tagged_voices(), {'fr': 'Elodie-Rose'})
            self.assertEqual(_settings.fallback_voice(), 'Asma')
            section['taggedVoices'] = '[[['
            self.assertEqual(_settings.tagged_voices(), {})
