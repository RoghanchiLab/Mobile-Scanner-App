"""Copy saved scans to a USB drive in the background, for lidar_app.py."""

import errno
import getpass
import os
import shutil
import threading
from pathlib import Path

MEDIA_DIRS = [Path("/media") / getpass.getuser(), Path("/run/media") / getpass.getuser()]
FOLDER = "lidar_scans"  # folder on the drive
CHUNK = 4 * 1024 * 1024


def usb_drives(save_dir):
    """Drives plugged in and mounted by Ubuntu, except the one scans are already saved on."""
    drives = []
    for base in MEDIA_DIRS:
        if not base.is_dir():
            continue
        for d in sorted(base.iterdir()):
            try:
                if os.path.ismount(d) and os.access(d, os.W_OK) and d.stat().st_dev != save_dir.stat().st_dev:
                    drives.append({"path": str(d), "name": d.name, "free": shutil.disk_usage(d).free})
            except OSError:
                pass  # unplugged meanwhile
    return drives


def files_in(path):
    """[(file, relative path)] for a single file or a folder."""
    if path.is_file():
        return [(path, Path(path.name))]
    return [(f, Path(path.name) / f.relative_to(path)) for f in sorted(path.rglob("*")) if f.is_file()]


class UsbCopy:
    """One copy job at a time. Each scan is copied as NAME.part and renamed once it's complete."""

    def __init__(self):
        self.lock = threading.Lock()
        self.names = set()      # scans being copied; these can't be renamed or deleted
        self.progress = {"running": False, "done": 0, "total": 0, "message": "", "error": False}

    def status(self):
        with self.lock:
            return dict(self.progress)

    def busy(self, name):
        with self.lock:
            return name in self.names

    def start(self, paths, drive, save_dir):
        """Check that the scans fit, then copy them in the background."""
        if drive not in [d["path"] for d in usb_drives(save_dir)]:
            raise ValueError("That USB drive isn't available. Plug it in and try again")
        dest = Path(drive) / FOLDER
        skipped = [p for p in paths if (dest / p.name).exists()]
        todo = [p for p in paths if p not in skipped]
        if not todo:
            raise ValueError("Files with those names are already on the drive, so nothing was copied")
        total = sum(f.stat().st_size for p in todo for f, _ in files_in(p))
        if total > shutil.disk_usage(drive).free - 10_000_000:
            raise ValueError("There isn't enough space on the USB drive")
        with self.lock:
            if self.progress["running"]:
                raise RuntimeError("Another copy is still running")
            self.names = {p.name for p in todo}
            self.progress = {"running": True, "done": 0, "total": total, "message": "Copying…", "error": False}
        threading.Thread(target=self._run, args=(todo, dest, len(skipped)), daemon=True).start()

    def _run(self, todo, dest, skipped):
        copied, message, error = 0, "", False
        try:
            dest.mkdir(exist_ok=True)
            for path in todo:
                self._copy(path, dest)
                copied += 1
            message = f"Copied {copied} to the {FOLDER} folder."
            if skipped:
                message += f" Skipped {skipped}: those names are already on the drive, and may be different files."
            message += " Eject the drive before you unplug it."
        except Exception as e:  # noqa: BLE001 - report any failure to the UI
            error = True
            reason = {errno.EFBIG: "a file is too big for this drive's format (FAT32 allows up to 4 GB; use exFAT)",
                      errno.ENOSPC: "the drive is full"}.get(getattr(e, "errno", None), str(e))
            message = f"Copied {copied} of {len(todo)}, then stopped: {reason}"
        with self.lock:
            self.names = set()
            self.progress.update(running=False, message=message, error=error)

    def _copy(self, path, dest):
        part = dest / (path.name + ".part")
        self._remove(part)  # left over from an interrupted copy
        try:
            if path.is_dir():
                part.mkdir()
            for src, rel in files_in(path):
                out = part if path.is_file() else part / Path(*rel.parts[1:])
                out.parent.mkdir(parents=True, exist_ok=True)
                with open(src, "rb") as a, open(out, "wb") as b:
                    while chunk := a.read(CHUNK):
                        b.write(chunk)
                        with self.lock:
                            self.progress["done"] += len(chunk)
                    b.flush()
                    os.fsync(b.fileno())
                if out.stat().st_size != src.stat().st_size:
                    raise OSError(f"{src.name} wasn't copied completely")
            part.rename(dest / path.name)
        except BaseException:
            self._remove(part)
            raise

    @staticmethod
    def _remove(path):
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass  # e.g. the drive was unplugged
