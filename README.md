# Phonon for NVDA

Offline speech using Gradium's multilingual Phonon engine. Includes 107 voices
for English, French, German, Spanish and Portuguese. The model and voices are
included, with no first-use download required. Ten more languages are
available as optional downloads and work offline once installed.

## App support and voice requests

Think of this app as the shopkeeper and Gradium as the maker. We make
Gradium's voices available on this platform and help when they don't work
here. Gradium makes the speech models and decides what to add to them.

- Report problems with installation, downloads, accessibility, voice imports,
  or playback in [this app's GitHub issues](https://github.com/OnjLouis/phononNVDA/issues).
- Request new voices, languages, or expressive and emotional speaking styles
  through [Gradium's Phonon feedback form](https://gradium.ai/feedback?product=on-device-tts&type=improvement).

## Changelog

### 2.0.20 (Windows) and 2.0.21 (Linux)

Full slash dates now use local month names or the usual spoken date form in all 15 languages. For ambiguous dates, US English reads month first and UK English reads day first. Polish scores and ratios use clearer number endings. Polish list positions are also clearer after desktop labels, including names ending in numbers or dates.

Short calendar dates such as Mon 28 Dec are expanded in context. Portuguese voices read plain hundreds and thousands more reliably.

Thanks to kazek5p-git for the Polish improvements.

### 2.0.19 (Windows) and 2.0.20 (Linux)

German voices read take numbers and recording filenames more reliably. Common fractions before units, ratios and scores have clearer readings in more languages. Korean and Japanese voices no longer treat the hyphen in supported recording labels as a minus sign. Swedish technical names and sentence breaks around abbreviations and decimals have also improved.

### 2.0.18 (Windows) and 2.0.19 (Linux)

- French voices now spell out list positions such as 11 sur 33 to help prevent skipped or repeated numbers.

### 2.0.17 (Windows)

- All ten downloadable languages now read emoji names, including flags and joined emoji.
- Improved Arabic letter names and vowel marks, and French numbers, dates and abbreviations.

### 2.0.18 (Linux only)

- All ten downloadable languages now read emoji names, including flags and joined emoji.
- Improved Arabic letter names and vowel marks, and French number and date readings.

[Download Phonon for LINDA](https://github.com/OnjLouis/phononNVDA/releases/download/linda-v2.0.21/phonon-linda-linux-x86_64-2.0.21.nvda-addon).

### 2.0.17 (Linux only)

- English voices distinguish scores from times, read fractions in context and
  expand compact durations such as `1m 39s`.
- Clearer dates, battery and energy units, chapter numbers and long identifiers.
  A bare slash pair can still be a date. Hyphens in addresses and options are preserved.

### 2.0.16 (Windows)

NVDA has the same English reading improvements as LINDA 2.0.17.
The Windows updater uses the latest Windows release, not the LINDA tag.

### 2.0.16 (Linux only)

LINDA now supports Vulkan acceleration, adapter selection and Retry GPU.
Speech continues on the CPU if the graphics device is unavailable or the
worker stops responding. Thanks to [masonasons](https://github.com/masonasons)
for the implementation and Radeon testing.

### 2.0.15

- Polish speech reads REAPER item positions, x64/x86 labels, quantities and
  named-month dates more reliably. Existing paths, URLs and unrelated prose
  are left alone. Polish onset processing remains optional.
- Arabic spelling and short prompts are more reliable. The reading fallback
  can use the GPU for any eligible installed language, not just Arabic.
- English speech keeps Gradium's date, inequality, fraction and unit rules
  alongside Phonon's British numbers and currency handling.
- Native Windows ARM64 speech and a Status line that identifies the active
  backend and CPU architecture. On Windows x64, retry GPU from settings
  without restarting NVDA. Minimum NVDA version remains 2026.0.

### 2.0.12 (Windows)

- Adds **Experimental Say All smoothing** to the synth settings ring and Speech
  settings for stock LibreOffice Writer and Fedra's post viewer.

### 2.0.10 (Windows)

- Supports the NVDA 2027.1 beta without raising the minimum NVDA version.
- Adds per-voice Treble gain at 0, +3 or +6 dB. The default leaves speech unchanged.
- Thanks to [kazek5p-git](https://github.com/kazek5p-git) for [compatibility](https://github.com/OnjLouis/phononNVDA/pull/14) and [treble](https://github.com/OnjLouis/phononNVDA/pull/15).

### 2.0.9 (Windows and Linux)

- Arabic typing echo and spelling now name hamza above alif instead of
  passing the isolated character to the speech model. Arabic words are unchanged.

### 2.0.6 (Windows)

- Optional fallback voice for mixed-language reading. Arabic and Latin text
  can switch by script; other language pairs use document language tags.
- Five new built-in English voices: Reuben and Tilly (UK), and Sterling,
  Marlowe and Brooklyn (US). No model download is needed.
- Polish voices read individual digits by name in spelling and Input Help.
  Ordinary number reading is unchanged. Thanks to Hubert Meyer for testing all six voices.

### 2.0.5 (Windows)

- Read-only multiline fields no longer cause NVDA to announce their full
  contents when opening or returning to a dialog, even with another synth
  selected. Smooth Say All still works when enabled.
- Improved Polish and Norwegian character reading, English letter names in
  Input Help, and some letter shortcuts in other languages. Norwegian digits
  are clearer when read individually; ordinary number reading is unchanged.

### 2.0.4 (Windows)

- If the graphics driver stalls during Phonon startup, speech falls back to
  the CPU after five seconds. Your GPU preference is unchanged and Phonon
  tries the GPU again the next time NVDA starts.

### 2.0.3 (Windows)

- Installation explains if the current computer cannot run Phonon, without
  blocking setup of a portable NVDA copy for another computer.
- On unsupported computers, NVDA logs why Phonon is unavailable at startup
  and leaves it out of the synthesizer list.

### 2.0.2

- Import and preview voices for downloaded languages. Removing a language pack
  pauses use of its imports without deleting them. Reinstall the pack or change
  the voice's language in Manage Imported Voices.
- When NVDA supplies a language tag for an installed pack, a bundled voice can
  hand that text to a voice from the pack. Untagged text keeps the selected voice.
- The Linux edition now offers Manage Imported Voices.

### 2.0

- Added ten downloadable languages and 58 new voices. The original five
  languages still work offline straight after installation. Downloaded
  languages also work offline and stay installed across add-on updates.
- Manage Languages displays pack sizes and lets you download or remove
  multiple languages together. Downloads can continue while the dialog is closed.

### 1.0.17

- Preserve NVDA's specialised Word reading when Phonon is installed.

### 1.0.16

- Fixed an unexpected switch to eSpeak NG when Phonon receives a lone emoji or
  another item that leaves no speakable text. The next item still uses Phonon.

### 1.0.15

- Added **Smooth Say All** to Speech settings and the synth settings ring. It
  replaces the FastSMRW-only workaround and is off by default.
- Speech ends more reliably after a closing parenthesis, semicolon or colon.

### 1.0.12

- Added **Volume boost** to Speech settings and the synth settings ring. It is off by default and adds up to about 3.5 dB while softening loud peaks.
- With NVDA's **Say All reading unit** set to Sentence or Default, the FastSMRW Post text field no longer breaks a sentence at a visual line wrap. Up and Down still move by displayed line.

### 1.0.11

- Updated to Gradium's [Phonon 0.8.2 text rules](https://github.com/gradium-ai/xn-ptts/releases/tag/v0.8.2), including clearer decimal ranges and Spanish and Portuguese ordinals. English still reads UK currency in pounds and pence.
- The voices and five supported languages are unchanged. [Return to 1.0.10](#return-to-version-1010) if the new readings work less well for you.

### 1.0.10

- Speech can start sooner when NVDA's **Trim leading silence in speech audio** is enabled. Explicit pauses are unchanged.

### 1.0.9

- Choose a graphics adapter in Phonon settings. Status identifies the adapter in use.
- Improved GPU initialization on drivers that offer more than one compatible memory type.
- Use Voice variation in Speech settings or the synth ring to try less or more expression while leaving the default unchanged.

### 1.0.8

- Preview a voice before importing it and change an imported voice's language without replacing it.
- The Phonon panel reports built-in and imported voice counts alongside the active backend. Check for updates now directly follows the update frequency.

### 1.0.7

- English speech reads UK currency in pounds and pence, including "one penny."

### 1.0.6

- Added **Pause length** to Speech settings and the synth ring. Use **Shorter**
  or **Longer** to adjust sustained quiet gaps, or leave **Default** to preserve
  the original timing. ([Issue #2](https://github.com/OnjLouis/phononNVDA/issues/2))

### 1.0.5

- Higher Rate settings speak faster without Rate Boost. Rates at or below
  50 and the existing Rate Boost curve are unchanged.

### 1.0.4

- Import compatible Phonon voice files and use them in the synth ring or Speech settings.

### 1.0.3

- Improved speech-generation efficiency on CPU and GPU without changing the model or voice data.
- Kept frequently used voices ready while browsing larger voice selections, avoiding unnecessary delays when returning to them.

### 1.0.2

- Added a read-only Synthesis backend field to the Phonon settings panel, showing actual GPU operation, CPU operation or CPU fallback after initialization.

### 1.0.1

- Fixed the Voice list retaining voices from the previous Language filter in NVDA Speech settings. The choices and selected voice now update together, including after reopening settings. Cancel still restores the previous settings.

### 1.0

- Bundled multilingual model and 102 voices, ready to use after installation.
- Automatic GPU acceleration through Vulkan, with quiet CPU fallback.
- NVDA audio output, Language filter, Voice, Rate, Rate boost, Pitch and Volume.
- Playback-timed indexing, spelling, Say All, pause and interruption handling.
- Settings panel with Help and signed-update controls.

## Requirements and Setup

Requires 64-bit NVDA 2026.1 or later, Windows 10 or later and an AVX2-capable
processor. Older processors and 32-bit NVDA cannot load this runtime.
The Windows installer warns if the current computer cannot use Phonon,
but allows installation so you can prepare a portable NVDA copy for another
computer. On an incompatible computer, NVDA logs the reason at startup and
does not list Phonon as a synthesizer.

Install the add-on and restart NVDA. Open the synthesizer selection dialog with
NVDA+Control+S and choose Phonon. The original five languages are included.

Alternative: [Ollama Speech](https://github.com/OnjLouis/ollamaSpeech).

## Download More Languages

In NVDA Settings, open **Phonon**, then **Manage languages**. The list shows
the size and status of each pack. Select one or more rows and choose
**Download selected** or **Remove selected**. Use Control+A to select all rows.
Closing the dialog does not cancel a download. Reopen it to check progress or
cancel the job. New voices appear without restarting NVDA. If you remove the
active voice's pack, Phonon switches to an available voice.

Optional packs include Arabic, Dutch, Finnish, Hindi, Italian, Japanese,
Korean, Norwegian Bokmal, Polish and Swedish. The five bundled languages
cannot be removed.

Each choice downloads its own model and voices, and does not change the
current voice or replace the original five languages. Downloads are verified
before they are made available. Installed packs are kept outside the add-on
and remain available offline after an add-on update.

## Speech Controls

Choose Language filter and Voice in Speech settings or the synth settings ring.

In the Phonon settings panel, choose **Fallback language** and then a
**Fallback voice** for mixed-language reading. **None** turns it off.
Arabic and Latin text can switch based on script even without language tags.
For other pairs, turn on **Automatic Language Switching** in NVDA's Speech
settings and read a document or web page that marks the language changes.
Phonon does not guess between languages that share a script. A second model
can take longer on first use; Phonon then keeps both models in memory.

English Character Voices groups the catalogue's character voices separately
from British and American English. The filter limits the voice list; it does not
translate text. For an extra language, select one of that language's voices
to use its dedicated model.

To add a voice exported from [Gradium Studio](https://github.com/gradium-ai/xn-ptts#download-a-voice-from-gradium-studio),
open NVDA Settings, Phonon, then **Manage imported voices**. Choose **Add voice**,
select the `.safetensors` file, and use **Preview voice** before saving it.
Preview uses English until you choose a language. Select its spoken language
and enter a name to import. To correct the language later, select the import
and choose **Change language**. This keeps the same voice and settings.
You can then select it like a built-in voice. Imports stay in the NVDA profile
and are not uploaded. **Remove voice** removes Phonon's copy, not the original.

Rate, Rate boost, Pitch and Volume use NVDA's streaming Sonic processing.
**Volume boost** makes Phonon louder at the same Volume setting. Start with
Volume turned down before enabling it, then raise Volume to a comfortable
level. Volume 0 still mutes speech.

Use **Treble gain** in Speech settings or **Treble** in the synth settings ring
to adjust high frequencies. Choose **+3 dB** or **+6 dB** for a brighter
sound, or **0 dB** (the default) for the original sound. Phonon remembers
the setting separately for each built-in or imported voice.

**Pause length** is available in the synth settings ring and Speech settings.
**Default** leaves Phonon's audio unchanged. **Shorter** trims sustained quiet
gaps, and **Longer** adds time to sustained gaps between spoken sounds.
These options do not change punctuation or explicit pauses requested by NVDA.

**Smooth Say All** keeps visually wrapped sentences together in supported
Windows text fields and documents when Phonon is selected. Real paragraph
breaks, ordinary arrow-key navigation, and NVDA's explicit **Line** reading
unit are unchanged. Unsupported apps use normal NVDA reading.

**Experimental Say All smoothing** is a separate, off-by-default
option in the synth settings ring and Speech settings. Start Say All again
after changing it. It uses NVDA's Sentence or Paragraph
reading unit in stock LibreOffice Writer and Fedra's View Post dialog.
With Line selected, it leaves reading unchanged. Older versions of NVDA
use sentences where supported and paragraphs otherwise.
When you stop Say All, the caret follows the start of the chunk
being spoken, not the exact word or visual line. This option does not replace
the reader supplied by LibreOffice Enchanced or change reading in other apps.
It does not remove actual paragraph breaks from the text.

Audio plays through NVDA's selected output device. Shift pauses or resumes;
Control stops speech. The engine finishes its current calculation before
starting replacement speech, so responsiveness depends on the processor.

If the native engine fails, the active driver switches to eSpeak NG to preserve
access. Keep a familiar alternative synthesizer available.

## Settings and Updates

The Phonon settings panel contains GPU acceleration, Status, Manage imported voices,
Check for updates, Check for updates now and Help. Update intervals are Never, Hourly or Daily; Daily is the
default. Help opens this manual.

**Use GPU acceleration when available** is checked by default. Phonon uses a
compatible NVIDIA, AMD or Intel graphics device through its installed Vulkan
driver. No CUDA toolkit is required. Performance depends on the device; disable
it if CPU speech works better. After changing this option, switch to another
synthesizer and back to Phonon, or restart NVDA.

Phonon tests GPU synthesis before using it. If initialization fails or stalls, it
quietly uses the CPU and records the reason in the NVDA log. A startup timeout
disables GPU attempts until NVDA restarts without changing your saved preference.
No graphics driver is downloaded or installed. CPU speech remains available without a GPU.

The LINDA edition for Linux has the same GPU settings. It runs the GPU engine in a
separate process, so a graphics driver fault cannot stop the screen reader. If the
GPU stops working later, Phonon repeats the interrupted text and continues on the CPU.

**Status** lists built-in and imported voice counts and reports the running engine, rather than just whether a
GPU is present. It distinguishes GPU (Vulkan), CPU with GPU disabled, and CPU
fallback after unsuccessful GPU initialization. If Phonon is not selected, no
backend is assumed. The field updates only while this settings panel is open.

Updates require a valid Phonon signature and matching package identity, version,
size and hash. Downloads are staged outside the add-ons folder and installed by
NVDA after your approval. Restart NVDA when prompted. Saved speech settings are
kept.

## Return To Version 1.0.10

1. In NVDA Settings, open **Phonon**, set **Check for updates** to **Never**, and save. This prevents automatic update prompts while you use the older version.
2. [Download Phonon for NVDA 1.0.10](https://github.com/OnjLouis/phononNVDA/releases/download/v1.0.10/phonon-1.0.10.nvda-addon). Open the downloaded file, confirm the replacement, and restart NVDA.
3. Keep automatic checks off while you want to stay on 1.0.10. Turn them back on when you are ready to try a newer version.

Install 1.0.10 over the current add-on. There is no need to uninstall Phonon or remove its settings or imported voices.

## Privacy

Speech is generated on this computer. Spoken text and audio are not saved or
sent over the network. Update checks, approved updates and language packs you
choose to download are the only network requests. Automatic update checks can
be disabled.

## Downloads And Support

- [Download Phonon for NVDA](https://github.com/OnjLouis/phononNVDA/releases/latest)
- [Project, source code and issue tracker](https://github.com/OnjLouis/phononNVDA)
- [Phonon SAPI for other Windows speech applications](https://github.com/OnjLouis/phononSAPI/releases/latest)
- [Phonon for Mac (Apple Silicon)](https://github.com/OnjLouis/phononMac/releases/latest)
- [Andre Louis software catalogue](https://onj.me/software)
- [Contact Andre Louis](https://onj.me/contact)
- [Donate to support development](https://onj.me/donate)

Donations are optional and do not unlock features.

## Credits and Licences

Add-on by Andre Louis, with development assistance from OpenAI Codex.
[Gradium's Phonon runtime](https://github.com/gradium-ai/xn-ptts) builds on
Kyutai's Pocket TTS and Mimi. Voice metadata and recordings come from
[Gradium's voice catalogue](https://huggingface.co/gradium/phonon-voices).
Audio controls use NVDA's bundled Sonic by Bill Cox.

Add-on code is GPL-2.0-or-later. The runtime is MIT OR Apache-2.0, the voice
catalogue is Apache-2.0, and the
[40M multilingual model](https://huggingface.co/gradium/phonon-40m-multilingual)
is CC BY-NC 4.0. The original multilingual tensors were repackaged for the native
runtime, not retrained. Original licence texts and native dependency notices are
included in the installed manual's Licenses folder. This is an independent
project, not an official or endorsed Gradium product.
