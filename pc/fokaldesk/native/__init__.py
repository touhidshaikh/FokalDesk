"""Optional C accelerator. Built by install.sh; numpy is used when missing."""
import ctypes, os, shutil, subprocess
from pathlib import Path

HERE = Path(__file__).parent
SO, LOG = HERE / ("fokal.dll" if os.name == "nt" else "libfokal.so"), HERE / "build.log"


def _load():
    try:
        l = ctypes.CDLL(str(SO))
        l.fk_lut3d.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p, ctypes.c_int]
        l.fk_lut3d.restype = None
        return l
    except (OSError, AttributeError):
        return None


def build():
    """Tries the fastest build first, then plainer ones. Raises with the reason if none works."""
    notes = []
    best = ["-march=x86-64-v2"] if os.environ.get("FOKALDESK_PORTABLE") else ["-march=native"]   # packages run anywhere
    for flags in (best + ["-fopenmp"], ["-fopenmp"], []):
        SO.unlink(missing_ok=True)
        try:
            r = subprocess.run(["gcc", "-O3", *flags, "-shared", "-fPIC", str(HERE / "fastlut.c"), "-o", str(SO)],
                               capture_output=True, text=True)
        except OSError as e:
            notes.append(str(e))
            break
        if r.returncode == 0 and _load():
            LOG.unlink(missing_ok=True)
            return
        notes.append(r.stderr.strip() or "built, but would not load")
    SO.unlink(missing_ok=True)
    LOG.write_text("\n".join(notes))
    raise RuntimeError(notes[-1])


def why():
    if os.name == "nt":
        return "The Windows installer includes it."
    if not shutil.which("gcc"):
        return "Install gcc, then run install.sh again."
    try:
        return "The build failed: %s" % LOG.read_text().strip().splitlines()[0][:160]
    except (OSError, IndexError):
        return "Run install.sh again to build it."


lib = _load()
