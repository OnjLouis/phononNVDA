import builtins
import ctypes
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class InstallTasksTests(unittest.TestCase):
    def run_install(self, *, platform="win32", pointer_size=8, avx2=True, warning=None):
        task = Path(__file__).resolve().parents[1] / "addon" / "installTasks.py"
        spec = importlib.util.spec_from_file_location("phonon_install_test", task)
        module = importlib.util.module_from_spec(spec)
        feature = Mock(return_value=avx2)
        notice = Mock()
        translate = Mock()
        imports = {
            "addonHandler": SimpleNamespace(initTranslation=translate),
            "gui": SimpleNamespace(messageBox=notice),
            "wx": SimpleNamespace(OK=1, ICON_ERROR=2, ICON_WARNING=4),
        }
        with (patch.object(sys, "platform", platform),
              patch.object(ctypes, "sizeof", return_value=pointer_size),
              patch.object(ctypes, "windll", SimpleNamespace(
                  kernel32=SimpleNamespace(IsProcessorFeaturePresent=feature)), create=True),
              patch.object(builtins, "_", lambda message: message, create=True),
              patch.dict(sys.modules, imports)):
            spec.loader.exec_module(module)
            self.assertIsNone(module.onInstall())
            if warning is None:
                notice.assert_not_called()
                translate.assert_not_called()
            else:
                notice.assert_called_once()
                message, title, style = notice.call_args.args
                self.assertIn(warning, message)
                self.assertIn("still install", message)
                self.assertEqual((title, style), ("Phonon compatibility warning", 5))
                translate.assert_called_once_with()
        return feature

    def test_supported_windows_installs_without_dialog(self):
        self.run_install().assert_called_once_with(40)

    def test_windows_without_avx2_warns_without_blocking_portable_setup(self):
        self.run_install(avx2=False, warning="AVX2").assert_called_once_with(40)

    def test_windows_32_bit_gets_specific_notice_without_probing_cpu(self):
        self.run_install(pointer_size=4, warning="64-bit NVDA").assert_not_called()

    def test_linda_does_not_apply_windows_hardware_check(self):
        self.run_install(platform="linux", avx2=False).assert_not_called()
