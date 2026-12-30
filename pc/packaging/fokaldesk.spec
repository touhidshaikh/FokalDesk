# PyInstaller recipe for Windows and Linux.  pyinstaller packaging/fokaldesk.spec
import os, sys
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
WIN = sys.platform == "win32"
sys.path.insert(0, ROOT)
datas = [(os.path.join(ROOT, "fokaldesk", "assets"), "fokaldesk/assets")]
binaries, hidden = [], collect_submodules("fokaldesk")
lib = os.path.join(ROOT, "fokaldesk", "native", "fokal.dll" if WIN else "libfokal.so")
if os.path.exists(lib):
    binaries.append((lib, "fokaldesk/native"))
for pkg in ("rapidocr", "vosk", "zeroconf", "StreamDeck") + (("sounddevice",) if WIN else ()):
    d, b, h = collect_all(pkg)
    datas, binaries, hidden = datas + d, binaries + b, hidden + h
if WIN:
    datas += collect_data_files("_sounddevice_data")
else:
    hidden += ["usb.backend.libusb1", "Xlib.ext.record"]

for f in ("LICENSE", "THIRD_PARTY.md"):
    datas.append((os.path.join(ROOT, "..", f), "."))
if os.path.isdir(os.path.join(ROOT, "build", "licences")):   # made by packaging/licences.py
    datas.append((os.path.join(ROOT, "build", "licences"), "licences"))

a = Analysis([os.path.join(SPECPATH, "app.py")], pathex=[ROOT], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "pytest", "PySide6.QtQml", "PySide6.QtQuick", "torch", "paddle"])
pyz = PYZ(a.pure)


def exe(name, console):
    return EXE(pyz, a.scripts, exclude_binaries=True, name=name, console=console, upx=False,
               icon=os.path.join(SPECPATH, "fokaldesk.ico") if WIN else None)


exes = [exe("FokalDesk", False), exe("fokaldesk-cli", True)] if WIN else [exe("fokaldesk", True)]
COLLECT(*exes, a.binaries, a.datas, upx=False, name="FokalDesk")
