# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux GPU worker's transport and recovery, against a scripted worker process."""
import ctypes as C
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import test_driver  # noqa: F401
from synthDrivers.phononLocal import _linux_gpu, _runtime as runtime

WORKER = r'''
import os, struct, sys, time
MODE = os.environ.get("PHONON_TEST_WORKER", "")
source, sink = sys.stdin.buffer, sys.stdout.buffer
def read(count):
    data = source.read(count)
    if len(data) < count:
        sys.exit(0)
    return data
def send(kind, body=b""):
    sink.write(struct.pack("<BI", kind, len(body)) + body)
    sink.flush()
spoken = 0
while True:
    command, length = struct.unpack("<BI", read(5))
    if command == 6 and spoken and MODE == "hang-before-read":
        time.sleep(60)
    body = read(length)
    if command == 7:
        if MODE != "software-only":
            send(3, b"\xab" * 16 + b"Fixture GPU ")
        send(1)
    elif command == 1:
        if MODE == "no-device":
            send(2, b"vulkan: no physical devices found")
        else:
            send(1, b"Fixture GPU")
    elif command == 6:
        spoken += 1
        if spoken > 1 and MODE == "crash":
            os._exit(1)
        if spoken > 1 and MODE == "hang":
            time.sleep(60)
        if spoken > 1 and MODE == "device-lost":
            send(2, b"vulkan: ERROR_DEVICE_LOST " + body)
            continue
        if body == b"empty":
            send(2, b"nothing to synthesize: the text is empty")
            continue
        frames = 0
        for frame in range(3):
            send(3, struct.pack("<2f", 0.25, 0.5))
            frames += 1
            if read(1) != b"\1":
                break
        send(4, struct.pack("<IQdd", frames, frames * 2, 1.0, 2.0))
    else:
        send(1)
'''


class CpuLibrary:
    """Stands in for the in-process library, which only the CPU uses."""

    def __init__(self):
        self.calls = []

    def ptts_new(self, model, unit, locale):
        self.calls.append(("new", unit))
        return 1

    def ptts_set_temperature(self, handle, value):
        self.calls.append(("temperature", value))
        return True

    def ptts_set_voice(self, handle, name):
        return True

    def ptts_set_language(self, handle, locale):
        return True

    def ptts_speak(self, handle, text, callback, user, output):
        self.calls.append(("speak", text))
        return callback((C.c_float * 1)(0.0), 1, None)

    def ptts_last_error(self, handle):
        return b""

    def ptts_free(self, handle):
        self.calls.append(("free",))


@unittest.skipUnless(sys.platform == "linux", "Linux GPU worker")
class LinuxGpuTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.worker = Path(directory.name) / "phonon-gpu-host"
        self.worker.write_text(WORKER)
        self.cpu = CpuLibrary()
        for target, name, value in (
            (_linux_gpu, "LOADER", sys.executable), (runtime, "LINUX_GPU_WORKER", self.worker),
            (runtime, "_GPU_UNAVAILABLE", set()), (runtime, "supported", lambda: True),
            (runtime, "_library", lambda: self.cpu), (_linux_gpu, "RESPONSE_TIMEOUT", 0.3),
            (runtime, "_GPU_STARTUP_QUARANTINED", threading.Event()),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def open(self, mode="", **kwargs):
        with patch.dict("os.environ", {"PHONON_TEST_WORKER": mode, "LD_LIBRARY_PATH": "/nonexistent"}):
            engine = runtime.Engine(use_gpu=True, **kwargs)
        self.addCleanup(engine.close)
        return engine

    def speak(self, engine, text="hello", stop_after=None):
        cancel, delivered = threading.Event(), []

        def sink(pcm, count):
            delivered.extend(pcm[:count])
            if stop_after is not None and len(delivered) >= stop_after:
                cancel.set()
            return True

        return engine.speak(text, "Freya", "en_GB", cancel, sink), delivered

    def test_gpu_speech_runs_in_the_worker(self):
        engine = self.open()
        self.assertEqual((engine.backend, engine.gpu_name), ("GPU (Vulkan)", "Fixture GPU"))
        engine.set_temperature(0.3)
        result, delivered = self.speak(engine)
        self.assertEqual(delivered, [0.25, 0.5] * 3)
        self.assertEqual((result.frames, result.samples), (3, 6))
        process = engine._worker._process
        engine.close()
        self.assertEqual(process.returncode, 0)
        self.assertEqual(self.cpu.calls, [])

    def test_the_hosts_drivers_do_not_inherit_loader_variables(self):
        with patch.dict("os.environ", {"LD_LIBRARY_PATH": "/x", "LD_PRELOAD": "y", "XDG_CACHE_HOME": "/z"}):
            environment = _linux_gpu._environment()
        self.assertNotIn("LD_LIBRARY_PATH", environment)
        self.assertNotIn("LD_PRELOAD", environment)
        self.assertEqual(environment["XDG_CACHE_HOME"], "/z")

    def test_cancellation_stops_generation_and_keeps_the_worker(self):
        engine = self.open()
        _, delivered = self.speak(engine, stop_after=2)
        self.assertEqual(len(delivered), 2)
        self.assertEqual(len(self.speak(engine)[1]), 6)
        self.assertEqual(engine.backend, "GPU (Vulkan)")

    def test_empty_speech_is_silent_and_not_a_gpu_failure(self):
        engine = self.open()
        self.assertEqual(self.speak(engine, "empty")[1], [])
        self.assertEqual(engine.backend, "GPU (Vulkan)")

    def test_unavailable_gpu_falls_back_to_the_cpu(self):
        engine = self.open("no-device")
        self.assertEqual((engine.backend, engine.gpu_name, engine._worker), ("CPU", "", None))
        self.assertEqual(self.cpu.calls, [("new", runtime.UNIT_CPU)])

    def test_software_only_vulkan_is_not_selected_as_a_gpu(self):
        engine = self.open("software-only")
        self.assertEqual((engine.backend, engine.gpu_name, engine._worker), ("CPU", "", None))

    def test_stalled_input_pipe_falls_back_even_for_a_large_request(self):
        import fcntl
        engine = self.open("hang-before-read")
        process = engine._worker._process
        fcntl.fcntl(process.stdin.fileno(), fcntl.F_SETPIPE_SZ, 4096)
        # Bound even a regression in the timeout itself.
        watchdog = threading.Timer(3, process.kill)
        watchdog.start()
        try:
            text = "\u3042" * runtime.MAX_INPUT
            self.assertEqual(self.speak(engine, text)[1], [0.0])
            self.assertFalse(watchdog.finished.is_set())
            self.assertEqual(engine.backend, "CPU")
            self.assertIsNotNone(process.poll())
        finally:
            watchdog.cancel()

    def test_missing_loader_or_worker_falls_back_to_the_cpu(self):
        with patch.object(_linux_gpu, "LOADER", "/nonexistent/ld.so"):
            self.assertEqual(self.open().backend, "CPU")
        self.worker.unlink()
        self.assertFalse(runtime.gpu_supported())
        with patch.object(_linux_gpu, "Runtime") as started:
            self.assertEqual(self.open().backend, "CPU")
            started.assert_not_called()

    def test_failure_after_startup_repeats_the_utterance_on_the_cpu(self):
        for mode in ("crash", "hang", "device-lost"):
            with self.subTest(mode=mode), patch.object(runtime.log, "warning") as warning:
                self.cpu.calls.clear()
                runtime._GPU_UNAVAILABLE.clear()
                engine = self.open(mode)
                self.assertEqual(engine.backend, "GPU (Vulkan)")
                engine.set_temperature(0.7)
                process = engine._worker._process
                self.assertEqual(self.speak(engine, "private words")[1], [0.0])
                self.assertEqual((engine.backend, engine.gpu_name, engine._worker), ("CPU", "", None))
                self.assertEqual(self.cpu.calls, [
                    ("new", runtime.UNIT_CPU), ("temperature", 0.7), ("speak", b"private words")])
                self.assertIsNotNone(process.poll())
                self.assertNotIn("private words", str(warning.call_args))
                # The status then offers Retry GPU, which clears this.
                self.assertIn(engine._gpu_key, runtime._GPU_UNAVAILABLE)
                engine.close()

    def test_an_audio_error_is_not_mistaken_for_a_gpu_failure(self):
        engine = self.open()

        def sink(pcm, count):
            raise OSError("audio device")

        with self.assertRaisesRegex(OSError, "audio device"):
            engine.speak("hello", "Freya", "en_GB", threading.Event(), sink)
        self.assertEqual(engine.backend, "GPU (Vulkan)")

    def test_adapters_are_listed_by_the_worker(self):
        self.assertEqual(runtime.gpu_adapters(), [("ab" * 16, "Fixture GPU")])


if __name__ == "__main__":
    unittest.main()
