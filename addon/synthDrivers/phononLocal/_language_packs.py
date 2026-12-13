# SPDX-License-Identifier: GPL-2.0-or-later
"""Install hash-pinned, data-only Phonon model packs outside the add-on."""

from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import TemporaryDirectory
import threading
from urllib.request import Request, urlopen
import zipfile

from ._voice_languages import MODEL_GROUPS

MAX_PACK_BYTES = 160 * 1024 * 1024
BLOCK_SIZE = 256 * 1024
CATALOGUE = Path(__file__).resolve().parents[2] / "data" / "phonon-language-packs.json"
DOWNLOAD_ROOT = "https://github.com/OnjLouis/phononNVDA/releases/download"
MARKER = ".pack-sha256"
MODEL_FILES = frozenset(("config.json", "tokenizer.json", "model.safetensors", "default-voice.safetensors"))
NOTICE_FILES = frozenset(("NOTICE.txt", "LICENSE-model.txt", "LICENSE-voices.txt"))
PACK_VOICES = {("no" if locale == "nb_NO" else locale.split("_", 1)[0]): names
               for locale, names in MODEL_GROUPS.items()}


class PackError(RuntimeError):
    pass


class PackCancelled(PackError):
    pass


@dataclass(frozen=True)
class Package:
    code: str
    version: str
    size: int
    sha256: str

    @property
    def url(self):
        return f"{DOWNLOAD_ROOT}/language-packs-v{self.version}/phonon-{self.code}.zip"

    @property
    def directory(self):
        return f"{self.code}-{self.sha256}"


def expected_members(code):
    return MODEL_FILES | NOTICE_FILES | {f"voices/{name}.safetensors" for name in PACK_VOICES[code]}


def parse_catalogue(records):
    if not isinstance(records, dict) or records.keys() - PACK_VOICES.keys():
        raise PackError("Unknown language pack.")
    result = {}
    for code, record in records.items():
        if not isinstance(record, dict) or record.keys() != {"version", "size", "sha256"}:
            raise PackError("Invalid language pack catalogue.")
        version, size, digest = record["version"], record["size"], record["sha256"]
        if (not isinstance(version, str) or not re.fullmatch(r"[1-9][0-9]{0,5}", version)
                or type(size) is not int or not 0 < size <= MAX_PACK_BYTES
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise PackError("Invalid language pack catalogue.")
        result[code] = Package(code, version, size, digest)
    return result


def catalogue():
    try:
        with CATALOGUE.open("rb") as source:
            return parse_catalogue(json.loads(source.read(16384)))
    except FileNotFoundError:
        return {}


def model_root():
    if sys.platform == "linux":
        data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        if not data.is_absolute():
            data = Path.home() / ".local" / "share"
        return data / "phonon" / "language-packs"
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "Phonon" / "language-packs" if base else None


def _ordinary(path, predicate):
    try:
        details = path.lstat()
        return predicate(details.st_mode) and not (
            getattr(details, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def _is_installed(path, item):
    marker = path / MARKER
    if not (_ordinary(path, stat.S_ISDIR) and _ordinary(path / "voices", stat.S_ISDIR)
            and _ordinary(marker, stat.S_ISREG)):
        return False
    try:
        with marker.open("rb") as source:
            if source.read(65) != item.sha256.encode("ascii"):
                return False
    except OSError:
        return False
    return all(_ordinary(path / member, stat.S_ISREG) for member in expected_members(item.code))


def installed(root, items):
    if root is None or not (_ordinary(root.parent, stat.S_ISDIR) and _ordinary(root, stat.S_ISDIR)):
        return {}
    return {code: root / item.directory for code, item in items.items()
            if _is_installed(root / item.directory, item)}


def _check_cancel(cancelled):
    if cancelled():
        raise PackCancelled("Language pack installation cancelled.")


def _unpack(archive, destination, item, cancelled):
    with zipfile.ZipFile(archive) as package:
        members = package.infolist()
        names = {info.filename for info in members}
        if (len(members) != len(names) or names != expected_members(item.code)
                or any(info.flag_bits & 1 or not info.file_size
                       or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                       for info in members)
                or sum(info.file_size for info in members) > MAX_PACK_BYTES):
            raise PackError("Unexpected files in the language pack.")
        (destination / "voices").mkdir(parents=True)
        for member in members:
            _check_cancel(cancelled)
            with package.open(member) as source, (destination / member.filename).open("xb") as output:
                while block := source.read(BLOCK_SIZE):
                    _check_cancel(cancelled)
                    output.write(block)
        (destination / MARKER).write_bytes(item.sha256.encode("ascii"))


def install_stream(root, item, source, *, cancelled=lambda: False, progress=lambda received: None):
    root.parent.mkdir(parents=True, exist_ok=True)
    if not _ordinary(root.parent, stat.S_ISDIR):
        raise PackError("The language pack folder is redirected.")
    root.mkdir(exist_ok=True)
    if not _ordinary(root, stat.S_ISDIR):
        raise PackError("The language pack folder is redirected.")
    target = root / item.directory
    if _is_installed(target, item):
        return target
    with TemporaryDirectory(prefix=".incoming-", dir=root) as stage:
        path = Path(stage)
        archive, unpacked = path / "model.zip.part", path / "extracted"
        size = 0
        digest = hashlib.sha256()
        with archive.open("xb") as output:
            while True:
                _check_cancel(cancelled)
                block = source.read(BLOCK_SIZE)
                if not block:
                    break
                size += len(block)
                if size > item.size:
                    raise PackError("The download is larger than expected.")
                output.write(block)
                digest.update(block)
                progress(size)
        if size != item.size or digest.hexdigest() != item.sha256:
            raise PackError("The download did not match the expected checksum.")
        _unpack(archive, unpacked, item, cancelled)
        _check_cancel(cancelled)
        try:
            unpacked.rename(target)
        except OSError:
            if not _is_installed(target, item):
                raise
    return target


def download(item, *, cancelled, progress):
    root = model_root()
    if root is None:
        raise PackError("The language pack folder is unavailable.")
    if code_path := installed(root, {item.code: item}).get(item.code):
        return code_path
    request = Request(item.url, headers={"User-Agent": "Phonon NVDA language packs"})
    with urlopen(request, timeout=15) as source:
        return install_stream(root, item, source, cancelled=cancelled, progress=progress)


def _retired(root, item):
    return root / f".removing-{item.directory}"


def removal_pending(root, item):
    return root is not None and _ordinary(root.parent, stat.S_ISDIR) and _ordinary(root, stat.S_ISDIR) and (
        _ordinary(_retired(root, item), stat.S_ISDIR))


def remove(root, item):
    if root is None or not (_ordinary(root.parent, stat.S_ISDIR) and _ordinary(root, stat.S_ISDIR)):
        raise PackError("The language pack folder is unavailable.")
    target, retired = root / item.directory, _retired(root, item)
    members = expected_members(item.code) | {MARKER}

    def validate(folder):
        if not _ordinary(folder, stat.S_ISDIR):
            raise PackError("The language pack folder is redirected.")
        for entry in folder.iterdir():
            if entry.name == "voices" and _ordinary(entry, stat.S_ISDIR):
                if all(f"voices/{voice.name}" in members and _ordinary(voice, stat.S_ISREG) for voice in entry.iterdir()):
                    continue
            if entry.name not in members or not _ordinary(entry, stat.S_ISREG):
                raise PackError("The language pack contains unexpected files.")

    # Never remove neighboring data or follow links. A failed cleanup leaves a
    # retryable tombstone, not a selectable model missing some of its files.
    if not os.path.lexists(retired):
        if not _is_installed(target, item):
            raise PackError("The language pack is not installed.")
        validate(target)
        target.rename(retired)
    validate(retired)
    for member in members:
        (retired / member).unlink(missing_ok=True)
    if (retired / "voices").exists():
        (retired / "voices").rmdir()
    retired.rmdir()


class PackJobs:
    """One batch independent of any settings window; UI polls immutable snapshots."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = threading.Event()
        self._busy = False
        self._status = {}

    def snapshot(self):
        with self._lock:
            return self._busy, self._status.copy()

    def cancel(self):
        self._cancelled.set()

    def start(self, items, action, finished, changed=lambda: None, completed=lambda item: None):
        items = tuple(items)
        if action not in ("download", "remove") or not items:
            return False
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._cancelled.clear()
            self._status = {item.code: ("queued", 0) for item in items}
        threading.Thread(target=self._run, args=(items, action, finished, changed, completed),
                         daemon=True, name="Phonon language packs").start()
        return True

    def _set(self, item, status, percent=0):
        with self._lock:
            self._status[item.code] = (status, percent)

    def _run(self, items, action, finished, changed, completed):
        try:
            for item in items:
                try:
                    _check_cancel(self._cancelled.is_set)
                    if action == "download":
                        self._set(item, "downloading")
                        download(item, cancelled=self._cancelled.is_set,
                                 progress=lambda received: self._set(item, "downloading", min(99, received * 100 // item.size)))
                    else:
                        self._set(item, "removing")
                        remove(model_root(), item)
                except PackCancelled:
                    self._set(item, "cancelled")
                except (OSError, ValueError, PackError, zipfile.BadZipFile):
                    logging.getLogger(__name__).exception("Phonon could not %s language %s", action, item.code)
                    self._set(item, "download-failed" if action == "download" else "remove-failed")
                    if action == "remove":
                        changed()
                else:
                    self._set(item, "installed" if action == "download" else "available")
                    changed()
                    if action == "download":
                        completed(item)
        finally:
            with self._lock:
                self._busy = False
            finished()
