# SPDX-License-Identifier: GPL-2.0-or-later
"""Settings-panel regressions without live NVDA, native synthesis or wx."""
import builtins
import ctypes
import importlib.util
import sys
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

import test_driver as fixture


class Control:
    def __init__(self, parent, label="", choices=(), **kwargs):
        self.label = self.name = label
        self.choices = choices
        self.selection = -1
        self.style = kwargs.get("style", 0)
        self.bindings = {}
        parent.children.append(self)

    def SetName(self, name): self.name = name
    def SetItems(self, items): self.choices = list(items)
    def SetValue(self, value): self.value = value
    def GetValue(self): return self.value
    def SetSelection(self, value): self.selection = value
    def GetSelection(self): return self.selection
    def SetFocus(self): self.focused = True
    def Enable(self, value): self.enabled = value
    def Bind(self, event, handler): self.bindings[event] = handler


class Panel:
    def __init__(self): self.children = []; self.bindings = {}
    def Bind(self, event, handler, *args): self.bindings[event] = handler
    def onPanelActivated(self): pass
    def onPanelDeactivated(self): pass


class Helper:
    def __init__(self, parent, sizer): self.parent = parent
    def addLabeledControl(self, label, control, **kwargs):
        return control(self.parent, label=label, **kwargs)
    def addItem(self, item): return item


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.addon = types.SimpleNamespace(initTranslation=lambda: None, getCodeAddon=lambda: None)
        self.gui = types.ModuleType("gui")
        self.gui.messageBox = Mock()
        self.gui.guiHelper = types.ModuleType("gui.guiHelper")
        self.gui.guiHelper.BoxSizerHelper = Helper
        self.gui.settingsDialogs = types.ModuleType("gui.settingsDialogs")
        self.gui.settingsDialogs.SettingsPanel = Panel
        wx = types.SimpleNamespace(Choice=Control, Button=Control, CheckBox=Control, TextCtrl=Control,
            TE_READONLY=1, TE_MULTILINE=2, EVT_BUTTON="button", EVT_CHECKBOX="checkbox", EVT_CHOICE="choice",
            EVT_TIMER="timer", EVT_WINDOW_DESTROY="destroy",
            Timer=lambda owner: Mock(), OK=4, ICON_ERROR=8)
        dependencies = {
            "addonHandler": self.addon,
            "globalPluginHandler": types.SimpleNamespace(GlobalPlugin=object),
            "gui": self.gui, "gui.guiHelper": self.gui.guiHelper,
            "gui.settingsDialogs": self.gui.settingsDialogs, "wx": wx,
            "ui": types.SimpleNamespace(message=Mock()),
            "isolated_settings_panel._updater": types.SimpleNamespace(GitHubReleaseUpdater=Mock(), ExecAndPump=Mock()),
        }
        modules = patch.dict(sys.modules, dependencies)
        modules.start()
        self.addCleanup(modules.stop)
        translation = patch.object(builtins, "_", lambda text: text, create=True)
        translation.start()
        self.addCleanup(translation.stop)
        config = patch.dict(fixture.config.conf, {"phononLocalUpdates": {"interval": "daily"},
            "phononLocalEngine": {"useGpu": False}})
        config.start()
        self.addCleanup(config.stop)
        spec = importlib.util.spec_from_file_location("isolated_settings_panel",
            fixture.ADDON / "globalPlugins/phononLocalSettings/__init__.py",
            submodule_search_locations=[])
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.panel = self.module.PhononSettingsPanel()
        self.panel.makeSettings(object())

    def test_startup_logs_missing_avx2_and_synth_is_hidden(self):
        runtime = self.module._runtime
        feature = Mock(return_value=False)
        with (patch.object(runtime, "WINDOWS", True),
              patch.object(runtime, "LINUX", False),
              patch.object(ctypes, "sizeof", return_value=8),
              patch.object(ctypes, "windll", types.SimpleNamespace(kernel32=types.SimpleNamespace(
                  IsProcessorFeaturePresent=feature)), create=True),
              patch.object(self.module.log, "error") as error,
              patch.object(self.gui.settingsDialogs, "NVDASettingsDialog",
                           types.SimpleNamespace(categoryClasses=[]), create=True),
              patch.object(self.module, "_updater", None)):
            self.module.GlobalPlugin()
            self.assertFalse(fixture.driver_module.SynthDriver.check())
            error.assert_called_once()
            self.assertIn("AVX2", str(error.call_args.args))
        self.gui.messageBox.assert_not_called()

    def test_missing_adapter_preference_is_preserved_and_switches_by_id(self):
        unavailable, present = "ab" * 16, "cd" * 16
        self.module._settings.save_gpu_adapter(unavailable)
        panel = self.module.PhononSettingsPanel()
        panel.makeSettings(object())
        panel.applyGraphicsAdapters([(present, "Discrete test GPU")])
        self.assertEqual(panel.adapter.choices, ["Automatic", "Discrete test GPU", "Previously selected GPU (unavailable)"])
        self.assertEqual(panel.adapter.GetSelection(), 2)
        panel.onSave()
        self.assertEqual(self.module._settings.gpu_adapter(), unavailable)
        panel.adapter.SetSelection(1)
        panel.onSave()
        self.assertEqual(self.module._settings.gpu_adapter(), present)

    def test_gpu_updates_and_help_have_unique_mnemonics(self):
        labels = [control.label for control in self.panel.children]
        self.assertEqual(labels, ["Use &GPU acceleration when available", "Graphics &adapter:", "&Status:", "&Retry GPU",
            "Reading fallback la&nguage:", "Reading fallback &voice:", "Voices for &tagged languages...", "Manage &languages...", "&Manage imported voices...",
            "Check for &updates:", "&Check for updates now", "&Help"])
        self.assertEqual([label.split("&", 1)[1][0].lower() for label in labels], ["g", "a", "s", "r", "n", "v", "t", "l", "m", "u", "c", "h"])
        self.assertFalse(self.panel.gpu.GetValue())
        self.assertEqual(self.panel.interval.name, "Check for updates")
        self.assertEqual(self.panel.interval.choices, ["Never", "Hourly", "Daily"])
        self.assertEqual(self.panel.interval.GetSelection(), 2)
        self.assertFalse(hasattr(self.panel, "onUse"))

    def test_backend_status_does_not_probe_or_assume_gpu(self):
        self.assertTrue(hasattr(self.panel, "backend"))
        self.assertIn("not running", self.panel.backend.GetValue())
        for value, expected in (("starting", "Initializing"), ("gpu", "GPU (Vulkan)"),
                                ("cpu", "GPU disabled"), ("cpu-fallback", "fallback")):
            synth = types.SimpleNamespace(name="phononLocal", backendStatus=value)
            with patch.object(fixture.handler, "getSynth", return_value=synth):
                self.panel.refreshBackend()
                self.assertIn(expected, self.panel.backend.GetValue())

    def test_retry_uses_saved_gpu_settings_and_announces_outcome(self):
        old = types.SimpleNamespace(name="phononLocal", backendStatus="cpu-fallback")
        new = types.SimpleNamespace(name="phononLocal", backendStatus="starting")
        message = sys.modules["ui"].message
        self.assertFalse(self.panel.retryGpu.enabled)
        self.module._settings.save_use_gpu(True)
        self.panel.gpu.SetValue(True)
        with (patch.object(fixture.handler, "getSynth", return_value=old) as current,
              patch.object(fixture.handler, "setSynth", return_value=True, create=True) as reload,
              patch.object(sys.modules["speech"], "cancelSpeech", create=True) as cancel,
              patch.object(self.module._runtime, "prepare_gpu_retry", return_value=False, create=True) as prepare):
            self.panel.refreshBackend()
            self.assertTrue(self.panel.retryGpu.enabled)
            self.panel.retryGpu.bindings["button"](None)
            prepare.assert_called_once_with("")
            reload.assert_not_called()
            cancel.assert_not_called()
            self.assertIn("previous GPU attempt", message.call_args.args[0])

            def switch(name):
                current.return_value = new
                return True
            reload.side_effect = switch
            prepare.return_value = True
            self.panel.retryGpu.bindings["button"](None)
            reload.assert_called_once_with("phononLocal")
            cancel.assert_called_once()
            self.assertTrue(self.panel.backend.focused)
            self.assertFalse(self.panel.retryGpu.enabled)
            self.panel.retryGpu.bindings["button"](None)
            reload.assert_called_once()
            new.backendStatus = "gpu"
            self.panel.refreshBackend()
            self.assertEqual(message.call_args.args[0], "Phonon is now using the GPU.")
            message.reset_mock()
            self.panel.refreshBackend()
            message.assert_not_called()
        self.assertTrue(self.module._settings.use_gpu())

    def test_manage_languages_is_in_tab_order_before_imports_and_updates(self):
        catalogue = types.SimpleNamespace(is_file=lambda: True)
        with (patch.object(self.module._language_packs, "CATALOGUE", catalogue),
              patch.object(self.module._language_packs, "catalogue", return_value={})):
            panel = self.module.PhononSettingsPanel()
            panel.makeSettings(object())
        self.assertEqual(panel.children[6:10], [panel.tagged, panel.languages, panel.imports, panel.interval])
        self.assertEqual(panel.languages.label, "Manage &languages...")
        self.assertEqual(panel.languages.bindings["button"], panel.onManageLanguages)

    def test_tagged_button_opens_without_fallback_and_applies_only_on_ok(self):
        catalogue = {"Coralie": fixture.handler.VoiceInfo("Coralie", "Coralie", "fr_FR")}
        draft = {"fr": "Coralie"}
        dialog = MagicMock()
        dialog.__enter__.return_value = dialog
        dialog.ShowModal.side_effect = [0, 1]
        self.assertEqual(self.panel._selectedFallbackVoice(), "")
        with (patch.object(self.module.wx, "Dialog", return_value=dialog, create=True) as open_dialog,
              patch.object(self.module.wx, "ID_OK", 1, create=True),
              patch.object(self.module, "voice_catalogue", return_value=catalogue),
              patch.object(self.module, "_taggedVoiceControls", return_value=(None, None, [], draft)) as controls):
            self.panel.tagged.bindings["button"](None)
            open_dialog.assert_called_once_with(self.panel, title="Voices for tagged languages")
            controls.assert_called_once_with(dialog, catalogue, {})
            self.assertEqual(self.panel._taggedVoices, {})
            self.panel.tagged.bindings["button"](None)
        self.assertEqual(self.panel._taggedVoices, draft)
        self.assertTrue(self.panel.fallbackLanguage.enabled)

    def test_manage_dialog_receives_complete_catalogue_including_installed_packs(self):
        packages = self.module._language_packs
        rows = {
            "nl": packages.Package("nl", "1", 105_000_000, "ab" * 32),
            "sv": packages.Package("sv", "1", 104_000_000, "cd" * 32),
        }
        with (patch.object(packages, "catalogue", return_value=rows),
              patch.object(self.module, "_manageLanguages") as manage,
              patch.object(packages, "download") as download):
            self.panel.onManageLanguages(None)
        manage.assert_called_once_with(self.panel, rows)
        download.assert_not_called()

    def test_backend_is_read_only_and_tabbable_after_gpu(self):
        self.assertEqual(self.panel.backend.style, self.module.wx.TE_READONLY | self.module.wx.TE_MULTILINE)
        self.assertEqual(self.panel.children[:6], [self.panel.gpu, self.panel.adapter, self.panel.backend, self.panel.retryGpu,
                         self.panel.fallbackLanguage, self.panel.fallbackVoice])

    def test_fallback_choice_filters_voices_and_none_turns_it_off(self):
        voices = {name: fixture.handler.VoiceInfo(name, name, language)
                  for name, language in (("Asma", "ar"), ("Freya", "en_GB"), ("Tilly", "en_GB"))}
        with patch.object(self.module, "voice_catalogue", return_value=voices):
            panel = self.module.PhononSettingsPanel()
            panel.makeSettings(object())
            self.assertEqual(panel.fallbackLanguage.choices, ["None", "ar", "en_GB"])
            self.assertFalse(panel.fallbackVoice.enabled)
            panel.fallbackLanguage.SetSelection(2)
            panel._onFallbackLanguage(None)
            self.assertEqual(panel.fallbackVoice.choices, ["Freya", "Tilly"])
            panel.fallbackVoice.SetSelection(1)
            active = types.SimpleNamespace(name="phononLocal", setFallbackVoice=Mock(), setTaggedVoices=Mock())
            with patch.object(fixture.handler, "getSynth", return_value=active):
                panel.onSave()
                self.assertEqual(self.module._settings.fallback_voice(), "Tilly")
                active.setFallbackVoice.assert_called_with("Tilly")
                reopened = self.module.PhononSettingsPanel()
                reopened.makeSettings(object())
                self.assertEqual(reopened._selectedFallbackVoice(), "Tilly")
                panel.fallbackLanguage.SetSelection(0)
                panel._onFallbackLanguage(None)
                panel.onSave()
                active.setFallbackVoice.assert_called_with("")
                self.assertFalse(panel.fallbackVoice.enabled)

    def test_backend_refresh_does_not_rewrite_unchanged_text(self):
        original = self.panel.backend.SetValue
        self.panel.backend.SetValue = Mock(side_effect=original)
        self.panel.refreshBackend()
        self.panel.refreshBackend()
        self.panel.backend.SetValue.assert_not_called()

    def test_backend_timer_stops_outside_active_panel(self):
        self.panel.onPanelActivated()
        self.panel._backendTimer.Start.assert_called_once_with(1000)
        self.panel.onPanelDeactivated()
        self.panel._backendTimer.Stop.assert_called_once_with()
        event = types.SimpleNamespace(GetEventObject=lambda: self.panel, Skip=Mock())
        self.panel.onBackendDestroy(event)
        self.assertEqual(self.panel._backendTimer.Stop.call_count, 2)
        event.Skip.assert_called_once_with()

    def test_each_update_interval_is_saved_and_applied(self):
        updater = Mock()
        with patch.object(self.module, "_updater", updater):
            for selection, value in enumerate(("never", "hourly", "daily")):
                with self.subTest(value=value):
                    self.panel.interval.SetSelection(selection)
                    self.panel.onSave()
                    self.assertEqual(fixture.config.conf["phononLocalUpdates"]["interval"], value)
                    updater.setInterval.assert_called_with(value)

    def test_save_without_updater(self):
        self.panel.interval.SetSelection(0)
        self.panel.onSave()
        self.assertEqual(fixture.config.conf["phononLocalUpdates"]["interval"], "never")

    def test_gpu_preference_round_trips_and_rejects_ambiguous_values(self):
        for enabled in (True, False):
            self.panel.gpu.SetValue(enabled)
            self.panel.onSave()
            self.assertIs(self.module._settings.use_gpu(), enabled)
        with self.assertRaises(ValueError):
            self.module._settings.save_use_gpu('false')

    def test_missing_preference_defaults_to_gpu_without_overriding_opt_out(self):
        fixture.config.conf['phononLocalEngine'].pop('useGpu')
        panel = self.module.PhononSettingsPanel()
        panel.makeSettings(object())
        self.assertTrue(panel.gpu.GetValue())
        self.assertEqual(fixture.config.conf.spec['phononLocalEngine']['useGpu'], 'boolean(default=True)')
        self.module._settings.save_use_gpu(False)
        self.assertFalse(self.module._settings.use_gpu())

    def test_check_now_button_dispatches_only_when_updater_exists(self):
        handler = self.panel.check.bindings["button"]
        handler(None)
        updater = Mock()
        with patch.object(self.module, "_updater", updater):
            handler(None)
        updater.checkNow.assert_called_once_with()

    def test_help_button_opens_manual(self):
        self.addon.getCodeAddon = lambda: types.SimpleNamespace(getDocFilePath=lambda: "manual.html")
        with patch.object(self.module.os, "startfile") as startfile:
            self.panel.help.bindings["button"](None)
        startfile.assert_called_once_with("manual.html")

    def test_missing_manual_reports_error(self):
        for addon in (None, types.SimpleNamespace(getDocFilePath=lambda: None)):
            with self.subTest(addon=addon):
                self.addon.getCodeAddon = lambda: addon
                self.gui.messageBox.reset_mock()
                self.panel.onHelp(None)
                self.gui.messageBox.assert_called_once_with(
                    "The Phonon manual could not be found.", "Phonon help", 12)


if __name__ == "__main__":
    unittest.main()
