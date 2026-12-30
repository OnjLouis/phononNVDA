# SPDX-License-Identifier: GPL-2.0-or-later
"""Private, bounded stdio transport to the Linux Vulkan worker.

Graphics drivers are host libraries, which LINDA's own Python may be unable to load: its Nix package
has another library path. The worker therefore runs on the host's dynamic loader, which also starts it
without an executable bit, as add-on packages do not keep one.
"""
import ctypes as C
import os
import platform
import select
import struct
import subprocess
import time


LOADER = {"aarch64": "/lib/ld-linux-aarch64.so.1"}.get(platform.machine(), "/lib64/ld-linux-x86-64.so.2")
MAX_BODY = 1024 * 1024
ID_BYTES = 16
# Shaders may be compiled until the first speech ends. The driver's own startup limit is shorter, and
# speaks on the CPU meanwhile. Afterwards a frame takes milliseconds, and waiting is silence.
STARTUP_TIMEOUT = 30
RESPONSE_TIMEOUT = 2
HEADER = struct.Struct("<BI")
RESULT = struct.Struct("<IQdd")
OPEN, VOICE, LANGUAGE, TEMPERATURE, ADD_VOICE, SPEAK, ADAPTERS = range(1, 8)
OK, ERROR, AUDIO, COMPLETE = range(1, 5)


class WorkerError(OSError):
    """The worker has gone, or no longer answers. It cannot be used again."""


class ResultFields(C.Structure):
    _fields_ = [("frames", C.c_uint32), ("samples", C.c_size_t),
                ("ttfa_ms", C.c_double), ("total_ms", C.c_double)]


def _environment():
    # Libraries meant for LINDA's process must not reach the host's drivers.
    return {name: value for name, value in os.environ.items() if not name.startswith("LD_")}


class Runtime:
    """The calls Engine makes on the native library, for one engine in a worker process."""

    def __init__(self, binary):
        self._last_error = b""
        self._name = b""
        self._timeout = STARTUP_TIMEOUT
        self._process = subprocess.Popen([LOADER, str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, bufsize=0, env=_environment(), cwd="/")
        os.set_blocking(self._process.stdin.fileno(), False)
        self._writable = select.poll()
        self._writable.register(self._process.stdin, select.POLLOUT)
        self._poll = select.poll()
        self._poll.register(self._process.stdout, select.POLLIN)

    @staticmethod
    def _wait(poller, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not poller.poll(remaining * 1000):
            raise TimeoutError("The Phonon GPU worker stopped responding.")

    def _write(self, data):
        if self._process.stdin.closed:
            raise OSError("The Phonon GPU worker is closed.")
        # A stalled worker may not even read the request. A blocking write
        # would prevent the response timeout and CPU fallback from running.
        deadline = time.monotonic() + self._timeout
        remaining = memoryview(data)
        while remaining:
            self._wait(self._writable, deadline)
            written = self._process.stdin.write(remaining)
            if written:
                remaining = remaining[written:]

    def _read(self, count, deadline):
        output = bytearray(count)
        view = memoryview(output)
        offset = 0
        while offset < count:
            self._wait(self._poll, deadline)
            read = self._process.stdout.readinto(view[offset:])
            if not read:
                raise OSError("The Phonon GPU worker closed its pipe.")
            offset += read
        return output

    def _request(self, command, payload=b""):
        if len(payload) > MAX_BODY:
            raise ValueError("Phonon GPU request size is invalid.")
        self._last_error = b""
        self._write(HEADER.pack(command, len(payload)) + payload)

    def _response(self):
        deadline = time.monotonic() + self._timeout
        kind, length = HEADER.unpack(self._read(HEADER.size, deadline))
        if length > MAX_BODY:
            raise OSError("The Phonon GPU worker returned an oversized response.")
        return kind, self._read(length, deadline)

    def _finish(self, kind, payload):
        if kind == OK:
            return True
        if kind == ERROR:
            self._last_error = bytes(payload)
            return False
        raise OSError("The Phonon GPU worker returned an unexpected response.")

    def _control(self, command, payload):
        try:
            self._request(command, payload)
            return self._finish(*self._response())
        except OSError as error:
            self.close()
            raise WorkerError(str(error)) from error

    def ptts_vulkan_adapters(self):
        """Return (ID, name) pairs, or None on failure."""
        adapters = []
        try:
            self._request(ADAPTERS)
            while True:
                kind, payload = self._response()
                if kind != AUDIO:
                    return adapters if self._finish(kind, payload) else None
                if len(payload) < ID_BYTES:
                    raise OSError("The Phonon GPU worker returned an invalid adapter.")
                adapters.append((bytes(payload[:ID_BYTES]), bytes(payload[ID_BYTES:])))
        except OSError as error:
            self.close()
            raise WorkerError(str(error)) from error

    def ptts_new_vulkan(self, model, locale, adapter):
        try:
            self._request(OPEN, (adapter or bytes(ID_BYTES)) + model + b"\0" + locale)
            kind, payload = self._response()
            if not self._finish(kind, payload):
                return None
            self._name = bytes(payload)
            return 1
        except OSError as error:
            self.close()
            raise WorkerError(str(error)) from error

    def ptts_vulkan_name(self, handle):
        return self._name

    def ptts_set_voice(self, handle, name):
        return self._control(VOICE, name)

    def ptts_set_language(self, handle, locale):
        return self._control(LANGUAGE, locale)

    def ptts_set_temperature(self, handle, value):
        return self._control(TEMPERATURE, struct.pack("<f", value))

    def ptts_add_voice(self, handle, name, path):
        return self._control(ADD_VOICE, name + b"\0" + path)

    def ptts_speak(self, handle, text, callback, user, output):
        try:
            self._request(SPEAK, text)
            while True:
                kind, payload = self._response()
                if kind == AUDIO and payload and len(payload) % C.sizeof(C.c_float) == 0:
                    count = len(payload) // C.sizeof(C.c_float)
                    pcm = (C.c_float * count).from_buffer(payload)
                    self._write(b"\1" if callback(pcm, count, user) else b"\0")
                elif kind == COMPLETE and len(payload) == RESULT.size:
                    result = C.cast(output, C.POINTER(ResultFields)).contents
                    result.frames, result.samples, result.ttfa_ms, result.total_ms = RESULT.unpack(payload)
                    self._timeout = RESPONSE_TIMEOUT
                    return True
                elif kind == ERROR:
                    return self._finish(kind, payload)
                else:
                    raise OSError("The Phonon GPU worker returned an invalid speech response.")
        except OSError as error:
            self.close()
            raise WorkerError(str(error)) from error

    def ptts_last_error(self, handle):
        return self._last_error

    def ptts_free(self, handle):
        self.close()

    def close(self):
        process = self._process
        for pipe in (process.stdin, process.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        try:
            process.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                # Stuck in the graphics driver; the kernel ends it once that returns.
                pass
