# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded alternate model cache for language routing."""
from collections import OrderedDict
import ctypes as c
from dataclasses import dataclass, field
import queue
import threading
import time

from logHandler import log

from ._runtime import NativeError
from ._sequence import chunks


ALTERNATE_LIMIT = 2
OPEN_TIMEOUT = 2.0
POLL_SECONDS = 0.02


@dataclass
class _Request:
    model: object
    locale: str
    voice: str
    text: str
    temperature: float
    epoch: threading.Event
    allow_gpu: bool = False
    retain_model: object = None
    ready: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    abandoned: threading.Event = field(default_factory=threading.Event)
    error: Exception | None = None
    chunks: queue.Queue = field(default_factory=lambda: queue.Queue(2))

    def is_set(self):
        return self.epoch.is_set() or self.abandoned.is_set()

    def feed(self, pcm, count):
        if not count or self.is_set():
            return not self.is_set()
        # A native PCM pointer is valid only for the callback. Playback and
        # its indexes remain exclusively on the existing speech worker.
        chunk = (c.c_float * count).from_buffer_copy(c.string_at(pcm, count * c.sizeof(c.c_float)))
        while not self.is_set():
            try:
                self.chunks.put((chunk, count), timeout=POLL_SECONDS)
                return True
            except queue.Full:
                continue
        return False


class TaggedEngines:
    """One worker owns all alternate handles, including in-flight opens."""

    def __init__(self, open_engine, *, open_accelerated=None):
        self._open = open_engine
        self._open_accelerated = open_accelerated
        self._condition = threading.Condition()
        self._pending = None
        self._active = None
        self._clear = False
        self._closed = False
        self._drained = threading.Event()
        self._drained.set()
        self._thread = threading.Thread(target=self._run, name="Phonon tagged speech", daemon=True)
        self._thread.start()

    def speak(self, target, text, temperature, epoch, sink, *, allow_gpu=False, retain_model=None):
        model, voice, locale = target
        job = _Request(model, locale, voice, text, temperature, epoch,
                       allow_gpu=allow_gpu, retain_model=retain_model)
        with self._condition:
            if self._closed or epoch.is_set():
                return False
            if self._pending:
                self._pending.abandoned.set()
                self._pending.done.set()
            self._pending = job
            self._condition.notify()
        deadline = time.monotonic() + OPEN_TIMEOUT
        delivered = False
        try:
            while True:
                if job.is_set() or (not job.ready.is_set() and time.monotonic() >= deadline):
                    return False
                try:
                    chunk, count = job.chunks.get(timeout=0 if job.done.is_set() else POLL_SECONDS)
                except queue.Empty:
                    if job.done.is_set() and job.chunks.empty():
                        break
                    continue
                if job.is_set() or not sink(chunk, count):
                    return False
                delivered = True
            if job.error:
                if not isinstance(job.error, (OSError, NativeError)):
                    raise job.error
                # Do not repeat the start of a sentence after a partial stream.
                return delivered
            return not job.is_set()
        finally:
            job.abandoned.set()

    def _discard_locked(self):
        if self._pending:
            self._pending.abandoned.set()
            self._pending.done.set()
            self._pending = None
        if self._active:
            self._active.abandoned.set()

    def clear(self):
        with self._condition:
            self._discard_locked()
            self._clear = True
            self._drained.clear()
            self._condition.notify()

    @property
    def drained(self):
        return self._drained.is_set()

    def close(self):
        with self._condition:
            self._closed = True
            self._discard_locked()
            self._condition.notify()

    def _run(self):
        models = OrderedDict()
        unavailable = set()

        def clear():
            while models:
                models.popitem()[1].close()
            unavailable.clear()

        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._closed or self._clear or self._pending is not None)
                    if self._closed:
                        return
                    reset, self._clear = self._clear, False
                    job, self._pending = self._pending, None
                    self._active = job
                if reset:
                    clear()
                    with self._condition:
                        if not self._clear:
                            self._drained.set()
                if job is None:
                    continue
                try:
                    if job.is_set():
                        continue
                    if job.model in unavailable:
                        raise NativeError("Tagged Phonon model is unavailable")
                    if job.model not in models:
                        if len(models) == ALTERNATE_LIMIT:
                            evict = next(key for key in models if key != job.retain_model)
                            models.pop(evict).close()
                        try:
                            # Leave room for the primary model: only one cached alternate uses Vulkan.
                            can_accelerate = job.allow_gpu and self._open_accelerated and not any(
                                engine.backend == "GPU (Vulkan)" for engine in models.values())
                            open_engine = self._open_accelerated if can_accelerate else self._open
                            models[job.model] = open_engine(job.model, job.locale)
                        except (OSError, NativeError):
                            unavailable.add(job.model)
                            log.warning("Phonon could not load a tagged language model; using the main voice.")
                            raise
                    models.move_to_end(job.model)
                    job.ready.set()
                    if not job.is_set():
                        eng = models[job.model]
                        eng.set_temperature(job.temperature)
                        for segment in chunks(job.text) if job.locale == "ko" else (job.text,):
                            if job.is_set():
                                break
                            eng.speak(segment, job.voice, job.locale, job, job.feed)
                except Exception as error:
                    job.error = error
                finally:
                    job.done.set()
                    with self._condition:
                        self._active = None
        finally:
            clear()


def normalise_tag(tag):
    tag = (tag or '').replace('-', '_').lower()
    # NVDA can supply the macrolanguage or the Bokmal locale for the same pack.
    base, separator, region = tag.partition('_')
    return 'nb' + separator + region if base == 'no' else tag


def resolve_voice(tag, primary, voices, mappings):
    """Use an exact tag, then an explicit base-language mapping."""
    tag = normalise_tag(tag)
    primary = normalise_tag(primary)
    code = tag.split('_')[0]
    if not tag or tag == primary or tag == primary.split('_')[0]:
        return None
    for key in (tag, code):
        voice = voices.get(mappings.get(key))
        locale = normalise_tag(voice.language) if voice else ''
        if voice and locale.split('_')[0] == code:
            return voice
    return None
