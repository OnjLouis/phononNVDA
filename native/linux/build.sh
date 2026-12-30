#!/usr/bin/env bash
# Build LINDA's native files with Vulkan: libptts_ffi.so and phonon-gpu-host.
#
#   nix shell nixpkgs#{cargo,rustc,cargo-zigbuild,zig,gcc} nixpkgs#shaderc.bin -c native/linux/build.sh [WORK]
#
# ARCH=aarch64 builds for 64-bit Arm instead of x86-64 (rustup target aarch64-unknown-linux-gnu).
#
# WORK (native/linux/build by default) holds the sources and the results, in WORK/out. Put both
# files in addon/synthDrivers/phononLocal/bin beside libsonic.so. Zig links against glibc 2.39, so
# the results run on that or anything newer. Set PHONON_TEST=1 to run the native tests as well.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
patches=$(dirname "$here")
mkdir -p "${1:-$here/build}"
work=$(cd "${1:-$here/build}" && pwd)
src=$work/xn-ptts

URL=https://github.com/gradium-ai/xn-ptts.git
REV=8ca8cb0bb553eea63c2fa5c14646beffa6b67086 # 0.8.5
XN_VERSION=0.2.15
XN_SHA256=01354edeeb5f30afc9afd1c0b2a5593b59368c33565aca4577500195da86ec67
GLIBC=2.39
ARCH=${ARCH:-x86_64}
case $ARCH in
	x86_64) RUST_CPU=x86-64 ZIG_CPU=x86_64 ;;
	aarch64) RUST_CPU=generic ZIG_CPU=generic ;;
	*) echo "build.sh: ARCH must be x86_64 or aarch64" >&2; exit 1 ;;
esac

for tool in git curl tar sha256sum cargo cargo-zigbuild zig glslc; do
	command -v "$tool" >/dev/null || { echo "build.sh: $tool is required" >&2; exit 1; }
done

# Begin from the pinned sources every time, so that patches never stack.
[ -d "$src/.git" ] || git init --quiet "$src"
git -C "$src" cat-file -e "$REV^{commit}" 2>/dev/null || git -C "$src" fetch --quiet --depth 1 "$URL" "$REV"
git -C "$src" checkout --quiet --force --detach "$REV"
rm -rf "$src/xn"
git -C "$src" clean --quiet -fdx
crate=$work/xn-$XN_VERSION.crate
[ -f "$crate" ] || curl -sSfL "https://static.crates.io/crates/xn/xn-$XN_VERSION.crate" -o "$crate"
echo "$XN_SHA256  $crate" | sha256sum --check --quiet
mkdir "$src/xn"
tar xzf "$crate" -C "$src/xn" --strip-components=1

cd "$src"
apply() { git apply --whitespace=nowarn "$@"; }
apply "$patches/ptts-english-reading.patch"
apply "$patches/ptts-british-english.patch"
apply "$patches/ptts-english-cardinals.patch"
apply "$here/ptts-english-sterling-v085.patch"
apply "$patches/ptts-upstream-english-482.patch"
apply "$patches/ptts-upstream-english-482-order.patch"
apply "$patches/ptts-upstream-english-487-489.patch"
apply "$patches/ptts-desktop-notation.patch"
apply "$patches/ptts-upstream-ar-fr-0.10.2.patch"
apply --directory=xn "$patches/xn-vulkan.patch"
# The backend is the same in xn 0.2.11 and 0.2.15; the callers in ptts are not.
apply --include='xn/*' "$patches/ptts-vulkan-adapters.patch"
apply "$here/ptts-vulkan-adapters-v085.patch"
apply "$here/ptts-nvda-host-notation.patch"
apply "$patches/ptts-french-host-notation.patch"
apply "$patches/ptts-sentences-505.patch"
apply "$patches/ptts-standards-519-521.patch"
apply "$patches/ptts-multilingual-notation.patch"
apply "$patches/ptts-polish-scores.patch"
apply "$patches/ptts-appointment-dates.patch"

# Baseline x86-64 or ARMv8-A, not the upstream native-CPU default; no build paths in the result.
flags="-C target-cpu=$RUST_CPU"
if [ "${PHONON_TEST:-0}" = 1 ]; then
	RUSTFLAGS=$flags cargo test --locked -p ptts --lib --target-dir "$work/test" preprocess
	RUSTFLAGS=$flags cargo test --locked -p ptts-ffi --lib --features vulkan-adapters --target-dir "$work/test"
	(cd xn && RUSTFLAGS=$flags cargo test --lib --features vulkan --target-dir "$work/test-xn" native_safety)
fi
RUSTFLAGS="$flags -C strip=symbols --remap-path-prefix=$src=/build/xn-ptts --remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo" \
	cargo zigbuild --locked --release -p ptts-ffi --features vulkan-adapters \
	--target "$ARCH-unknown-linux-gnu.$GLIBC" --target-dir "$work/target"

mkdir -p "$work/out"
install -m 0644 "$work/target/$ARCH-unknown-linux-gnu/release/libptts_ffi.so" "$work/out/"
zig cc -target "$ARCH-linux-gnu.$GLIBC" -mcpu=$ZIG_CPU -O2 -s -Wall -Wextra -Werror -I ptts-ffi/include \
	"$here/phonon_gpu_host.c" -L "$work/out" -lptts_ffi -Wl,-rpath,'$ORIGIN' -o "$work/out/phonon-gpu-host"
echo "Built $work/out/libptts_ffi.so and $work/out/phonon-gpu-host"
