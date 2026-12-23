# SPDX-License-Identifier: GPL-2.0-or-later
"""Private, bounded stdio transport to the native Windows ARM CPU worker."""
import ctypes as C
from ctypes import wintypes as W
from functools import cache
import msvcrt
import struct
import subprocess
import time


MACHINE_ARM64 = 0xAA64
MACHINE_X64 = 0x8664
MAX_BODY = 4 * 1024 * 1024
RESPONSE_TIMEOUT = 30
HEADER = struct.Struct("<BI")
RESULT = struct.Struct("<BIQdd")
OPEN, VOICE, LANGUAGE, TEMPERATURE, IMPORT, SPEAK = range(1, 7)
OK, ERROR, AUDIO, COMPLETE = range(1, 5)
EMPTY = b"nothing to synthesize: the text is empty"


@cache
def native_machine():
    kernel = C.WinDLL("kernel32", use_last_error=True)
    probe = getattr(kernel, "IsWow64Process2", None)
    if probe is None:
        return None
    probe.argtypes = (W.HANDLE, C.POINTER(W.USHORT), C.POINTER(W.USHORT))
    probe.restype = W.BOOL
    process, native = W.USHORT(), W.USHORT()
    if probe(C.c_void_p(-1), C.byref(process), C.byref(native)):
        return native.value
    return None


def is_native_arm_host():
    return native_machine() == MACHINE_ARM64


class ResultFields(C.Structure):
    _fields_ = [("frames", C.c_uint32), ("samples", C.c_size_t),
                ("ttfa_ms", C.c_double), ("total_ms", C.c_double)]


class Runtime:
    def __init__(self, binary):
        self._last_error = b""
        kernel = C.WinDLL("kernel32", use_last_error=True)
        self._peek = kernel.PeekNamedPipe
        self._peek.argtypes = (W.HANDLE, W.LPVOID, W.DWORD, W.LPDWORD, W.LPDWORD, W.LPDWORD)
        self._peek.restype = W.BOOL
        self._process = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0, creationflags=subprocess.CREATE_NO_WINDOW)
        self._pipe = msvcrt.get_osfhandle(self._process.stdout.fileno())

    def _write(self, data):
        if self._process.stdin.closed:
            raise OSError("The Phonon ARM worker is closed.")
        remaining = memoryview(data)
        while remaining:
            count = self._process.stdin.write(remaining)
            if not count:
                raise OSError("The Phonon ARM worker stopped reading.")
            remaining = remaining[count:]

    def _read(self, count, deadline):
        output = bytearray(count)
        view = memoryview(output)
        offset = 0
        available = W.DWORD()
        while offset < count:
            if not self._peek(self._pipe, None, 0, None, C.byref(available), None):
                raise OSError("The Phonon ARM worker closed its pipe.")
            if not available.value:
                if time.monotonic() >= deadline:
                    raise TimeoutError("The Phonon ARM worker stopped responding.")
                time.sleep(0.001)
                continue
            read = self._process.stdout.readinto(view[offset:offset + available.value])
            if not read:
                raise OSError("The Phonon ARM worker closed its pipe.")
            offset += read
        return output

    def _request(self, command, payload):
        if not 0 < len(payload) <= MAX_BODY:
            raise ValueError("Phonon ARM request size is invalid.")
        self._last_error = b""
        self._write(HEADER.pack(command, len(payload)))
        self._write(payload)

    def _response(self):
        deadline = time.monotonic() + RESPONSE_TIMEOUT
        kind, length = HEADER.unpack(self._read(HEADER.size, deadline))
        if length > MAX_BODY:
            raise OSError("The Phonon ARM worker returned an oversized response.")
        return kind, self._read(length, deadline)

    def _control(self, command, payload):
        try:
            self._request(command, payload)
            kind, result = self._response()
            if kind == OK and not result:
                return True
            if kind == ERROR:
                self._last_error = bytes(result[:512])
                return False
            raise OSError("The Phonon ARM worker returned an unexpected response.")
        except OSError:
            self.close()
            raise

    def ptts_new(self, model, unit, locale):
        return 1 if unit == 0 and self._control(OPEN, model + b"\0" + locale) else None

    def ptts_set_voice(self, handle, name):
        return self._control(VOICE, name)

    def ptts_set_language(self, handle, locale):
        return self._control(LANGUAGE, locale)

    def ptts_set_temperature(self, handle, value):
        return self._control(TEMPERATURE, struct.pack("<f", value))

    def ptts_set_imported_voice(self, handle, data, length):
        return length == len(data) and self._control(IMPORT, data)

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
                    status, frames, samples, first, total = RESULT.unpack(payload)
                    result = C.cast(output, C.POINTER(ResultFields)).contents
                    result.frames, result.samples, result.ttfa_ms, result.total_ms = frames, samples, first, total
                    self._last_error = EMPTY if status == 2 else b""
                    return status == 1
                else:
                    raise OSError("The Phonon ARM worker returned an invalid speech response.")
        except OSError:
            self.close()
            raise

    def ptts_last_error(self, handle):
        return self._last_error

    def ptts_free(self, handle):
        self.close()

    def close(self):
        process = self._process
        if not process.stdin.closed:
            process.stdin.close()
        if not process.stdout.closed:
            process.stdout.close()
        try:
            process.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
