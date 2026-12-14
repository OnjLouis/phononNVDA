# SPDX-License-Identifier: GPL-2.0-or-later
"""Warn when the current Windows host cannot use the speech runtime."""

import ctypes
import sys

import addonHandler
import gui
import wx


PF_AVX2_INSTRUCTIONS_AVAILABLE = 40


def onInstall():
    if sys.platform != "win32":
        return
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        addonHandler.initTranslation()
        reason = _("Phonon requires 64-bit NVDA. This copy of NVDA is 32-bit.")
    elif not ctypes.windll.kernel32.IsProcessorFeaturePresent(PF_AVX2_INSTRUCTIONS_AVAILABLE):
        addonHandler.initTranslation()
        reason = _("Phonon requires AVX2. Windows reports that AVX2 is not available on this computer.")
    else:
        return

    # A portable copy may be prepared here and used on a different computer.
    message = _("{reason}\n\nYou can still install Phonon for use on a compatible computer.").format(reason=reason)
    gui.messageBox(message, _("Phonon compatibility warning"), wx.OK | wx.ICON_WARNING)
