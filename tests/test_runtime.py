import ctypes as C
import threading
import unittest
from unittest.mock import patch

from test_driver import driver_module
from synthDrivers.phononLocal import _runtime as runtime


class DLL:
    def __init__(self): self.delivered = 0
    def ptts_set_voice(self, *args): return True
    def ptts_set_language(self, *args): return True
    def ptts_speak(self, handle, text, callback, user, result):
        pcm = (C.c_float * 4)(0.1, -0.1, 0.1, -0.1)
        self.delivered += bool(callback(pcm, 4, None))
        return True


class RejectingDLL(DLL):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def ptts_speak(self, *args):
        return False

    def ptts_last_error(self, handle):
        return self.error


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.engine = runtime.Engine.__new__(runtime.Engine)
        self.engine._owner = threading.get_ident()
        self.engine._handle = 1
        self.engine._dll = DLL()
        self.engine.backend = "GPU (Vulkan)"

    def test_c_bool_and_result_match_the_native_header(self):
        self.assertEqual(C.sizeof(C.c_bool), 1)
        if C.sizeof(C.c_void_p) == 8:
            self.assertEqual(C.sizeof(runtime.Result), 32)
            self.assertEqual(runtime.Result.samples.offset, 8)

    def test_pre_cancelled_request_never_enters_native_code(self):
        cancel = threading.Event(); cancel.set()
        self.assertIsNone(self.engine.speak('hello', 'Freya', 'en', cancel, lambda *a: True))
        self.assertEqual(self.engine._dll.delivered, 0)

    def test_callback_exception_returns_through_python_not_the_c_boundary(self):
        def fail(*args): raise ValueError('fixture failure')
        with self.assertRaisesRegex(ValueError, 'fixture failure'):
            self.engine.speak('hello', 'Freya', 'en', threading.Event(), fail)
        self.assertEqual(self.engine._dll.delivered, 0)

    def test_invalid_strings_are_rejected_before_c_string_conversion(self):
        for text in ('', '\0', 'x' * (runtime.MAX_INPUT + 1)):
            with self.subTest(length=len(text)), self.assertRaises(runtime.NativeError):
                self.engine.speak(text, 'Freya', 'en', threading.Event(), lambda *a: True)

    def test_native_empty_normalization_is_a_silent_success(self):
        self.engine._dll = RejectingDLL(b"nothing to synthesize: the text is empty")
        with patch.object(self.engine._dll, "ptts_speak", wraps=self.engine._dll.ptts_speak) as speak:
            result = self.engine.speak("\U0001f44d", "Freya", "en", threading.Event(), self.fail)
            self.assertEqual(result.samples, 0)
            speak.assert_called_once()

    def test_genuine_native_failure_does_not_log_speech_text(self):
        self.engine._dll = RejectingDLL(b"vulkan: queue submission: ERROR_DEVICE_LOST private input")
        with self.assertRaises(runtime.NativeError) as caught:
            self.engine.speak("private input", "Freya", "en", threading.Event(), self.fail)
        message = str(caught.exception)
        self.assertIn("GPU (Vulkan)", message)
        self.assertIn("ERROR_DEVICE_LOST", message)
        self.assertNotIn("private input", message)

    def test_other_native_argument_errors_are_not_ignored(self):
        self.engine._dll = RejectingDLL(b"nothing to synthesize: the text is too large")
        with self.assertRaises(runtime.NativeError):
            self.engine.speak("hello", "Freya", "en", threading.Event(), self.fail)

    def test_other_threads_cannot_use_or_free_the_handle(self):
        errors = []
        def wrong_thread():
            try: self.engine.close()
            except RuntimeError as error: errors.append(error)
        worker = threading.Thread(target=wrong_thread)
        worker.start(); worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)

    def test_region_codes_and_unknown_language_fallback(self):
        self.assertEqual(runtime.language('fr-FR'), 'fr')
        self.assertEqual(runtime.language('pt_BR'), 'pt')
        self.assertEqual(runtime.language('unknown'), 'en')

    def test_speech_uses_british_locale_only_for_english_requests(self):
        for voice, locale, expected in (
            ("Freya", "en", b"en-gb"), ("Juniper", "en", b"en"),
            ("Freya", "nl", b"nl"), ("Freya", "ar", b"ar"),
            ("imported-demo", "en_GB", b"en-gb"), ("Juniper", "en_US", b"en"),
        ):
            with self.subTest(voice=voice, locale=locale), \
                 patch.object(self.engine, "_select_voice"), \
                 patch.object(self.engine._dll, "ptts_set_language", return_value=True) as native:
                self.engine.speak("105", voice, locale, threading.Event(), lambda *a: True)
                native.assert_called_once_with(1, expected)

    def test_english_numbers_are_left_to_the_native_locale_rules(self):
        source = "Day 356, week 52 of 2026, remaining days 9."
        for locale in ("en_GB", "en_US", "de", "sv"):
            with self.subTest(locale=locale), \
                 patch.object(self.engine._dll, "ptts_speak", wraps=self.engine._dll.ptts_speak) as native:
                self.engine.speak(source, "Freya", locale, threading.Event(), lambda *a: True)
                self.assertEqual(native.call_args.args[1], source.encode("utf-8"))

    def test_portuguese_file_suffix_without_dot(self):
        for source, expected in (
            ("t\u00e1ticas txt", "t\u00e1ticas t\u00ea xis t\u00ea"),
            ("regras TXT", "regras t\u00ea xis t\u00ea"),
            ("lista de compras txt  523 de 602", "lista de compras t\u00ea xis t\u00ea  523 de 602"),
            ("foto jpg", "foto jota p\u00ea g\u00ea"),
            ("leiame docx", "leiame d\u00ea \u00f3 c\u00ea xis"),
            ("t\u00e1ticas.txt", "t\u00e1ticas.txt"),
            ("txt em contexto", "txt em contexto"),
            ("notas txt2", "notas txt2"),
            ("m\u00fasica mp3", "m\u00fasica mp3"),
        ):
            for locale in ("pt", "pt_BR", "en"):
                with self.subTest(locale=locale, source=source), \
                     patch.object(self.engine._dll, "ptts_speak", wraps=self.engine._dll.ptts_speak) as native:
                    self.engine.speak(source, "Rafaela", locale, threading.Event(), lambda *a: True)
                    self.assertEqual(native.call_args.args[1], (source if locale == "en" else expected).encode("utf-8"))

    def test_portuguese_sentence_ending_digits_are_spoken_as_words(self):
        for source, expected in (
            ("Mentor virou 5.", "Mentor virou cinco."),
            ("Mentor virou 3", "Mentor virou tr\u00eas"),
            ("A resposta \u00e9 7.", "A resposta \u00e9 sete."),
            ("Nuno joga a pe\u00e7a 3. Nuno perde 1 ponto, tem agora 6.",
             "Nuno joga a pe\u00e7a tr\u00eas. Nuno perde 1 ponto, tem agora seis."),
            ("3.", "tr\u00eas."),
            ("Mentor virou 3!", "Mentor virou 3!"),
            ("Andar 3.5.", "Andar 3.5."),
            ("Total 1.234.", "Total 1.234."),
            ("Custa R$ 3.", "Custa R$ 3."),
            ("Custa 3,25.", "Custa 3,25."),
            ("Modelo X-3.", "Modelo X-3."),
            ("USD 3.", "USD 3."),
            ("Penso em 3 pessoas", "Penso em 3 pessoas"),
            ("Thunderbird  27 de 39", "Thunderbird  27 de 39"),
            ("Google Chrome 4 de 12", "Google Chrome 4 de 12"),
            ("Dropbox  3 de 7", "Dropbox  3 de 7"),
            ("3 DE 7. Mentor virou 5.", "3 DE 7. Mentor virou cinco."),
        ):
            for locale in ("pt_BR", "pt-PT", "pt"):
                with self.subTest(locale=locale, source=source), \
                     patch.object(self.engine._dll, "ptts_speak", wraps=self.engine._dll.ptts_speak) as native:
                    self.engine.speak(source, "Rafaela", locale, threading.Event(), lambda *a: True)
                    self.assertEqual(native.call_args.args[1], expected.encode("utf-8"))

    def test_portuguese_number_workaround_does_not_touch_other_languages(self):
        for locale in sorted(runtime.LANGUAGES - {"pt"}) + ["en_GB", "en_US"]:
            with self.subTest(locale=locale), \
                 patch.object(self.engine._dll, "ptts_speak", wraps=self.engine._dll.ptts_speak) as native:
                self.engine.speak("Mentor virou 3.", "Rafaela", locale, threading.Event(), lambda *a: True)
                self.assertEqual(native.call_args.args[1], b"Mentor virou 3.")

    def test_temperature_uses_the_handle_and_rejects_native_failure(self):
        with patch.object(self.engine._dll, 'ptts_set_temperature', return_value=True, create=True) as set_value:
            self.engine.set_temperature(0.7)
            set_value.assert_called_once_with(self.engine._handle, 0.7)
            set_value.return_value = False
            with self.assertRaisesRegex(runtime.NativeError, "variation"):
                self.engine.set_temperature(-1)


class InitializingDLL(DLL):
    def __init__(self, handles=(1,), warm_success=True):
        super().__init__()
        self.handles = iter(handles)
        self.units, self.freed = [], []
        self.adapter_ids = []
        self.warm_success = warm_success

    def ptts_new(self, model, unit, locale):
        self.units.append(unit)
        return next(self.handles)

    def ptts_new_vulkan(self, model, locale, adapter_id):
        self.adapter_ids.append(adapter_id)
        return self.ptts_new(model, 3, locale)

    def ptts_vulkan_name(self, handle): return b"Fixture GPU"

    def ptts_last_error(self, handle): return b'fixture backend unavailable'
    def ptts_free(self, handle): self.freed.append(handle)
    def ptts_speak(self, *args):
        if not self.warm_success:
            return False
        return super().ptts_speak(*args)


class BackendTests(unittest.TestCase):
    def setUp(self):
        state = patch.object(runtime, '_GPU_UNAVAILABLE', set())
        state.start()
        self.addCleanup(state.stop)

    def open(self, dll, gpu=False, loader_error=None, adapter="", on_gpu_checked=None):
        with patch.object(runtime, 'supported', return_value=True), \
                patch.object(runtime, '_library', return_value=dll), \
                patch.object(runtime, '_vulkan_loader', side_effect=loader_error) as loader:
            engine = runtime.Engine(use_gpu=gpu, gpu_adapter=adapter, on_gpu_checked=on_gpu_checked)
        self.addCleanup(engine.close)
        return engine, loader

    def test_cpu_default_does_not_load_gpu_driver(self):
        dll = InitializingDLL()
        engine, loader = self.open(dll)
        self.assertEqual(dll.units, [0])
        self.assertEqual(engine.backend, 'CPU')
        loader.assert_not_called()

    def test_gpu_is_validated_without_playing_its_warmup(self):
        dll = InitializingDLL()
        engine, loader = self.open(dll, gpu=True)
        self.assertEqual(dll.units, [3])
        self.assertEqual(engine.backend, 'GPU (Vulkan)')
        self.assertEqual(dll.delivered, 1)
        loader.assert_called_once_with()

    def test_gpu_initialization_failure_falls_back_to_cpu(self):
        dll = InitializingDLL(handles=(0, 2))
        engine, _ = self.open(dll, gpu=True)
        self.assertEqual(dll.units, [3, 0])
        self.assertEqual(engine.backend, 'CPU')

    def test_failed_gpu_warmup_frees_handle_before_cpu_fallback(self):
        dll = InitializingDLL(handles=(1, 2), warm_success=False)
        engine, _ = self.open(dll, gpu=True)
        self.assertEqual(dll.units, [3, 0])
        self.assertEqual(dll.freed, [1])
        self.assertEqual(engine.backend, 'CPU')

    def test_gpu_check_finishes_before_cpu_model_load(self):
        dll = InitializingDLL(handles=(0, 2))

        def finish():
            self.assertEqual(dll.units, [runtime.UNIT_VULKAN])
            return True

        engine, _ = self.open(dll, gpu=True, on_gpu_checked=finish)
        self.assertEqual(engine.backend, 'CPU')

    def test_retired_engine_frees_its_gpu_handle_without_loading_cpu(self):
        dll = InitializingDLL()
        with self.assertRaisesRegex(runtime.NativeError, 'startup was cancelled'):
            self.open(dll, gpu=True, on_gpu_checked=lambda: False)
        self.assertEqual(dll.units, [runtime.UNIT_VULKAN])
        self.assertEqual(dll.freed, [1])

    def test_missing_vulkan_loader_does_not_prevent_cpu_speech(self):
        dll = InitializingDLL()
        engine, _ = self.open(dll, gpu=True, loader_error=OSError('fixture missing loader'))
        self.assertEqual(dll.units, [0])
        self.assertEqual(engine.backend, 'CPU')

    def test_quarantined_startup_bypasses_vulkan_even_with_init_lock_held(self):
        dll = InitializingDLL()
        quarantine = threading.Event()
        quarantine.set()
        with (patch.object(runtime, "_GPU_STARTUP_QUARANTINED", quarantine),
              patch.object(runtime, "_GPU_INIT_LOCK") as gpu_lock):
            engine, loader = self.open(dll, gpu=True)
            gpu_lock.__enter__.assert_not_called()
        self.assertEqual(dll.units, [0])
        self.assertEqual(engine.backend, "CPU")
        loader.assert_not_called()

    def test_cpu_failure_retains_the_native_error(self):
        with patch.object(runtime, 'supported', return_value=True), \
                patch.object(runtime, '_library', return_value=InitializingDLL(handles=(0,))):
            with self.assertRaisesRegex(runtime.NativeError, 'fixture backend unavailable'):
                runtime.Engine()

    def test_unavailable_gpu_is_logged_once_and_not_retried(self):
        dll = InitializingDLL(handles=(0, 2, 3))
        with patch.object(runtime.log, 'info') as info, patch.object(runtime.log, 'warning') as warning:
            first, _ = self.open(dll, gpu=True)
            second, loader = self.open(dll, gpu=True)
        self.assertEqual((first.backend, second.backend), ('CPU', 'CPU'))
        self.assertEqual(dll.units, [3, 0, 0])
        loader.assert_not_called()
        info.assert_called_once()
        warning.assert_not_called()

    def test_explicit_gpu_failure_does_not_poison_other_adapters(self):
        dll = InitializingDLL(handles=(0, 1, 2))
        first, _ = self.open(dll, gpu=True, adapter="ab" * 16)
        second, _ = self.open(dll, gpu=True, adapter="cd" * 16)
        self.assertEqual(dll.adapter_ids, [b"\xab" * 16, b"\xcd" * 16])
        self.assertEqual((first.backend, second.backend), ("CPU", "GPU (Vulkan)"))
        self.assertEqual(second.gpu_name, "Fixture GPU")

    def test_manual_retry_clears_only_the_selected_adapter_after_native_setup(self):
        adapter, other = "ab" * 16, "cd" * 16
        other_failure = (runtime.MODEL, other)
        runtime._GPU_UNAVAILABLE.add(other_failure)
        dll = InitializingDLL(handles=(0, 1, 2))
        first, _ = self.open(dll, gpu=True, adapter=adapter)
        self.assertEqual(first.backend, "CPU")
        with runtime._GPU_INIT_LOCK:
            self.assertFalse(runtime.prepare_gpu_retry(adapter))
        self.assertIn((runtime.MODEL, adapter), runtime._GPU_UNAVAILABLE)
        self.assertTrue(runtime.prepare_gpu_retry(adapter))
        retried, _ = self.open(dll, gpu=True, adapter=adapter)
        self.assertEqual(retried.backend, "GPU (Vulkan)")
        self.assertEqual(runtime._GPU_UNAVAILABLE, {other_failure})


if __name__ == '__main__': unittest.main()
