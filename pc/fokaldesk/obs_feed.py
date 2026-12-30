"""Hands the finished picture and sound to the FokalDesk source in OBS through shared memory.

File layout, little-endian. Only this user can open it. A header of 4096 bytes:
  0  8s   magic FKDOBS01        8  u32  width         12  u32  height
  16 u32  picture slots         20 u32  audio slots   24  u64  pictures written    32 u64  audio samples written
  64 u64  time of each picture slot (ns, monotonic clock)
then `slots` BGR pictures, then a ring of `audio slots` mono 48 kHz floats.
Picture n is in slot n % slots; the counter is raised only after the picture is complete.
"""
import mmap, os, struct, time

import numpy as np

SLOTS, RING, HEAD = 4, 48000, 4096


def path():
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base:
        from .plat import config_dir
        base = str(config_dir())
        os.makedirs(base, 0o700, exist_ok=True)
    return os.path.join(base, "fokaldesk-obs")


class ObsOut:
    def __init__(self, w, h):
        self.path, self.size = path(), (w, h)
        self.n = self.s = 0
        n = HEAD + SLOTS * w * h * 3 + RING * 4
        tmp = self.path + ".new"
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.ftruncate(fd, n)
            self.m = mmap.mmap(fd, n)
        finally:
            os.close(fd)
        self.a = np.frombuffer(self.m, np.uint8)
        self.m[0:24] = struct.pack("<8sIIII", b"FKDOBS01", w, h, SLOTS, RING)
        os.replace(tmp, self.path)       # a reader notices the new file and opens it again

    def write(self, img):
        w, h = self.size
        k, n = self.n % SLOTS, w * h * 3
        at = HEAD + k * n
        self.a[at:at + n] = img.reshape(-1)
        self.m[64 + 8 * k:72 + 8 * k] = struct.pack("<Q", time.monotonic_ns())
        self.n += 1
        self.m[24:32] = struct.pack("<Q", self.n)

    def write_audio(self, x):
        w, h = self.size
        ring = self.a[HEAD + SLOTS * w * h * 3:].view(np.float32)
        ring[(self.s + np.arange(len(x))) % RING] = x
        self.s += len(x)
        self.m[32:40] = struct.pack("<Q", self.s)

    def close(self):
        try:
            os.unlink(self.path)
        except OSError:
            pass
        self.a = None
