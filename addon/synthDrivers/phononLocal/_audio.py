# SPDX-License-Identifier: GPL-2.0-or-later
"""Convert native float PCM and apply NVDA's streaming Sonic controls."""
from array import array
from collections import deque
from functools import cache
from itertools import chain
import importlib.util
import math
import sys

from ._runtime import SAMPLE_RATE

PAUSE_LENGTHS = {"shorter": "Shorter", "default": "Default", "longer": "Longer"}
_FRAME_MS = 5
_FRAME_BYTES = SAMPLE_RATE * _FRAME_MS // 1000 * 2
_QUIET_PEAK = 96
_SHORT_HEAD_FRAMES = 95 // _FRAME_MS
_SHORT_TAIL_FRAMES = 25 // _FRAME_MS
_LONG_MIN_FRAMES = 120 // _FRAME_MS
_LONG_EXTRA = bytes(80 // _FRAME_MS * _FRAME_BYTES)
_JOIN_KEEP_BYTES = SAMPLE_RATE * 60 // 1000 * 2
_JOIN_LEAD_LIMIT_BYTES = SAMPLE_RATE * 450 // 1000 * 2
_JOIN_TAIL_LIMIT_BYTES = SAMPLE_RATE * 1000 // 1000 * 2

_PCM16_MAX = 32767
_BOOST_GAIN_NUMERATOR = 3
_BOOST_GAIN_DENOMINATOR = 2
_BOOST_KNEE = 19660
_BOOST_CEILING = 29204  # -1 dBFS in signed PCM16.
_BOOST_SPAN = _BOOST_CEILING - _BOOST_KNEE
_TREBLE_KNEE = 26000
_TREBLE_SPAN = 32000 - _TREBLE_KNEE
_NVDA_SILENCE_PEAK = _PCM16_MAX // 1024
_DECODER_START_SCAN_SAMPLES = SAMPLE_RATE * 20 // 1000
_DECODER_START_QUIET_SAMPLES = SAMPLE_RATE * 5 // 1000
_DECODER_START_MAX_PEAK = 512
_DECODER_SIGNATURE_TOLERANCE = 16
# The bundled decoder emits this waveform before either CPU or Vulkan speech.
# Check raw samples, before Sonic changes their amplitude or timing.
_DECODER_START_SIGNATURE = (
    (0, -35), (2, -66), (4, -170), (10, -244), (21, -192),
    (32, 70), (49, 66), (64, 84), (80, 2), (110, -16),
)


def _is_decoder_start(pcm, count):
    return count > _DECODER_START_SIGNATURE[-1][0] and all(
        abs(pcm[index] * _PCM16_MAX - sample) <= _DECODER_SIGNATURE_TOLERANCE
        for index, sample in _DECODER_START_SIGNATURE
    )


def _quiet_decoder_start(pcm):
    # Silence the pulse only if a quiet run separates it from speech. Leave
    # all subsequent audio unchanged and let NVDA handle the actual trimming.
    quiet = 0
    for index, sample in enumerate(memoryview(pcm).cast("h")[:_DECODER_START_SCAN_SAMPLES]):
        peak = abs(sample)
        if peak > _DECODER_START_MAX_PEAK:
            return pcm
        quiet = quiet + 1 if peak <= _NVDA_SILENCE_PEAK else 0
        if quiet == _DECODER_START_QUIET_SAMPLES:
            cutoff = (index + 1 - quiet) * 2
            return bytes(cutoff) + pcm[cutoff:] if cutoff else pcm
    return pcm


def percent(value):
    return max(0, min(100, int(value)))


def _boost_sample(sample):
    peak = abs(sample) * _BOOST_GAIN_NUMERATOR // _BOOST_GAIN_DENOMINATOR
    if peak > _BOOST_KNEE:
        # Match the linear gain at the knee, then approach the ceiling
        # smoothly without clipping or buffering audio.
        excess = peak - _BOOST_KNEE
        peak = _BOOST_KNEE + _BOOST_SPAN * excess // (_BOOST_SPAN + excess)
    return -peak if sample < 0 else peak


@cache
def prepare_volume_boost():
    # Negative PCM samples index the second half from the end of the table.
    return tuple(map(_boost_sample, chain(range(32768), range(-32768, 0))))


def boost_pcm(pcm):
    """Apply a bounded gain to mono PCM16 after the normal speech controls."""
    return array("h", map(prepare_volume_boost().__getitem__, memoryview(pcm).cast("h"))).tobytes()


class Treble:
    """Streaming 3.5 kHz high shelf (S=1), with state local to one utterance."""

    def __init__(self, db):
        a = 10 ** (db / 40)
        omega = 2 * math.pi * 3500 / SAMPLE_RATE
        c, r = math.cos(omega), math.sqrt(2 * a) * math.sin(omega)
        h, k = a + 1, a - 1
        a0 = h - k * c + r
        self._b = (a * (h + k * c + r) / a0, -2 * a * (k + h * c) / a0, a * (h + k * c - r) / a0)
        self._a = (2 * (k - h * c) / a0, (h - k * c - r) / a0)
        self._state = (0.0, 0.0)

    def process(self, pcm):
        b0, b1, b2 = self._b
        a1, a2 = self._a
        u, v = self._state
        output = array("h")
        for x in memoryview(pcm).cast("h"):
            y = b0 * x + u
            u = b1 * x - a1 * y + v
            v = b2 * x - a2 * y
            peak = abs(y)
            if peak > _TREBLE_KNEE:
                excess = peak - _TREBLE_KNEE
                y = math.copysign(_TREBLE_KNEE + _TREBLE_SPAN * excess / (_TREBLE_SPAN + excess), y)
            output.append(round(y))
        self._state = (u, v)
        return output.tobytes()


class PauseAdjuster:
    """Adjust sustained low-level gaps in streaming PCM, not punctuation itself."""

    def __init__(self, mode, volume):
        self._shorten = mode == "shorter"
        self._threshold = max(1, _QUIET_PEAK * percent(volume) // 100)
        self._heard_speech = False
        self._quiet_frames = 0
        self._partial = b""
        self._tail = deque(maxlen=_SHORT_TAIL_FRAMES)

    def _emit_frame(self, frame, out):
        threshold = self._threshold
        if any(sample < -threshold or sample > threshold for sample in memoryview(frame).cast("h")):
            if self._shorten:
                out.extend(self._tail)
                self._tail.clear()
            elif self._quiet_frames >= _LONG_MIN_FRAMES:
                out.append(_LONG_EXTRA)
            self._quiet_frames = 0
            self._heard_speech = True
        elif self._heard_speech:
            self._quiet_frames += 1
            if self._shorten and self._quiet_frames > _SHORT_HEAD_FRAMES:
                # Preserve both edges of the pause; remove only its quiet middle.
                self._tail.append(frame)
                return
        out.append(frame)

    def process(self, pcm):
        pcm = self._partial + pcm
        end = len(pcm) - len(pcm) % _FRAME_BYTES
        self._partial = pcm[end:]
        out = []
        for start in range(0, end, _FRAME_BYTES):
            self._emit_frame(pcm[start:start + _FRAME_BYTES], out)
        return b"".join(out)

    def finish(self):
        # A short final fragment can contain speech; preserve it intact.
        return b"".join(self._tail) + self._partial


class JoinedSpeechEdges:
    """Shorten quiet padding only at a synthetic join between two requests."""

    def __init__(self, volume, *, lead=False, tail=False):
        self._threshold = max(1, _QUIET_PEAK * percent(volume) // 100)
        self._lead = bytearray() if lead else None
        self._tail = bytearray() if tail else None
        self._heard_tail = False

    def process(self, pcm):
        threshold = self._threshold
        if self._lead is not None:
            first = next((i for i, sample in enumerate(memoryview(pcm).cast("h"))
                          if abs(sample) > threshold), None)
            if first is None:
                self._lead.extend(pcm)
                if len(self._lead) < _JOIN_LEAD_LIMIT_BYTES:
                    return b""
                pcm = bytes(self._lead)
            else:
                keep = bytes(self._lead[-_JOIN_KEEP_BYTES:]) + pcm
                pcm = keep[max(0, len(keep) - len(pcm) + first * 2 - _JOIN_KEEP_BYTES):]
            self._lead = None
        if self._tail is None:
            return pcm
        samples = memoryview(pcm).cast("h")
        end = next((i + 1 for i in range(len(samples) - 1, -1, -1)
                    if abs(samples[i]) > threshold), 0) * 2
        if end:
            self._heard_tail = True
            output = bytes(self._tail) + pcm[:end]
            self._tail = bytearray(pcm[end:])
            return output
        self._tail.extend(pcm)
        excess = len(self._tail) - _JOIN_TAIL_LIMIT_BYTES
        if excess <= 0:
            return b""
        output = bytes(self._tail[:excess])
        del self._tail[:excess]
        return output

    def finish(self):
        if self._lead is not None:
            return bytes(self._lead)
        if self._tail is not None:
            return bytes(self._tail[:_JOIN_KEEP_BYTES] if self._heard_tail else self._tail)
        return b""


@cache
def _linux_sonic_driver():
    from synthDrivers import _sonic
    from ._runtime import BIN
    # LINDA's inherited wrapper still points at a Windows DLL. Use its API
    # with our bundled Linux library without changing it for other drivers.
    spec = importlib.util.spec_from_file_location("_phonon_sonic", _sonic.__file__)
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    driver.SONIC_DLL_PATH = str(BIN / "libsonic.so")
    driver.initialize()
    return driver


class Processor:
    def __init__(self, rate, pitch, volume, boost, trim_leading_silence=False):
        self._mute = percent(volume) == 0
        self._check_decoder_start = trim_leading_silence and not self._mute
        self._has_decoder_start = False
        if sys.platform == "linux":
            sonic = _linux_sonic_driver()
        else:
            from synthDrivers import _sonic as sonic
            sonic.initialize()
        self._stream = sonic.SonicStream(SAMPLE_RATE, 1)
        position = (percent(rate) - 50) / 50
        if boost:
            self._stream.speed = 2 ** (position + 1)
        else:
            self._stream.speed = (3 if position > 0 else 2) ** position
        self._stream.pitch = 2 ** ((percent(pitch) - 50) / 100)
        self._stream.volume = percent(volume) / 100

    def process(self, pcm, count):
        if count and self._check_decoder_start:
            self._check_decoder_start = False
            self._has_decoder_start = _is_decoder_start(pcm, count)
        self._stream.writeFloat(pcm, count)
        return self._read()

    def finish(self):
        self._stream.flush()
        return self._read()

    def _read(self):
        output = bytes(self._stream.readShort())
        if self._mute:
            return bytes(len(output))
        if output and self._has_decoder_start:
            self._has_decoder_start = False
            return _quiet_decoder_start(output)
        return output
