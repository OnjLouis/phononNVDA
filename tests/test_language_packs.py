import hashlib
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from test_driver import driver_module
from synthDrivers.phononLocal import _language_packs as packs


def fixture_zip(extra=None, omitted=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in packs.expected_members("nl"):
            if path != omitted:
                archive.writestr(path, b"fixture contents")
        if extra:
            archive.writestr(extra, b"unexpected")
    return buffer.getvalue()


def package(data):
    return packs.Package("nl", "1", len(data), hashlib.sha256(data).hexdigest())


class LanguagePackTests(unittest.TestCase):
    def test_remove_only_selected_verified_pack(self):
        blob = fixture_zip()
        item = package(blob)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = packs.install_stream(root, item, io.BytesIO(blob))
            keep = root / "unrelated"
            keep.mkdir()
            unexpected = target / "notes.txt"
            unexpected.write_text("keep me")
            with self.assertRaises(packs.PackError):
                packs.remove(root, item)
            self.assertEqual(unexpected.read_text(), "keep me")
            unexpected.unlink()
            packs.remove(root, item)
            self.assertEqual(packs.installed(root, {"nl": item}), {})
            self.assertEqual(list(root.iterdir()), [keep])
            packs.install_stream(root, item, io.BytesIO(blob))
            self.assertTrue(target.is_dir())

    def test_batch_survives_reopened_status_and_does_not_duplicate_work(self):
        first = package(fixture_zip())
        second = packs.Package("sv", first.version, first.size, first.sha256)
        running, unblock, complete = (threading.Event() for _ in range(3))
        seen = []

        def download(item, *, cancelled, progress):
            seen.append(item.code)
            progress(item.size // 2)
            if item == first:
                running.set()
                self.assertTrue(unblock.wait(timeout=3))

        manager = packs.PackJobs()
        with patch.object(packs, "download", download):
            try:
                self.assertTrue(manager.start([first, second], "download", complete.set))
                self.assertTrue(running.wait(timeout=3))
                busy, status = manager.snapshot()
                self.assertTrue(busy)
                self.assertEqual(status[first.code][0], "downloading")
                self.assertEqual(status[second.code][0], "queued")
                self.assertFalse(manager.start([second], "download", complete.set))
            finally:
                unblock.set()
            self.assertTrue(complete.wait(timeout=3))
        self.assertEqual(seen, ["nl", "sv"])
        self.assertFalse(manager.snapshot()[0])

    def test_install_and_offline_discovery(self):
        blob = fixture_zip()
        item = package(blob)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(packs.PackError):
                packs.install_stream(root, item, io.BytesIO(blob[:-1]))
            self.assertFalse(list(root.iterdir()))
            path = packs.install_stream(root, item, io.BytesIO(blob))
            self.assertEqual(packs.installed(root, {"nl": item}), {"nl": path})
            self.assertTrue((path / "voices/Ingrid.safetensors").is_file())
            self.assertEqual(tuple(root.iterdir()), (path,))
            # The completed download is reused rather than losing offline speech.
            self.assertEqual(packs.install_stream(root, item, io.BytesIO(b"invalid")), path)

    def test_batch_announces_only_completed_downloads(self):
        first = package(fixture_zip())
        last = packs.Package("sv", first.version, first.size, first.sha256)
        manager, finished = packs.PackJobs(), threading.Event()
        completed = []

        def download(item, *, cancelled, progress):
            if item == last:
                manager.cancel()
                packs._check_cancel(cancelled)

        with patch.object(packs, "download", download):
            self.assertTrue(manager.start([first, last], "download", finished.set, completed=completed.append))
            self.assertTrue(finished.wait(timeout=3))
        self.assertEqual(completed, [first])
        self.assertEqual(manager.snapshot()[1][last.code][0], "cancelled")

    def test_tampered_traversal_and_incomplete_archives_leave_no_files(self):
        blob = fixture_zip()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for item, received in ((package(blob), blob[:-1] + bytes([blob[-1] ^ 1])),
                                   (package(blob), blob + b"oversize"),
                                   *[(package(archive), archive) for archive in (
                                       fixture_zip("../outside"),
                                       fixture_zip("voices/Ingrid.safetensors:stream"),
                                       fixture_zip(omitted="config.json"),
                                   )]):
                with self.assertRaises(packs.PackError):
                    packs.install_stream(root, item, io.BytesIO(received))
                self.assertFalse(list(root.iterdir()))

    def test_cancel_keeps_previous_release(self):
        blob = fixture_zip()
        item = package(blob)
        changed = fixture_zip(omitted="NOTICE.txt")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = packs.install_stream(root, item, io.BytesIO(blob))
            with self.assertRaises(packs.PackCancelled):
                packs.install_stream(root, package(changed), io.BytesIO(changed), cancelled=lambda: True)
            self.assertEqual(tuple(root.iterdir()), (before,))

    def test_catalogue_rejects_paths_and_unexpected_sizes(self):
        record = {"version": "1", "size": packs.MAX_PACK_BYTES, "sha256": "ab" * 32}
        self.assertEqual(packs.parse_catalogue({"nl": record})["nl"].code, "nl")
        for bad in ({"/nl": record}, {"en": record},
                    {"nl": {**record, "version": "1/../../2"}},
                    {"nl": {**record, "size": packs.MAX_PACK_BYTES + 1}},
                    {"nl": {**record, "size": True}},
                    {"nl": {**record, "url": "https://example.test/"}}):
            with self.assertRaises(packs.PackError):
                packs.parse_catalogue(bad)
