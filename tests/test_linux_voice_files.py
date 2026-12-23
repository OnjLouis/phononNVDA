import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


path = Path(__file__).parents[1] / "addon/globalPlugins/phononLocalSettings/_linux_voice_files.py"
spec = importlib.util.spec_from_file_location("phonon_linux_voice_files_test", path)
files = importlib.util.module_from_spec(spec)
spec.loader.exec_module(files)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux desktop integration")
class LinuxVoiceFilesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "data with space"
        self.runtime = self.root / "runtime"
        self.runtime.mkdir(mode=0o700)
        env = patch.dict(os.environ, XDG_DATA_HOME=str(self.data), XDG_RUNTIME_DIR=str(self.runtime))
        env.start()
        self.addCleanup(env.stop)

    def test_registration_is_opt_in_at_the_desktop_and_removable(self):
        with patch.object(files, "_update_database") as update:
            files.register()
            launcher, desktop, mime = files._targets()
            self.assertTrue(launcher.is_file())
            self.assertIn(f'Exec=python3 "{launcher}" %f', desktop.read_text())
            self.assertIn(files.VOICE_MIME, mime.read_text())
            self.assertFalse((self.data / "applications/mimeapps.list").exists())
            files.register()
            self.assertEqual(update.call_count, 2)
            files.unregister()
            self.assertFalse(any(p.exists() for p in (launcher, desktop, mime)))

    def test_one_pending_draft_preserves_name_and_source(self):
        original = self.root / "Voice \u00c9.SAFETENSORS"
        original.write_bytes(b"voice bytes")
        with self.assertRaises(OSError):
            files.submit(original)
        self.assertIsNone(files.receive())
        files.submit(original)
        with self.assertRaises(FileExistsError):
            files.submit(original)
        self.assertEqual(files.receive(), ("Voice \u00c9", b"voice bytes"))
        self.assertEqual(original.read_bytes(), b"voice bytes")
        self.assertIsNone(files.receive())
        files.stop_listening()
        with self.assertRaises(OSError):
            files.submit(original)

    def test_rejects_oversize_other_formats_and_symbolic_links(self):
        files.receive()
        text = self.root / "example.txt"
        text.write_text("no")
        with self.assertRaises(ValueError):
            files.submit(text)
        link = self.root / "a.safetensors"
        link.symlink_to(text)
        with self.assertRaises(OSError):
            files.submit(link)
        big = self.root / "large.safetensors"
        with big.open("wb") as stream:
            stream.truncate(files.MAX_BYTES + 1)
        with self.assertRaises(ValueError):
            files.submit(big)
        self.assertIsNone(files.receive())

    def test_does_not_import_a_stale_request(self):
        files.receive()
        original = self.root / "Voice.safetensors"
        original.write_bytes(b"voice bytes")
        files.submit(original)
        pending = files._runtime() / "pending"
        os.utime(pending, (1, 1))
        self.assertIsNone(files.receive())
        self.assertFalse(pending.exists())
