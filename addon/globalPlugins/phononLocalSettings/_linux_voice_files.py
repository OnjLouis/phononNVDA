# SPDX-License-Identifier: GPL-2.0-or-later
"""User-local Open With integration for the LINDA Phonon importer."""

from pathlib import Path
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time


APP_ID = "me.onj.phonon-linda-import"
VOICE_MIME = "application/x-safetensors"
MAX_BYTES = 4 * 1024 * 1024
MAX_NAME_BYTES = 320
MAX_AGE_SECONDS = 120
MIME = f'''<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="{VOICE_MIME}">
    <comment>SafeTensors file</comment>
    <glob pattern="*.safetensors" weight="25"/>
  </mime-type>
</mime-info>
'''


def _runtime():
    root = os.environ.get("XDG_RUNTIME_DIR")
    if not root:
        raise OSError("There is no desktop runtime directory")
    root = Path(root)
    if not root.is_absolute():
        raise OSError("Invalid desktop runtime directory")
    directory = root / APP_ID
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("Invalid Phonon voice inbox")
    return directory


def _read(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("Invalid Phonon voice file size")
        content = stream.read(limit + 1)
    if not 0 < len(content) <= limit:
        raise ValueError("Invalid Phonon voice file size")
    return content


def submit(path):
    if path.suffix.lower() != ".safetensors":
        raise ValueError("Choose a .safetensors voice file")
    directory = _runtime()
    # Do not leave stale requests for a later session if the screen reader is not running.
    if time.time() - (directory / "listening").stat().st_mtime > 10:
        raise OSError("Start LINDA and enable its Phonon add-on first")
    source = _read(path, MAX_BYTES)
    name = path.stem.strip()[:80]
    name = name if name and name.isprintable() else "Imported Voice"
    with tempfile.NamedTemporaryFile(dir=directory, prefix="draft-", delete=False) as temporary:
        draft = Path(temporary.name)
        try:
            temporary.write(name.encode("utf-8") + b"\n" + source)
            temporary.close()
            os.link(draft, directory / "pending")
        finally:
            draft.unlink(missing_ok=True)


def receive():
    directory = _runtime()
    (directory / "listening").touch(mode=0o600)
    pending = directory / "pending"
    # Move into a unique private directory before reading so a second handler cannot consume it.
    try:
        pending.lstat()
    except FileNotFoundError:
        return None
    with tempfile.TemporaryDirectory(dir=directory, prefix="reader-") as folder:
        active = Path(folder) / "voice"
        try:
            pending.rename(active)
        except FileNotFoundError:
            return None
        if time.time() - active.lstat().st_mtime > MAX_AGE_SECONDS:
            return None
        payload = _read(active, MAX_BYTES + MAX_NAME_BYTES + 1)
        name, separator, data = payload.partition(b"\n")
        if not separator or len(name) > MAX_NAME_BYTES or not 0 < len(data) <= MAX_BYTES:
            raise ValueError("Invalid Phonon voice request")
        display_name = name.decode("utf-8")
        if not display_name or len(display_name) > 80 or not display_name.isprintable():
            raise ValueError("Invalid Phonon voice name")
        return display_name, data


def stop_listening():
    (_runtime() / "listening").unlink(missing_ok=True)


def _targets():
    base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share"))
    if not base.is_absolute():
        raise OSError("Invalid desktop data directory")
    return (base / APP_ID / "open-voice.py", base / "applications" / (APP_ID + ".desktop"),
            base / "mime/packages" / (APP_ID + ".xml"))


def _desktop(launcher):
    # File arguments come from the desktop's %f expansion, not a shell.
    if any(char in str(launcher) for char in '"\\`$%\n\r'):
        raise OSError("Unsupported desktop data directory name")
    return ("[Desktop Entry]\nType=Application\nName=Phonon for LINDA\nNoDisplay=true\n"
            f'TryExec=python3\nExec=python3 "{launcher}" %f\nMimeType={VOICE_MIME};\n').encode()


def _update_database(command, directory):
    program = shutil.which(command)
    if program:
        try:
            subprocess.run([program, str(directory)], timeout=5, check=False,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass


def register():
    launcher, desktop, mime = _targets()
    for path, data, update in (
        (launcher, Path(__file__).read_bytes(), None),
        (mime, MIME.encode(), ("update-mime-database", mime.parent.parent)),
        (desktop, _desktop(launcher), ("update-desktop-database", desktop.parent)),
    ):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise OSError("Unexpected Phonon desktop registration file")
        if path.exists() and path.read_bytes() == data:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if update:
            _update_database(*update)


def unregister():
    launcher, desktop, mime = _targets()
    for path, data, update in (
        (desktop, _desktop(launcher), ("update-desktop-database", desktop.parent)),
        (mime, MIME.encode(), ("update-mime-database", mime.parent.parent)),
        (launcher, Path(__file__).read_bytes(), None),
    ):
        if not path.is_symlink() and path.is_file() and path.read_bytes() == data:
            path.unlink()
            if update:
                _update_database(*update)


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("Open one .safetensors voice file")
        submit(Path(sys.argv[1]))
    except (OSError, ValueError) as failure:
        message = "Finish the current Phonon import first." if isinstance(failure, FileExistsError) else (
            "Could not open this voice. Check the file and make sure LINDA is running with Phonon enabled."
        )
        if dialog := shutil.which("zenity"):
            subprocess.run([dialog, "--error", "--title=Phonon for LINDA", f"--text={message}"], check=False)
        else:
            print(message, file=sys.stderr)
        sys.exit(1)
