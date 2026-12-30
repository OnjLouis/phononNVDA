# SPDX-License-Identifier: GPL-2.0-or-later
"""Serialized access to Phonon's C API; no network or audio-device access."""
import ctypes as C
import os
from pathlib import Path
import platform
import re
import sys
import tempfile
import threading

from logHandler import log
from . import _imports, _language_packs, _linux_gpu
from ._status_numbers import prompt as status_number_prompt
from ._key_names import key_name
from ._voice_languages import LANGUAGES as VOICE_LOCALES, MODEL_GROUPS, normalise

SAMPLE_RATE = 24000
MAX_INPUT = 4096
UNIT_CPU = 0
UNIT_VULKAN = 3
LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800
PF_AVX2_INSTRUCTIONS_AVAILABLE = 40
BASE_LANGUAGES = frozenset(("en", "fr", "de", "es", "pt"))
MODEL_WARMUP = {
    "ar": "\u0646\u0639\u0645", "fi": "Hei", "hi": "\u0939\u093e\u0901", "it": "Ciao",
    "ja": "\u306f\u3044", "ko": "\uc548\ub155", "no": "Hei", "nl": "Hallo", "pl": "Tak", "sv": "Hej",
}
LANGUAGES = BASE_LANGUAGES | MODEL_WARMUP.keys()
MODEL = Path(__file__).resolve().parents[2] / "data" / "phonon"
BIN = Path(__file__).resolve().parent / "bin"
WINDOWS = sys.platform == "win32"
LINUX = sys.platform == "linux"
NATIVE_LIBRARY = BIN / ("libptts_ffi.so" if LINUX else "ptts_ffi.dll")
ARM_WORKER = BIN / "arm64" / "phononNvdaHost.exe"
ARM_CPU = "CPU (ARM64)"
LINUX_GPU_WORKER = BIN / "phonon-gpu-host"
FRAME = C.CFUNCTYPE(C.c_bool, C.POINTER(C.c_float), C.c_size_t, C.c_void_p)
ADAPTER = C.CFUNCTYPE(None, C.c_void_p, C.c_char_p, C.c_void_p)
ADAPTER_ID_BYTES = 16
_EMPTY_SPEECH = "nothing to synthesize: the text is empty"
# At low punctuation levels a file extension can reach the driver without its dot.
_PORTUGUESE_FILE_END = re.compile(
    r"(?<!\S)(txt|docx|jpg)(?=[ \t]*(?:[.!?]?[ \t]*$)|[ \t]+[0-9]+[ \t]+de[ \t]+[0-9]+\b)",
    re.IGNORECASE | re.ASCII,
)
_PORTUGUESE_SENTENCE_DIGIT = re.compile(
    r"\b[0-9]+[^\S\r\n]+(?i:de)[^\S\r\n]+[0-9]+\b"
    r"|(\A\s*|(?<!\S)[^\W\d_]+[^\S\r\n]+)([0-9])(?=\.(?:\s|$)|\s*$)"
)
_VULKAN_FAILURE_CODES = ("ERROR_DEVICE_LOST", "ERROR_OUT_OF_DEVICE_MEMORY", "ERROR_OUT_OF_HOST_MEMORY")
_DLL = None
_DLL_LOCK = threading.Lock()
_VULKAN = None
_GPU_INIT_LOCK = threading.Lock()
_GPU_UNAVAILABLE = set()
_GPU_STARTUP_QUARANTINED = threading.Event()
_GPU_STARTUP_STATE_LOCK = threading.Lock()
_GPU_RETIRED_WORKERS = set()


def gpu_startup_allowed():
    return not _GPU_STARTUP_QUARANTINED.is_set()


def quarantine_gpu_startup(worker):
    with _GPU_STARTUP_STATE_LOCK:
        _GPU_RETIRED_WORKERS.intersection_update({old for old in _GPU_RETIRED_WORKERS if old.is_alive()})
        _GPU_RETIRED_WORKERS.add(worker)
        _GPU_STARTUP_QUARANTINED.set()


def prepare_gpu_retry(adapter):
    """Clear a completed GPU failure for a user-requested synth reload."""
    if not _GPU_INIT_LOCK.acquire(blocking=False):
        return False
    try:
        with _GPU_STARTUP_STATE_LOCK:
            # The old worker can still be freeing a handle after releasing the init lock.
            if any(worker.is_alive() for worker in _GPU_RETIRED_WORKERS):
                return False
            _GPU_RETIRED_WORKERS.clear()
            _GPU_UNAVAILABLE.difference_update({key for key in _GPU_UNAVAILABLE if key[1] == adapter})
            _GPU_STARTUP_QUARANTINED.clear()
            return True
    finally:
        _GPU_INIT_LOCK.release()


def _vulkan_loader():
    global _VULKAN
    if _VULKAN is None:
        loader = Path(os.environ['SystemRoot']) / 'System32' / 'vulkan-1.dll'
        _VULKAN = C.WinDLL(str(loader), winmode=LOAD_LIBRARY_SEARCH_SYSTEM32)
    return _VULKAN


class NativeError(RuntimeError):
    pass


class _GpuSpeechError(NativeError):
    pass


class Result(C.Structure):
    _fields_ = [("frames", C.c_uint32), ("samples", C.c_size_t),
                ("ttfa_ms", C.c_double), ("total_ms", C.c_double)]


def windows_incompatibility():
    if not WINDOWS:
        return None
    if C.sizeof(C.c_void_p) != 8:
        return "Phonon requires 64-bit NVDA; this process is 32-bit."
    if not C.windll.kernel32.IsProcessorFeaturePresent(PF_AVX2_INSTRUCTIONS_AVAILABLE):
        return "Windows reports that AVX2 instructions are unavailable."
    return None


def supported():
    if WINDOWS:
        return windows_incompatibility() is None
    return LINUX and C.sizeof(C.c_void_p) == 8 and platform.machine() in ("x86_64", "aarch64")


def available():
    return supported() and (not WINDOWS or (BIN / "libunwind.dll").is_file()) and all(
        path.is_file() for path in (NATIVE_LIBRARY, MODEL / "config.json", MODEL / "tokenizer.json", MODEL / "model.safetensors"))


def gpu_supported():
    """Whether this package can try a GPU here; not whether one works."""
    return WINDOWS or (LINUX and LINUX_GPU_WORKER.is_file())


def arm_worker():
    if WINDOWS and all(path.is_file() for path in (
        ARM_WORKER, ARM_WORKER.with_name("ptts_ffi.dll"), ARM_WORKER.with_name("libunwind.dll"),
    )):
        from ._arm_runtime import is_native_arm_host
        if is_native_arm_host():
            return ARM_WORKER
    return None


def cpu_mode(backend):
    if backend == ARM_CPU:
        return "arm64"
    if WINDOWS and backend == "CPU":
        from ._arm_runtime import native_machine, MACHINE_ARM64, MACHINE_X64
        return {MACHINE_ARM64: "x64-on-arm64", MACHINE_X64: "x64"}.get(native_machine())
    return None


def language(code):
    value = (code or "en").replace("-", "_").split("_", 1)[0].lower()
    if value == "nb":
        value = "no"
    return value if value in LANGUAGES else "en"


def _portuguese_file_prompt(text):
    def letters(match):
        return " ".join(key_name(char, "pt", None) for char in match[1].lower())

    spoken = _PORTUGUESE_FILE_END.sub(letters, text)
    return spoken if len(spoken) <= MAX_INPUT else text


def _portuguese_number_prompt(text):
    # The model can add a scale word to a bare final digit, even when it adds
    # the full stop itself. The first alternative preserves positional counts.
    def spell(match):
        prefix, digit = match.groups()
        if digit is None or prefix.strip().isupper():
            return match[0]
        return prefix + key_name(digit, "pt", None)

    rewritten = _PORTUGUESE_SENTENCE_DIGIT.sub(spell, text)
    return rewritten if len(rewritten) <= MAX_INPUT else text


def language_models(root):
    models = {}
    for code in MODEL_WARMUP:
        path = root / "models" / code
        if ((path / "config.json").is_file() and (path / "tokenizer.json").is_file()
                and any((path / name).is_file() for name in ("model.q8.gguf", "model.safetensors"))):
            models[code] = path
    try:
        downloaded = _language_packs.installed(_language_packs.model_root(), _language_packs.catalogue())
    except (OSError, ValueError, _language_packs.PackError):
        # Missing or invalid optional data must never disable the built-in voices.
        downloaded = {}
    models.update(downloaded)
    return models


def _library():
    global _DLL
    with _DLL_LOCK:
        if _DLL is not None:
            return _DLL
        if WINDOWS:
            with os.add_dll_directory(str(BIN)):
                library = C.CDLL(str(NATIVE_LIBRARY))
        else:
            library = C.CDLL(str(NATIVE_LIBRARY))
        for name, result, arguments in (
            ("ptts_new", C.c_void_p, [C.c_char_p, C.c_uint32, C.c_char_p]),
            ("ptts_new_vulkan", C.c_void_p, [C.c_char_p, C.c_char_p, C.c_char_p]),
            ("ptts_vulkan_adapters", C.c_bool, [ADAPTER, C.c_void_p]),
            ("ptts_vulkan_name", C.c_char_p, [C.c_void_p]),
            ("ptts_speak", C.c_bool, [C.c_void_p, C.c_char_p, FRAME, C.c_void_p, C.POINTER(Result)]),
            ("ptts_set_voice", C.c_bool, [C.c_void_p, C.c_char_p]),
            ("ptts_set_language", C.c_bool, [C.c_void_p, C.c_char_p]),
            ("ptts_set_temperature", C.c_bool, [C.c_void_p, C.c_float]),
            ("ptts_last_error", C.c_char_p, [C.c_void_p]),
            ("ptts_free", None, [C.c_void_p]),
        ):
            if LINUX and ("vulkan" in name):
                continue
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
        for name, arguments in (
            ("ptts_validate_imported_voice", [C.c_char_p, C.c_char_p, C.c_size_t]),
            ("ptts_set_imported_voice", [C.c_void_p, C.c_char_p, C.c_size_t]),
            ("ptts_add_voice", [C.c_void_p, C.c_char_p, C.c_char_p]),
        ):
            function = getattr(library, name, None)
            if function is not None:
                function.restype, function.argtypes = C.c_bool, arguments
        formatter = getattr(library, "ptts_format_english_notation", None)
        if formatter is not None:
            formatter.restype = C.c_size_t
            formatter.argtypes = [C.c_char_p, C.c_size_t, C.c_bool, C.c_void_p, C.c_size_t]
        french = getattr(library, "ptts_format_french_notation", None)
        if french is not None:
            french.restype = C.c_size_t
            french.argtypes = [C.c_char_p, C.c_size_t, C.c_void_p, C.c_size_t]
        # The DLL's shared worker pool outlives individual model handles.
        _DLL = library
        return library


def format_english_notation(text, british):
    return _format_notation(text, "ptts_format_english_notation", british)


def format_french_notation(text):
    return _format_notation(text, "ptts_format_french_notation")


def _format_notation(text, symbol, *options):
    try:
        formatter = getattr(_library(), symbol, None)
    except OSError:
        return text
    if formatter is None:
        return text
    data = text.encode("utf-8")
    output = C.create_string_buffer(256)
    length = formatter(data, len(data), *options, output, len(output))
    return output.raw[:length].decode("utf-8") if length else text


def _linux_gpu_adapters():
    worker = _linux_gpu.Runtime(LINUX_GPU_WORKER)
    try:
        found = worker.ptts_vulkan_adapters()
    finally:
        worker.close()
    if found is None:
        raise NativeError("Vulkan could not list graphics adapters.")
    labels = ((adapter_id.hex(), name.decode("utf-8", errors="replace").strip()) for adapter_id, name in found)
    return [(adapter_id, label) for adapter_id, label in labels if label]


def gpu_adapters():
    if not gpu_supported() or not supported() or not gpu_startup_allowed() or arm_worker():
        return []
    if LINUX:
        return _linux_gpu_adapters()
    _vulkan_loader()
    library = _library()
    adapters = []

    @ADAPTER
    def visit(adapter_id, name, user):
        label = (name or b"").decode("utf-8", errors="replace").strip()
        if adapter_id and label:
            adapters.append((C.string_at(adapter_id, ADAPTER_ID_BYTES).hex(), label))

    if not library.ptts_vulkan_adapters(visit, None):
        raise NativeError("Vulkan could not list graphics adapters.")
    return adapters


def import_locales(models):
    return tuple(code for code in _imports.LOCALES if language(code) in BASE_LANGUAGES or language(code) in models)


def import_model(locale, models):
    code = language(locale)
    if locale not in _imports.LOCALES:
        raise NativeError("Select a supported spoken language.")
    if code in BASE_LANGUAGES:
        return MODEL
    if code not in models:
        raise NativeError("Install the language pack before assigning this voice.")
    return models[code]


def validate_import(data, locale="en_US"):
    model = import_model(locale, language_models(MODEL))
    if LINUX:
        engine = Engine(model=model, locale=locale)
        try:
            if not engine._select_import("phonon-draft", data):
                raise NativeError("This voice is not compatible with the selected Phonon language model.")
        finally:
            engine.close()
        return
    validate = getattr(_library(), "ptts_validate_imported_voice", None)
    if validate is None or not validate(str(model).encode("utf-8"), data, len(data)):
        raise NativeError("This voice is not compatible with the selected Phonon language model.")


class Engine:
    _worker = None
    _temperature = None

    def __init__(self, model=MODEL, use_gpu=False, gpu_adapter="", locale="en", *, on_gpu_checked=None):
        self._owner = threading.get_ident()
        self._handle = None
        self._model = model
        self._gpu_key = (model, gpu_adapter)
        self._selected_import = None
        self._rejected_import = None
        self._locale = language(locale)
        self.backend = 'CPU'
        self.gpu_name = ""
        if not supported():
            raise NativeError("Phonon requires a supported 64-bit processor.")
        try:
            arm = arm_worker()
            if arm:
                from ._arm_runtime import Runtime
                if on_gpu_checked is not None and not on_gpu_checked():
                    raise NativeError("Phonon ARM startup was cancelled.")
                on_gpu_checked = None
                use_gpu = False
                transport = None
                try:
                    transport = self._dll = Runtime(arm)
                    self._open(model, UNIT_CPU)
                except (OSError, NativeError) as error:
                    if transport is not None:
                        transport.close()
                    log.info("Phonon ARM CPU unavailable; using the existing CPU runtime: %s", error)
                else:
                    self.backend = ARM_CPU
                    return
            self._dll = _library()
            if use_gpu and gpu_supported() and gpu_startup_allowed():
                with _GPU_INIT_LOCK:
                    if gpu_startup_allowed() and self._gpu_key not in _GPU_UNAVAILABLE:
                        try:
                            if LINUX:
                                self._worker = self._dll = _linux_gpu.Runtime(LINUX_GPU_WORKER)
                                # Vulkan can expose a CPU renderer even without a graphics card.
                                if not gpu_adapter and not self._worker.ptts_vulkan_adapters():
                                    raise NativeError("No compatible Vulkan graphics adapter.")
                            else:
                                _vulkan_loader()
                            self._open(model, UNIT_VULKAN, gpu_adapter)
                            self._prime_gpu()
                            self.backend = 'GPU (Vulkan)'
                        except (OSError, NativeError) as error:
                            self.close()
                            self._dll = _library()
                            _GPU_UNAVAILABLE.add(self._gpu_key)
                            log.info('Phonon GPU unavailable (%s); using CPU: %s',
                                     self.gpu_name or ('selected adapter' if gpu_adapter else 'automatic'), error)
                            self.gpu_name = ""
            if on_gpu_checked is not None and not on_gpu_checked():
                raise NativeError('Phonon GPU startup was cancelled.')
            if not self._handle:
                self._open(model, UNIT_CPU)
        except BaseException:
            self.close()
            raise

    def _error(self):
        detail = self._dll.ptts_last_error(self._handle)
        return detail.decode('utf-8', errors='replace')[:512] if detail else 'Unknown native engine error'

    def _open(self, model, unit, adapter=""):
        path = str(model).encode("utf-8")
        locale = self._locale.encode("ascii")
        if unit == UNIT_VULKAN:
            self._handle = self._dll.ptts_new_vulkan(path, locale, bytes.fromhex(adapter) if adapter else None)
        else:
            self._handle = self._dll.ptts_new(path, unit, locale)
        if not self._handle:
            raise NativeError('Phonon could not load its bundled model: ' + self._error())
        if unit == UNIT_VULKAN:
            self.gpu_name = (self._dll.ptts_vulkan_name(self._handle) or b"").decode("utf-8", errors="replace")

    def _prime_gpu(self):
        # Validate real synthesis on the worker before choosing a GPU for speech.
        samples = 0
        @FRAME
        def discard(pcm, count, user):
            nonlocal samples
            samples += count
            return True
        result = Result()
        sample = MODEL_WARMUP.get(self._locale, "A").encode("utf-8")
        if not self._dll.ptts_speak(self._handle, sample, discard, None, C.byref(result)):
            raise NativeError('GPU synthesis is unavailable: ' + self._error())
        if not samples:
            raise NativeError('GPU initialization produced no audio.')

    def _check_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("Phonon's engine must be used only by its speech worker.")

    def _select_voice(self, voice):
        if _imports.is_imported(voice):
            if self._selected_import == voice:
                return
            if self._rejected_import != voice:
                try:
                    data = _imports.read_voice(_imports.profile_root(), voice)
                    if self._select_import(voice, data):
                        self._selected_import = voice
                        return
                except (OSError, ValueError):
                    pass
                self._rejected_import = voice
                log.warning("An imported Phonon voice is unavailable; using a factory voice for this request.")
            voice = next((names[0] for code, names in MODEL_GROUPS.items() if language(code) == self._locale), "Freya")
        self._selected_import = None
        if not self._dll.ptts_set_voice(self._handle, voice.encode("utf-8")):
            raise NativeError("Phonon could not select the requested voice.")

    def _select_import(self, name, data):
        if LINUX:
            add = getattr(self._dll, "ptts_add_voice", None)
            if add is None:
                return False
            encoded = name.encode("ascii")
            with tempfile.TemporaryDirectory(prefix="phonon-voice-") as directory:
                path = Path(directory) / "voice.safetensors"
                path.write_bytes(data)
                return bool(add(self._handle, encoded, os.fsencode(path))
                            and self._dll.ptts_set_voice(self._handle, encoded))
        select = getattr(self._dll, "ptts_set_imported_voice", None)
        return select is not None and select(self._handle, data, len(data))

    def _continue_on_cpu(self, error):
        """Replace a Linux GPU engine that failed after startup, keeping speech available."""
        # A native error can contain request text, so only the kind of failure is logged.
        log.warning("Phonon GPU speech failed (%s); continuing on the CPU.", type(error).__name__)
        self.close()
        _GPU_UNAVAILABLE.add(self._gpu_key)
        self._dll = _library()
        self._selected_import = self._rejected_import = None
        self.backend = "CPU"
        self.gpu_name = ""
        self._open(self._model, UNIT_CPU)
        if self._temperature is not None:
            self.set_temperature(self._temperature)

    def set_temperature(self, temperature):
        self._check_owner()
        if self._worker is not None:
            self._temperature = temperature
            try:
                self._set_temperature(temperature)
            except _linux_gpu.WorkerError as error:
                self._continue_on_cpu(error)
            return
        self._set_temperature(temperature)

    def _set_temperature(self, temperature):
        if not self._handle or not self._dll.ptts_set_temperature(self._handle, temperature):
            raise NativeError("Phonon could not set voice variation.")

    def speak(self, text, voice, locale, cancel, sink, *, draft=None):
        self._check_owner()
        if self._worker is not None:
            try:
                return self._speak(text, voice, locale, cancel, sink, draft)
            except (_linux_gpu.WorkerError, _GpuSpeechError) as error:
                # Repeating the utterance is better than losing the rest of it.
                self._continue_on_cpu(error)
        return self._speak(text, voice, locale, cancel, sink, draft)

    def _speak(self, text, voice, locale, cancel, sink, draft):
        if cancel.is_set():
            return None
        if not self._handle or not text or len(text) > MAX_INPUT or "\0" in text:
            raise NativeError("The Phonon speech request is invalid.")
        if draft is None:
            self._select_voice(voice)
        else:
            self._selected_import = None
            if not self._select_import("phonon-draft", draft):
                raise NativeError("Phonon could not preview the selected voice.")
        code = language(locale)
        if WINDOWS or code == "fr":
            text = status_number_prompt(text, code, VOICE_LOCALES.get(normalise(voice), locale))
        if code == "pt":
            text = _portuguese_file_prompt(text)
            text = _portuguese_number_prompt(text)
        elif code == "en":
            region = (locale or "").replace("_", "-").lower()
            if region == "en-gb" or (region == "en" and VOICE_LOCALES.get(normalise(voice)) == "en_GB"):
                code = "en-gb"
        if not self._dll.ptts_set_language(self._handle, code.encode("ascii")):
            raise NativeError("Phonon could not select the requested language.")
        failure = []

        @FRAME
        def callback(pcm, count, user):
            if cancel.is_set():
                return False
            try:
                return bool(sink(pcm, count)) and not cancel.is_set()
            except Exception as error:
                failure.append(error)
                return False

        result = Result()
        success = self._dll.ptts_speak(self._handle, text.encode("utf-8"), callback, None, C.byref(result))
        if failure:
            raise failure[0]
        if not success and not cancel.is_set():
            detail = self._error()
            if detail == _EMPTY_SPEECH and not result.samples:
                # Some punctuation and emoji disappear during native normalization.
                return result
            # Native error strings can contain request text; log only known status codes.
            status = next((code for code in _VULKAN_FAILURE_CODES if code in detail), None)
            suffix = f": {status}" if status else ""
            kind = NativeError if self._worker is None else _GpuSpeechError
            raise kind(f"Phonon could not generate this utterance ({self.backend}{suffix}).")
        return result

    def close(self):
        self._check_owner()
        if self._handle:
            self._dll.ptts_free(self._handle)
            self._handle = None
        if self._worker is not None:
            self._worker.close()
            self._worker = None
