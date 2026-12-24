# SPDX-License-Identifier: GPL-2.0-or-later
import os
from pathlib import Path
import subprocess
import threading

import addonHandler
import config
import globalPluginHandler
import globalVars
import gui
import gui.guiHelper
import gui.settingsDialogs
import wx
import speech
import synthDriverHandler
import languageHandler
import nvwave
import ui
from logHandler import log

from synthDrivers.phononLocal import GROUPS, MODEL_GROUPS, normalise, stock_voice_files, voice_catalogue, _imports, _language_packs, _runtime, _settings
from synthDrivers.phononLocal._audio import Processor
if _runtime.WINDOWS:
    from ._updater import GitHubReleaseUpdater

addonHandler.initTranslation()

_packJobs = _language_packs.PackJobs()


def _refreshLanguageVoices():
    synth = synthDriverHandler.getSynth()
    if getattr(synth, "name", None) == "phononLocal":
        synth.refreshLanguagePacks()
_updater = None


def _reportVoiceError(message):
    gui.messageBox(message, _("Phonon voices"), wx.OK | wx.ICON_ERROR)


_SAMPLES = {
    "en": "Hello. This is a preview of the selected voice.",
    "fr": "Bonjour. Voici un extrait de la voix choisie.",
    "de": "Guten Tag. So klingt die ausgewählte Stimme.",
    "es": "Hola. Así suena la voz seleccionada.",
    "pt": "Olá. Esta é uma amostra da voz selecionada.",
    "ar": "مرحبًا، هذه عينة من الصوت الذي اخترته.",
    "fi": "Hei. Kuuntelet valitsemasi äänen näytettä.",
    "hi": "नमस्ते। यह चुनी हुई आवाज़ का एक नमूना है।",
    "it": "Ciao. Questo è un esempio della voce selezionata.",
    "ja": "こんにちは。選択した音声のサンプルです。",
    "ko": "안녕하세요. 선택하신 음성의 예시입니다.",
    "no": "Hei. Her er en prøve på stemmen du valgte.",
    "nl": "Hallo. Dit is een voorbeeld van de gekozen stem.",
    "pl": "Dzień dobry. To jest próbka wybranego głosu.",
    "sv": "Hej. Det här är ett prov på den valda rösten.",
}


def _taggedVoiceControls(dialog, catalogue, mappings):
    helper = gui.guiHelper.BoxSizerHelper(dialog, orientation=wx.VERTICAL)
    groups = {}
    for voice in catalogue.values():
        locale = voice.language.replace('-', '_').lower()
        base = locale.split('_')[0]
        groups.setdefault(base, []).append(voice)
        if locale != base:
            groups.setdefault(locale, []).append(voice)
    for key in mappings:
        groups.setdefault(key, [])
    labels = {key: languageHandler.getLanguageDescription(key) or key for key in groups}
    locales = sorted(groups, key=lambda key: (labels[key].casefold(), key))
    lang = helper.addLabeledControl(_("&Language:"), wx.Choice, choices=[labels[key] for key in locales])
    voice = helper.addLabeledControl(_("&Voice:"), wx.Choice, choices=[])
    lang.SetName(_("Language"))
    voice.SetName(_("Voice"))
    draft = dict(mappings)
    ids = []

    def populate(event=None):
        key = locales[lang.GetSelection()]
        ordered = sorted(groups[key], key=lambda item: (item.displayName.casefold(), item.id))
        ids[:] = [None, *(item.id for item in ordered)]
        names = [_("No mapping"), *(item.displayName for item in ordered)]
        saved = draft.get(key)
        if saved is not None and saved not in ids:
            ids.append(saved)
            names.append(_("Unavailable saved voice"))
        voice.SetItems(names)
        voice.SetSelection(ids.index(saved))

    def select(event=None):
        key = locales[lang.GetSelection()]
        value = ids[voice.GetSelection()]
        if value is None:
            draft.pop(key, None)
        else:
            draft[key] = value

    lang.Bind(wx.EVT_CHOICE, populate)
    voice.Bind(wx.EVT_CHOICE, select)
    helper.addItem(dialog.CreateButtonSizer(wx.OK | wx.CANCEL))
    dialog.SetSizerAndFit(helper.sizer)
    if locales:
        lang.SetSelection(0)
        populate()
        lang.SetFocus()
    else:
        lang.Disable()
        voice.Disable()
    return lang, voice, locales, draft


def _voiceDetails(parent, locales, name, data, existing=None):
    with wx.Dialog(parent, title=_("Change voice language") if existing else _("Import voice")) as form:
        helper = gui.guiHelper.BoxSizerHelper(form, orientation=wx.VERTICAL)
        naming = None
        if not existing:
            naming = helper.addLabeledControl(_("&Voice name:"), wx.TextCtrl)
            naming.SetValue(name)
        languages = [_("Choose a language")] + [languageHandler.getLanguageDescription(code) or code for code in locales]
        choice = helper.addLabeledControl(_("Spoken &language:"), wx.Choice, choices=languages)
        choice.SetSelection(locales.index(existing) + 1 if existing in locales else 0)
        play = helper.addItem(wx.Button(form, label=_("&Preview voice")))
        stop = helper.addItem(wx.Button(form, label=_("&Stop preview")))
        stop.Disable()
        save = helper.addItem(wx.Button(form, wx.ID_OK, label=_("Sa&ve") if existing else _("&Import")))
        helper.addItem(wx.Button(form, wx.ID_CANCEL, label=_("&Cancel")))
        form.SetSizerAndFit(helper.sizer)
        cancel = threading.Event()
        player = None
        closed = False

        def stopPreview(event=None):
            cancel.set()
            if player is not None:
                player.stop()

        def finish(failure):
            nonlocal player
            if closed:
                return
            player = None
            play.Enable()
            stop.Disable()
            if failure and not cancel.is_set():
                _reportVoiceError(_("Phonon could not preview this voice."))

        def start(event):
            nonlocal player
            selected = choice.GetSelection()
            locale = locales[selected - 1] if selected > 0 else "en_US"
            code = _runtime.language(locale)
            sample = _SAMPLES[code]
            device = config.conf["audio"]["outputDevice"]
            player = nvwave.WavePlayer(1, _runtime.SAMPLE_RATE, 16, outputDevice=device)
            output = player
            cancel.clear()
            play.Disable()
            stop.Enable()
            stop.SetFocus()

            def run():
                engine = None
                failed = False
                try:
                    model = _runtime.import_model(locale, _runtime.language_models(_runtime.MODEL))
                    engine = _runtime.Engine(model=model, locale=code)
                    processor = Processor(50, 50, 100, False)

                    def feed(pcm, count):
                        if cancel.is_set():
                            return False
                        audio = processor.process(pcm, count)
                        if audio:
                            output.feed(audio)
                        return not cancel.is_set()

                    engine.speak(sample, "", locale, cancel, feed, draft=data)
                    if not cancel.is_set():
                        output.feed(processor.finish())
                        output.idle()
                except Exception:
                    failed = True
                    log.exception("Phonon voice preview failed")
                finally:
                    if engine is not None:
                        engine.close()
                    output.close()
                    wx.CallAfter(finish, failed)

            threading.Thread(target=run, name="Phonon voice preview", daemon=True).start()

        def updateSave(event=None):
            save.Enable(choice.GetSelection() > 0 and (naming is None or bool(naming.GetValue().strip())))

        play.Bind(wx.EVT_BUTTON, start)
        stop.Bind(wx.EVT_BUTTON, stopPreview)
        choice.Bind(wx.EVT_CHOICE, updateSave)
        if naming is not None:
            naming.Bind(wx.EVT_TEXT, updateSave)
        updateSave()
        (naming if naming is not None else choice).SetFocus()
        try:
            if form.ShowModal() == wx.ID_OK and choice.GetSelection() > 0:
                return naming.GetValue() if naming is not None else name, locales[choice.GetSelection() - 1]
        finally:
            closed = True
            stopPreview()


def _installedVoiceLocales():
    return sorted(_runtime.import_locales(_runtime.language_models(_runtime.MODEL)),
                  key=lambda code: languageHandler.getLanguageDescription(code) or code)


def _importVoice(parent, name, data):
    details = _voiceDetails(parent, _installedVoiceLocales(), name, data)
    if details is None:
        return None
    try:
        return _imports.save_voice(_imports.profile_root(), data, *details,
                                   lambda draft: _runtime.validate_import(draft, details[1]))
    except (OSError, ValueError, _runtime.NativeError):
        _reportVoiceError(_("Could not import this voice. Choose a compatible Phonon .safetensors file and enter a valid name."))
        return None


def _manageVoices(parent):
    root = _imports.profile_root()
    dialog = wx.Dialog(parent, title=_("Manage imported Phonon voices"))
    try:
        helper = gui.guiHelper.BoxSizerHelper(dialog, orientation=wx.VERTICAL)
        voices = helper.addLabeledControl(_("&Imported voices:"), wx.ListBox)
        voices.SetName(_("Imported voices"))
        add = helper.addItem(wx.Button(dialog, label=_("&Add voice...")))
        edit = helper.addItem(wx.Button(dialog, label=_("&Change language...")))
        remove = helper.addItem(wx.Button(dialog, label=_("&Remove voice")))
        close = helper.addItem(wx.Button(dialog, wx.ID_CLOSE, label=_("&Done")))
        dialog.SetEscapeId(wx.ID_CLOSE)
        dialog.SetSizerAndFit(helper.sizer)
        entries = ()

        def updateRemoval(event=None):
            remove.Enable(voices.GetSelection() != wx.NOT_FOUND)
            edit.Enable(remove.IsEnabled())

        def refresh(preferred=None):
            nonlocal entries
            try:
                entries = _imports.list_voices(root)
            except OSError:
                entries = ()
                _reportVoiceError(_("Phonon could not read the imported voice folder."))
            available = set(_installedVoiceLocales())
            labels = []
            for voice in entries:
                label = _("{name}, {language}").format(name=voice.name,
                    language=languageHandler.getLanguageDescription(voice.locale) or voice.locale)
                labels.append(label if voice.locale in available else _("{voice}; language pack not installed").format(voice=label))
            voices.Set(labels)
            if entries:
                voices.SetSelection(next((index for index, voice in enumerate(entries) if voice.id == preferred), 0))
            updateRemoval()
            synth = synthDriverHandler.getSynth()
            if getattr(synth, "name", None) == "phononLocal":
                synth.refreshImportedVoices()

        def onAdd(event):
            with wx.FileDialog(dialog, _("Choose a Phonon voice"), wildcard=_("Phonon voice (*.safetensors)|*.safetensors"),
                               style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as picker:
                if picker.ShowModal() != wx.ID_OK:
                    return
                path = Path(picker.GetPath())
            try:
                data = _imports.read_source(path)
            except (OSError, ValueError, _runtime.NativeError):
                _reportVoiceError(_("Could not import this voice. Choose a compatible Phonon .safetensors file and enter a valid name."))
                return
            voice = _importVoice(dialog, path.stem[:_imports.MAX_NAME], data)
            if voice is not None:
                refresh(voice.id)
                voices.SetFocus()

        def onEdit(event):
            index = voices.GetSelection()
            if not 0 <= index < len(entries):
                return
            voice = entries[index]
            try:
                data = _imports.read_voice(root, voice.id)
                details = _voiceDetails(dialog, _installedVoiceLocales(), voice.name, data, voice.locale)
                if details is not None:
                    _runtime.validate_import(data, details[1])
                    _imports.update_locale(root, voice.id, details[1])
                    refresh(voice.id)
            except (OSError, ValueError, _runtime.NativeError):
                _reportVoiceError(_("Could not change the language of this voice."))
            voices.SetFocus()

        def onRemove(event):
            index = voices.GetSelection()
            if not 0 <= index < len(entries):
                return
            voice = entries[index]
            if gui.messageBox(_("Remove the imported voice {name}?").format(name=voice.name),
                              _("Phonon voices"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION) != wx.YES:
                return
            try:
                _imports.remove_voice(root, voice.id)
            except (OSError, ValueError):
                _reportVoiceError(_("Could not completely remove the imported voice."))
            refresh()
            (voices if entries else add).SetFocus()

        voices.Bind(wx.EVT_LISTBOX, updateRemoval)
        add.Bind(wx.EVT_BUTTON, onAdd)
        edit.Bind(wx.EVT_BUTTON, onEdit)
        remove.Bind(wx.EVT_BUTTON, onRemove)
        close.Bind(wx.EVT_BUTTON, lambda event: dialog.EndModal(wx.ID_CLOSE))
        refresh()
        (voices if entries else add).SetFocus()
        dialog.ShowModal()
    finally:
        dialog.Destroy()


def _manageLanguages(parent, items):
    root = _language_packs.model_root()
    installedOnOpen = _language_packs.installed(root, items)
    rows = sorted(
        ((languageHandler.getLanguageDescription(locale) or locale, items[code])
         for locale in MODEL_GROUPS if (code := _runtime.language(locale)) in items),
        key=lambda pair: (pair[1].code not in installedOnOpen, pair[0].casefold()),
    )
    with wx.Dialog(parent, title=_("Manage Phonon languages"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dialog:
        helper = gui.guiHelper.BoxSizerHelper(dialog, orientation=wx.VERTICAL)
        listing = helper.addItem(wx.ListCtrl(dialog, style=wx.LC_REPORT, size=(550, 250)))
        listing.SetName(_("Optional languages"))
        for index, (label, width) in enumerate(((_("Language"), 185), (_("Download size"), 115), (_("Status"), 230))):
            listing.InsertColumn(index, label, width=width)
        for index, (name, item) in enumerate(rows):
            listing.InsertItem(index, name)
            listing.SetItem(index, 1, _("{size:.0f} MB").format(size=item.size / 1_000_000))
        selectAll = helper.addItem(wx.Button(dialog, label=_("Select &all")))
        download = helper.addItem(wx.Button(dialog, label=_("&Download selected")))
        remove = helper.addItem(wx.Button(dialog, label=_("&Remove selected")))
        cancel = helper.addItem(wx.Button(dialog, label=_("Cancel do&wnload")))
        close = helper.addItem(wx.Button(dialog, wx.ID_CLOSE, label=_("&Close")))
        dialog.SetEscapeId(wx.ID_CLOSE)
        dialog.SetSizerAndFit(helper.sizer)
        timer = wx.Timer(dialog)
        cached = None
        installed = {}
        pending = set()
        shown = {}
        labels = {
            "available": _("Available"), "installed": _("Installed"), "queued": _("Queued"),
            "downloading": _("Downloading, {percent}%"), "removing": _("Removing"), "cancelled": _("Cancelled"),
            "download-failed": _("Download failed. Try again."), "remove-failed": _("Could not remove all files. Try again."),
        }

        def selected(action):
            result = []
            row = listing.GetFirstSelected()
            while row != wx.NOT_FOUND:
                name, item = rows[row]
                is_installed = item.code in installed or item.code in pending
                if is_installed == (action == "remove"):
                    result.append((name, item))
                row = listing.GetNextSelected(row)
            return result

        def update(event=None):
            nonlocal cached, installed, pending
            busy, activity = _packJobs.snapshot()
            stages = {code: state for code, (state, percent) in activity.items()}
            if cached != stages:
                cached = stages
                installed = _language_packs.installed(root, items)
                pending = {item.code for item in items.values() if _language_packs.removal_pending(root, item)}
            for index, (name, item) in enumerate(rows):
                state, percent = activity.get(item.code, ("installed" if item.code in installed else "available", 0))
                if item.code in pending and state not in ("queued", "removing"):
                    state = "remove-failed"
                label = labels[state].format(percent=percent)
                if shown.get(index) != label:
                    listing.SetItem(index, 2, label)
                    shown[index] = label
            download.Enable(not busy and bool(selected("download")))
            remove.Enable(not busy and bool(selected("remove")))
            cancel.Enable(busy)
            cancelLabel = _("Cancel remo&val") if "removing" in stages.values() else _("Cancel do&wnload")
            if cancel.GetLabel() != cancelLabel:
                cancel.SetLabel(cancelLabel)
            label = _("C&lear selection") if listing.GetSelectedItemCount() == len(rows) else _("Select &all")
            if selectAll.GetLabel() != label:
                selectAll.SetLabel(label)
            selectAll.Enable(bool(rows))

        def start(action):
            selection = selected(action)
            if not selection:
                return
            if action == "remove" and gui.messageBox(
                    _("Remove these Phonon languages? {names}").format(names=", ".join(name for name, item in selection)),
                    _("Manage Phonon languages"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, parent=dialog) != wx.YES:
                return
            names = {item.code: name for name, item in selection}
            _packJobs.start([item for name, item in selection], action, finished=lambda: None,
                            changed=lambda: wx.CallAfter(_refreshLanguageVoices),
                            completed=lambda item: wx.CallAfter(
                                ui.message, _("{language} is ready.").format(language=names[item.code])))
            update()
            listing.SetFocus()

        def setAll(on):
            for index in range(len(rows)):
                listing.Select(index, on)
            update()

        def onSelectAllKey(event):
            if listing.HasFocus() and event.ControlDown() and event.GetKeyCode() == ord("A"):
                setAll(True)
                return
            event.Skip()

        selectAll.Bind(wx.EVT_BUTTON, lambda event: setAll(listing.GetSelectedItemCount() != len(rows)))
        for control, action in ((download, "download"), (remove, "remove")):
            control.Bind(wx.EVT_BUTTON, lambda event, action=action: start(action))
        cancel.Bind(wx.EVT_BUTTON, lambda event: _packJobs.cancel())
        close.Bind(wx.EVT_BUTTON, lambda event: dialog.EndModal(wx.ID_CLOSE))
        listing.Bind(wx.EVT_LIST_ITEM_SELECTED, update)
        listing.Bind(wx.EVT_LIST_ITEM_DESELECTED, update)
        dialog.Bind(wx.EVT_CHAR_HOOK, onSelectAllKey)
        dialog.Bind(wx.EVT_TIMER, update, timer)
        update()
        if rows:
            listing.Select(0)
        listing.SetFocus()
        timer.Start(250)
        try:
            dialog.ShowModal()
        finally:
            timer.Stop()


class PhononSettingsPanel(gui.settingsDialogs.SettingsPanel):
    title = _("Phonon")

    def makeSettings(self, settingsSizer):
        helper = gui.guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
        self.gpu = None
        self.retryGpu = None
        self._gpuRetrySynth = None
        self._adapterScanStarted = False
        self._adapterDestroyed = False
        self.interval = None
        if _runtime.gpu_supported():
            self.gpu = helper.addItem(wx.CheckBox(self, label=_("Use &GPU acceleration when available")))
            self.gpu.SetValue(_settings.use_gpu())
            self._adapterIds = [_settings.gpu_adapter()]
            self.adapter = helper.addLabeledControl(_("Graphics &adapter:"), wx.Choice, choices=[])
            self.adapter.SetName(_("Graphics adapter"))
            self.applyGraphicsAdapters([])
            self.gpu.Bind(wx.EVT_CHECKBOX, self.onGraphicsAcceleration)
        # Windows skips read-only single-line text controls during Tab navigation.
        self.backend = helper.addLabeledControl(_("&Status:"), wx.TextCtrl,
                                               style=wx.TE_READONLY | wx.TE_MULTILINE)
        self.backend.SetName(_("Status"))
        self.backend.SetValue("")
        if self.gpu is not None:
            self.retryGpu = helper.addItem(wx.Button(self, label=_("&Retry GPU")))
            self.retryGpu.Bind(wx.EVT_BUTTON, self.onRetryGpu)
            self.adapter.Bind(wx.EVT_CHOICE, self.refreshBackend)
        self.countStock()
        self._packStates = {}
        self.countImported()
        self.fallbackLanguage = helper.addLabeledControl(_("Reading fallback la&nguage:"), wx.Choice, choices=[])
        self.fallbackVoice = helper.addLabeledControl(_("Reading fallback &voice:"), wx.Choice, choices=[])
        self.fallbackLanguage.SetName(_("Reading fallback language"))
        self.fallbackVoice.SetName(_("Reading fallback voice"))
        self._fallbackLocales = []
        self._fallbackVoiceIds = []
        self._fallbackCatalogueKey = None
        self._taggedVoices = _settings.tagged_voices()
        self._refreshFallbackChoices(_settings.fallback_voice())
        self.fallbackLanguage.Bind(wx.EVT_CHOICE, self._onFallbackLanguage)
        self.tagged = helper.addItem(wx.Button(self, label=_("Voices for &tagged languages...")))
        self.tagged.Bind(wx.EVT_BUTTON, self.onTaggedVoices)
        self.refreshBackend()
        self._backendTimer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.refreshBackend, self._backendTimer)
        self.Bind(wx.EVT_WINDOW_DESTROY, self.onBackendDestroy)
        if _language_packs.CATALOGUE.is_file():
            self.languages = helper.addItem(wx.Button(self, label=_("Manage &languages...")))
            self.languages.Bind(wx.EVT_BUTTON, self.onManageLanguages)
        self.imports = helper.addItem(wx.Button(self, label=_("&Manage imported voices...")))
        self.imports.Bind(wx.EVT_BUTTON, self.onManage)
        if _runtime.WINDOWS:
            self.interval = helper.addLabeledControl(_("Check for &updates:"), wx.Choice,
                                                   choices=[_("Never"), _("Hourly"), _("Daily")])
            self.interval.SetName(_("Check for updates"))
            self.interval.SetSelection(_settings.INTERVALS.index(_settings.update_interval()))
            self.check = helper.addItem(wx.Button(self, label=_("&Check for updates now")))
            self.check.Bind(wx.EVT_BUTTON, self.onCheck)
        self.help = helper.addItem(wx.Button(self, label=_("&Help")))
        self.help.Bind(wx.EVT_BUTTON, self.onHelp)

    def onSave(self):
        fallback = self._selectedFallbackVoice()
        _settings.save_fallback_voice(fallback)
        _settings.save_tagged_voices(self._taggedVoices)
        synth = synthDriverHandler.getSynth()
        if getattr(synth, "name", "") == "phononLocal":
            synth.setFallbackVoice(fallback)
            synth.setTaggedVoices(self._taggedVoices)
        if self.gpu is not None:
            _settings.save_use_gpu(self.gpu.GetValue())
            index = self.adapter.GetSelection()
            if 0 <= index < len(self._adapterIds):
                _settings.save_gpu_adapter(self._adapterIds[index])
        if self.interval is not None:
            value = _settings.INTERVALS[self.interval.GetSelection()]
            _settings.save_interval(value)
            if _updater is not None:
                _updater.setInterval(value)
        self.refreshBackend()

    def onTaggedVoices(self, event):
        with wx.Dialog(self, title=_("Voices for tagged languages")) as dialog:
            _language, _voice, _keys, draft = _taggedVoiceControls(dialog, voice_catalogue(), self._taggedVoices)
            if dialog.ShowModal() == wx.ID_OK:
                self._taggedVoices = draft
                self._updateFallbackEnabled()

    def _selectedFallbackVoice(self):
        selected = self.fallbackVoice.GetSelection()
        return self._fallbackVoiceIds[selected] if 0 <= selected < len(self._fallbackVoiceIds) else ""

    def _refreshFallbackChoices(self, preferred=None):
        catalogue = voice_catalogue()
        key = tuple((voice.id, voice.language, voice.displayName) for voice in catalogue.values())
        if key == self._fallbackCatalogueKey:
            return
        self._fallbackCatalogueKey = key
        if preferred is None:
            preferred = self._selectedFallbackVoice()
        self._fallbackCatalogue = catalogue
        labels = {voice.language: languageHandler.getLanguageDescription(voice.language) or voice.language
                  for voice in catalogue.values()}
        locales = sorted(labels, key=lambda locale: labels[locale].casefold())
        self._fallbackLocales = ["", *locales]
        self.fallbackLanguage.SetItems([_("None"), *(labels[locale] for locale in locales)])
        voice = catalogue.get(preferred)
        self.fallbackLanguage.SetSelection(self._fallbackLocales.index(voice.language) if voice else 0)
        self._onFallbackLanguage(None, preferred)

    def _onFallbackLanguage(self, event, preferred=""):
        locale = self._fallbackLocales[self.fallbackLanguage.GetSelection()]
        voices = sorted((voice for voice in self._fallbackCatalogue.values() if voice.language == locale),
                        key=lambda voice: voice.displayName.casefold())
        self._fallbackVoiceIds = [voice.id for voice in voices]
        self.fallbackVoice.SetItems([voice.displayName for voice in voices])
        if voices:
            self.fallbackVoice.SetSelection(self._fallbackVoiceIds.index(preferred) if preferred in self._fallbackVoiceIds else 0)
        self._updateFallbackEnabled()

    def _updateFallbackEnabled(self):
        self.fallbackLanguage.Enable(True)
        self.fallbackVoice.Enable(bool(self._fallbackVoiceIds))

    def _canRetryGpu(self, synth):
        if (self.retryGpu is None or not self.gpu.GetValue() or not _settings.use_gpu()
                or getattr(synth, "name", None) != "phononLocal"
                or getattr(synth, "backendStatus", None) != "cpu-fallback"):
            return False
        index = self.adapter.GetSelection()
        return 0 <= index < len(self._adapterIds) and self._adapterIds[index] == _settings.gpu_adapter()

    def onRetryGpu(self, event):
        synth = synthDriverHandler.getSynth()
        if not self._canRetryGpu(synth):
            return
        if not _runtime.prepare_gpu_retry(_settings.gpu_adapter()):
            ui.message(_("The previous GPU attempt is still running. Phonon will keep using the CPU."))
            return
        # Reload only the active synth, using saved settings, like NVDA's Audio panel does.
        speech.cancelSpeech()
        if not synthDriverHandler.setSynth(synth.name):
            ui.message(_("Phonon could not be reloaded."))
            self.refreshBackend()
            return
        self._gpuRetrySynth = synthDriverHandler.getSynth()
        self.refreshBackend()
        self.backend.SetFocus()

    def refreshBackend(self, event=None):
        states = {code: status for code, (status, percent) in _packJobs.snapshot()[1].items()}
        if states != self._packStates:
            self._packStates = states
            self.countStock()
            self._refreshFallbackChoices()
        synth = synthDriverHandler.getSynth()
        if synth is None or getattr(synth, "name", "") != "phononLocal":
            text = _("Phonon is not running; backend has not been tested.")
        else:
            state = getattr(synth, "backendStatus", "unknown")
            text = {
                "starting": _("Initializing Phonon."),
                "gpu": _("GPU (Vulkan)."),
                "cpu": _("CPU (GPU disabled).") if _runtime.gpu_supported() else _("CPU."),
                "cpu-fallback": _("CPU fallback (GPU initialization unavailable)."),
                "failed": _("Phonon initialization or synthesis failed."),
                "stopped": _("Phonon is stopped."),
            }.get(state, _("Current engine has not reported its backend."))
            if state in ("cpu", "cpu-fallback"):
                architecture = {
                    "arm64": _("CPU (native ARM64)."),
                    "x64-on-arm64": _("CPU (x64 emulated on ARM)."),
                    "x64": _("CPU (native x64)."),
                }.get(getattr(synth, "backendCpuMode", None))
                if architecture:
                    text = architecture
                    if state == "cpu-fallback":
                        text += " " + _("GPU initialization unavailable.")
            gpu_name = getattr(synth, "backendGpuName", "")
            if gpu_name and state == "gpu":
                text = _("GPU (Vulkan): {name}.").format(name=gpu_name)
        summary = _("Built-in voices: {builtIn}. Imported voices: {imported}.").format(
            builtIn=self._stockCount, imported=self._importCount
        )
        if self._downloadedLanguages:
            summary += "\n" + _("Downloaded languages: {languages}.").format(
                languages=", ".join(self._downloadedLanguages)
            )
        text = summary + "\n" + text
        if self.backend.GetValue() != text:
            self.backend.SetValue(text)
        if self.retryGpu is not None:
            self.retryGpu.Enable(self._canRetryGpu(synth))
        if self._gpuRetrySynth is not None:
            if synth is not self._gpuRetrySynth:
                self._gpuRetrySynth = None
            elif synth.backendStatus != "starting":
                self._gpuRetrySynth = None
                if synth.backendStatus == "gpu":
                    ui.message(_("Phonon is now using the GPU."))
                elif synth.backendStatus == "cpu-fallback":
                    ui.message(_("GPU retry did not succeed. Phonon is still using the CPU."))

    def countImported(self):
        try:
            self._importCount = len(_imports.list_voices(_imports.profile_root()))
        except OSError:
            self._importCount = _("Unavailable")

    def countStock(self):
        files = stock_voice_files()
        self._stockCount = sum(normalise(name) in files for names in GROUPS.values() for name in names)
        try:
            installed = _language_packs.installed(_language_packs.model_root(), _language_packs.catalogue())
        except (OSError, ValueError, _language_packs.PackError):
            installed = {}
        self._downloadedLanguages = sorted(
            (languageHandler.getLanguageDescription(locale) or locale
             for locale in MODEL_GROUPS if _runtime.language(locale) in installed),
            key=str.casefold,
        )

    def onManageLanguages(self, event):
        try:
            items = _language_packs.catalogue()
        except (OSError, ValueError, _language_packs.PackError):
            _reportVoiceError(_("The Phonon language pack list is unavailable."))
            return
        if items:
            _manageLanguages(self, items)

    def onManage(self, event):
        _manageVoices(self)
        self.countImported()
        self._refreshFallbackChoices()
        self.refreshBackend()

    def onPanelActivated(self):
        super().onPanelActivated()
        self.countImported()
        self._refreshFallbackChoices()
        self.refreshBackend()
        self._backendTimer.Start(1000)
        self.onGraphicsAcceleration(None)

    def onGraphicsAcceleration(self, event):
        if self.gpu is None:
            return
        enabled = self.gpu.GetValue()
        self.adapter.Enable(enabled and len(self._adapterIds) > 1)
        if self.retryGpu is not None:
            self.retryGpu.Enable(self._canRetryGpu(synthDriverHandler.getSynth()))
        if not enabled or self._adapterScanStarted:
            return
        self._adapterScanStarted = True

        def scan():
            try:
                adapters = _runtime.gpu_adapters()
            except (OSError, _runtime.NativeError) as error:
                log.info("Phonon could not list graphics adapters: %s", error)
                adapters = []
            wx.CallAfter(self.applyGraphicsAdapters, adapters)

        threading.Thread(target=scan, daemon=True, name="Phonon graphics adapters").start()

    def applyGraphicsAdapters(self, adapters):
        if self._adapterDestroyed:
            return
        index = self.adapter.GetSelection()
        selected = self._adapterIds[index] if 0 <= index < len(self._adapterIds) else self._adapterIds[0]
        choices = [("", _("Automatic")), *adapters]
        if selected and selected not in {adapter_id for adapter_id, _ in choices}:
            choices.append((selected, _("Previously selected GPU (unavailable)")))
        self._adapterIds = [adapter_id for adapter_id, _ in choices]
        self.adapter.SetItems([name for _, name in choices])
        self.adapter.SetSelection(self._adapterIds.index(selected))
        self.adapter.Enable(self.gpu.GetValue() and len(choices) > 1)

    def onPanelDeactivated(self):
        self._backendTimer.Stop()
        super().onPanelDeactivated()

    def onBackendDestroy(self, event):
        if event.GetEventObject() is self:
            self._adapterDestroyed = True
            self._backendTimer.Stop()
        event.Skip()

    def onCheck(self, event):
        if _updater is not None:
            _updater.checkNow()

    def onHelp(self, event):
        addon = addonHandler.getCodeAddon()
        path = addon.getDocFilePath() if addon is not None else None
        if path:
            try:
                if _runtime.WINDOWS:
                    os.startfile(path)
                else:
                    subprocess.Popen(["xdg-open", path])
            except OSError:
                gui.messageBox(_("The Phonon manual could not be opened."), _("Phonon help"), wx.OK | wx.ICON_ERROR)
        else:
            gui.messageBox(_("The Phonon manual could not be found."), _("Phonon help"), wx.OK | wx.ICON_ERROR)


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    def __init__(self):
        global _updater
        super().__init__()
        self._registered = False
        self._updater = None
        self._writerChunks = None
        self._voiceFileTimer = None
        if getattr(globalVars.appArgs, "secure", False):
            return
        if _runtime.WINDOWS:
            reason = _runtime.windows_incompatibility()
            if reason:
                log.error("Phonon synthesizer unavailable: %s", reason)
            _settings.update_interval()
            _settings.use_gpu()
            self._updater = GitHubReleaseUpdater("phononLocal", "Phonon", "OnjLouis", "phononNVDA")
            _updater = self._updater
            self._updater.start()
        elif _runtime.LINUX and os.environ.get("XDG_RUNTIME_DIR"):
            self._voiceFileTimer = wx.CallLater(1000, self._pollVoiceFiles)
            threading.Thread(target=self._registerVoiceFiles, name="Phonon desktop file registration", daemon=True).start()
        categories = gui.settingsDialogs.NVDASettingsDialog.categoryClasses
        if PhononSettingsPanel not in categories:
            categories.append(PhononSettingsPanel)
        self._registered = True

    @staticmethod
    def _registerVoiceFiles():
        from . import _linux_voice_files

        try:
            _linux_voice_files.register()
        except OSError:
            log.warning("Phonon: could not register the desktop voice file handler", exc_info=True)

    def _pollVoiceFiles(self):
        from . import _linux_voice_files

        try:
            request = _linux_voice_files.receive()
            if request is None:
                return
            gui.mainFrame.prePopup()
            try:
                if _importVoice(gui.mainFrame, *request):
                    synth = synthDriverHandler.getSynth()
                    if getattr(synth, "name", None) == "phononLocal":
                        synth.refreshImportedVoices()
            finally:
                gui.mainFrame.postPopup()
        except (OSError, ValueError):
            log.debugWarning("Phonon: could not process the desktop voice file request", exc_info=True)
        finally:
            if self._registered:
                self._voiceFileTimer = wx.CallLater(1000, self._pollVoiceFiles)

    def event_gainFocus(self, obj, nextHandler):
        try:
            if self._registered and _runtime.WINDOWS and obj.appModule.appName in ("soffice", "fedra"):
                if self._writerChunks is None:
                    from ._writer import WriterChunks

                    self._writerChunks = WriterChunks()
                self._writerChunks.attach(obj)
        finally:
            nextHandler()

    event_documentLoadComplete = event_gainFocus

    def terminate(self):
        global _updater
        self._registered, registered = False, self._registered
        if self._voiceFileTimer is not None:
            self._voiceFileTimer.Stop()
            from . import _linux_voice_files

            try:
                _linux_voice_files.stop_listening()
            except OSError:
                pass
        if self._writerChunks is not None:
            self._writerChunks.close()
        _packJobs.cancel()
        if self._updater is not None:
            self._updater.stop()
        if _updater is self._updater:
            _updater = None
        categories = gui.settingsDialogs.NVDASettingsDialog.categoryClasses
        if registered and PhononSettingsPanel in categories:
            categories.remove(PhononSettingsPanel)
        super().terminate()
