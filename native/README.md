# Native Runtime

After the existing patches below and before compiling, apply the following
from the xn-ptts source root. Use the Windows or Linux sentence patch, not both.

1. Windows: `ptts-sentences-505-v050.patch`. Linux: `ptts-sentences-505.patch`.
2. `ptts-standards-519-521.patch`.
3. `ptts-multilingual-notation.patch`.

The first two backport Gradium's xn-ptts changes #505, #519 and #521
(MIT OR Apache-2.0). The third includes German recording labels, clocks,
ratios and localized measures. Run the ptts library tests including sterling,
German, sentence splitting and localized notation before packaging.

## Windows NVDA

When assembling the exact 2.0.0 Windows release from this shared tree,
apply `native/windows-audio-2.0.0.patch` in a staging copy. The Windows
package uses NVDA's Sonic wrapper directly, while the shared tree contains
the Linux adapter used by the LINDA package.

The Windows add-on uses Gradium's `ptts-ffi` C API from
[`xn-ptts` v0.5.0](https://github.com/gradium-ai/xn-ptts/tree/e851445158f07061f063e3edff0080f9426c0da2).
The interface is declared in that project's `ptts-ffi/include/ptts.h`.
Apply `ptts-windows.patch` to that exact source revision before building. The
patch adds compute unit 3 for Vulkan and initializes this DLL's own CPU pool
with at most three participants. It does not set process-wide environment
variables. The CPU ABI and model generation algorithm are unchanged.

After `ptts-windows.patch`, apply `ptts-performance.patch` at the source root.
It backports Gradium's merged [PR 296](https://github.com/gradium-ai/xn-ptts/pull/296)
and [PR 325](https://github.com/gradium-ai/xn-ptts/pull/325): reusable flow-time
conditioning and a bounded least-recently-used primed-voice cache. The latter
includes its upstream regression tests. These changes retain the 0.5.0 ABI,
checkpoint, sampling defaults and Windows safety patches; they do not adopt
the experimental quantized decoder or CUDA changes. Credit to David Blum and
Rudraksh Karpe for this upstream work. The backport remains MIT OR Apache-2.0.

Apply `ptts-voice-import.patch` after `ptts-performance.patch`. This adds
bounded safetensors validation and two C exports for validating and selecting
an imported voice. The native engine replaces one reserved voice slot rather
than accumulating a separate loaded tensor for every import. The patch uses
the same MIT OR Apache-2.0 terms as the upstream runtime.

Apply `ptts-english-sterling.patch` after the voice-import patch. It corrects
UK currency in English speech and includes preprocessing regression tests.

Unpack the `xn` 0.2.11 crate into `xn` inside that source tree, then apply
`xn-vulkan.patch` inside it. The workspace patch selects that copy. It fixes
native cleanup after failed Vulkan initialization, buffer allocation and
pipeline creation. The accompanying native tests use an isolated mock driver.
Both native patches are provided under MIT OR Apache-2.0, matching upstream.

Apply `ptts-vulkan-adapters.patch` at the source root after the other patches.
It exposes adapter discovery and selection and retries compatible mapped
memory types on an out-of-device-memory error from the preferred type.

Apply `ptts-temperature.patch`. It backports the desktop sampling
temperature export from Gradium's merged [PR 314](https://github.com/gradium-ai/xn-ptts/pull/314)
(David Blum, MIT OR Apache-2.0), without changing the sampling seed or adding
a new runtime dependency.

Apply `ptts-normalization-0.8.2.patch` last, after both the platform and
voice import patches. It takes the entire text preprocessor from
[Gradium's Phonon 0.8.2](https://github.com/gradium-ai/xn-ptts/tree/523370051ad9e199ea59f18f94172dde1200f080),
under MIT OR Apache-2.0, and carries forward English pounds, pence, and penny
handling. It does not update the model, voice data or C interface. The add-on
still selects only the five languages the bundled model was trained to speak.
The lockfile change registers the existing local voice-import crate; no
registry dependencies change.

Apply `ptts-terminal-punctuation.patch` after the 0.8.2 text rules. It
backports Gradium's [PR 432](https://github.com/gradium-ai/xn-ptts/pull/432)
from 0.8.3 with a regression test. A terminal pause mark no longer leaves
the model waiting for more text; mid-sentence pauses remain unchanged.
The backport retains upstream's MIT OR Apache-2.0 terms and the existing
model, catalogue and C interface.

Apply `ptts-english-reading.patch` last on Windows and after the existing
normalizer patches on Linux. It adjusts selected English word prompts and
short announcements of numbers or 24-hour times without changing model
data, playback or the C API. Run the preprocessor tests before packaging.
Apply `ptts-british-english.patch` afterward for the `en-gb` normalization
profile. Ship it with the matching driver; the old engine does not accept
the regional profile.
Then apply `ptts-english-cardinals.patch` to normalize ordinary English whole
numbers inside phrases, including British four-digit numbers with a short
remainder. Structured numbers keep their existing rules.

Then apply `ptts-upstream-english-482.patch` followed by
`ptts-upstream-english-482-order.patch`. The first backports
[Gradium PR 482](https://github.com/gradium-ai/xn-ptts/pull/482)
(MIT OR Apache-2.0). The second keeps the local cardinal rule from
consuming inputs that these upstream English rules need as digits.
On Windows NVDA, also apply `ptts-nvda-host-notation.patch`. It exposes the
same text formatter without opening a model. The NVDA speech filter uses it
on short English fragments that NVDA would otherwise expand into symbol
names before the synth sees them. The driver still loads older DLLs without
that optional export; expanded units and dates require it.

Apply `ptts-upstream-english-487-489.patch`, then `ptts-desktop-notation.patch`.
These include [Gradium PR 487](https://github.com/gradium-ai/xn-ptts/pull/487)
and [PR 489](https://github.com/gradium-ai/xn-ptts/pull/489) (MIT OR Apache-2.0),
with guards for command options, identifiers and non-clock contexts. Test
contextual fractions, scores, durations and energy units with the existing
sterling, British numbers and language regressions. The NVDA and LINDA
speech filter preserves context before their symbol processing.

Apply `ptts-upstream-ar-fr-0.10.2.patch` after `ptts-desktop-notation.patch`.
It ports Gradium's [Arabic names](https://github.com/gradium-ai/xn-ptts/pull/500)
and [French readings](https://github.com/gradium-ai/xn-ptts/pull/508)
[updates](https://github.com/gradium-ai/xn-ptts/pull/512) from xn-ptts
0.10.2 (MIT OR Apache-2.0). Keep the existing runtime and model files.
The Arabic rule names an isolated letter but leaves marked input intact
for the screen reader's spelling prompts. Run the Arabic and French
preprocessing tests as well as the existing English and language checks.
Apply `ptts-french-host-notation.patch` after the platform's existing
`ptts-nvda-host-notation.patch` to retain French context before symbol
processing. Older libraries pass French text through without the export.

Build `ptts-ffi` in release mode with a Rust Windows toolchain. This candidate
uses Rust 1.98.0's `x86_64-pc-windows-gnullvm` toolchain and LLVM-MinGW, with
`-C target-cpu=x86-64-v3` and stripped symbols. Remap build paths when compiling
redistributable binaries. Do not use the upstream native-CPU default for a
portable distribution.

Enable `vulkan-adapters` when building `ptts-ffi` to include the adapter API.

## Linux LINDA

The Linux edition uses the [xn-ptts 0.8.5](https://github.com/gradium-ai/xn-ptts/tree/8ca8cb0bb553eea63c2fa5c14646beffa6b67086)
runtime, on the CPU or through its Vulkan backend. `linux/build.sh` fetches the
pinned sources, applies the patches in order and builds `libptts_ffi.so` and
`phonon-gpu-host` for baseline x86-64 and glibc 2.39. Its first lines give the
command. `PHONON_TEST=1` also runs the native tests; before packaging, check that
`english_sterling_preserves_the_exact_amount` passes.

The English patches are the shared ones, except `linux/ptts-english-sterling-v085.patch`,
which targets the newer currency code. `xn-vulkan.patch` and the `xn` part of
`ptts-vulkan-adapters.patch` apply unchanged, as that backend is the same in xn 0.2.11
and 0.2.15. `linux/ptts-vulkan-adapters-v085.patch` adds the rest: the same adapter
exports as the Windows DLL. The Windows memory, performance and voice-import patches
are not used.

CPU speech runs inside LINDA. GPU speech runs in `phonon-gpu-host`, which
`_linux_gpu.py` starts with the system's `/lib64/ld-linux-x86-64.so.2`. LINDA's Nix
package has its own C library and search path, where the system's graphics drivers
cannot load. Without that loader, the worker or a working driver, Phonon uses the CPU.

Package both files with the Linux build of Sonic, as `libsonic.so`, instead of the
Windows DLLs. Use `native/linux/manifest.ini` and the LINDA manual as
`doc/en/readme.html`. For this
target, use the notices in `native/Native-Dependencies-Linux.txt` as the package's
`doc/en/Licenses/Native-Dependencies.txt`.

## Building and Packaging

Both editions require `glslc` on PATH to compile xn's shaders. They are embedded in
the library; end users need only a compatible installed Vulkan graphics driver, not
a compiler or SDK.

Put the resulting `ptts_ffi.dll` and its matching LLVM `libunwind.dll` in
`addon/synthDrivers/phononLocal/bin`. Never replace DLLs while NVDA is running.
The DLL, not a helper executable, performs synthesis inside NVDA's speech
worker; callbacks deliver float PCM for NVDA's Sonic and WavePlayer pipeline.

The multilingual checkpoint belongs in `addon/data/phonon`, with `config.json`,
`tokenizer.json`, `model.safetensors` and `voices/*.safetensors`. Voice prompt
tensors use their original `speaker_wavs` identity.
Obtain the original model and voices under the licences linked in the main
README. Binary/model folders are excluded from Git; release packages include
them. Test fixtures do not need model files.

The C handle is owned by one speech worker. It must not be freed from the UI
thread or while generation is running. Cancellation stops NVDA playback and
rejects stale callbacks immediately, then lets the native operation return
before reusing or freeing the handle.

Apply ptts-polish-scores.patch and then ptts-appointment-dates.patch after the multilingual notation patch.
