"""Setup check: finds what stops the virtual camera or microphone working."""
import glob, importlib.util, os, platform, shutil, subprocess
from pathlib import Path

from . import native, outputs, plat
from .screen import on_wayland

MODCONF = "/etc/modprobe.d/fokaldesk.conf"
OK, WARN, BAD = "ok", "warn", "bad"


def run(*a):
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=15)
        return r.returncode, r.stdout + r.stderr
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""


def other_loopback_conf():
    for f in glob.glob("/etc/modprobe.d/*.conf"):
        try:
            if f != MODCONF and any(l.strip().startswith("options v4l2loopback") for l in open(f)):
                return f
        except OSError:
            pass
    return None


def modprobe_text(phones=False):
    """phones: also a camera for each of two phones."""
    names = [outputs.LABEL, outputs.CLEAN_LABEL] + (list(outputs.PHONE_LABELS) if phones else [])
    n = len(names)
    return ("options v4l2loopback devices=%d video_nr=%s card_label=\"%s\" exclusive_caps=%s\n"
            % (n, ",".join(str(42 + i) for i in range(n)), ",".join(names), ",".join("1" * n)))


def wants_phones():
    from .settings import Settings
    return Settings()["output"]["phones"]


def windows_checks(phones=False):
    out = []

    def add(t, ok, good, bad, fix=(), state=WARN):
        out.append((t, OK if ok else state, good if ok else bad, [] if ok else list(fix)))
    from . import win_outputs as wo
    add("FokalDesk Camera", wo.registered(), "Installed. Choose FokalDesk Camera in your app",
        "The virtual camera is not registered. Run the FokalDesk installer again.", state=BAD)
    if phones:
        add("Camera for each phone", all(wo.registered(n) for n in wo.PHONE_LABELS), "Installed. Choose FokalDesk Phone 1 or 2 in your app",
            "Run the FokalDesk installer again and tick A camera for each phone.")
    try:
        c = wo.cable()
    except Exception:
        c = None
    add("Microphone", c, "In your app, choose %s" % (c[1] if c else ""),
        "Windows needs a virtual cable for this. Install VB-CABLE from vb-audio.com/Cable, restart, then open FokalDesk again.")
    add("USB", plat.adb(), "adb is installed", "Optional: needed to connect the phone by cable.", ["winget install Google.PlatformTools"])
    add("Fast colour engine", native.lib is not None, "Included", "Using the slower fallback. " + native.why())
    add("Secret hiding", importlib.util.find_spec("rapidocr"), "Ready", "Optional: rapidocr is not installed")
    add("Live captions", importlib.util.find_spec("vosk"), "Ready", "Optional: vosk is not installed")
    return out


def checks(phones=None):
    """phones: should there be a camera for each phone? None reads the setting.
    -> [(title, state, detail, [shell commands needing root])]"""
    phones = wants_phones() if phones is None else phones
    if plat.WINDOWS:
        return windows_checks(phones)
    out = []

    def add(t, ok, good, bad, fix=(), soft=False):
        out.append((t, OK if ok else (WARN if soft else BAD), good if ok else bad, [] if ok else list(fix)))
    kern = platform.release()
    installed = run("modinfo", "-F", "version", "v4l2loopback")[0] == 0
    add("Camera driver installed", installed, "v4l2loopback is available for kernel " + kern,
        "v4l2loopback is not built for kernel %s." % kern,
        ["apt-get install -y v4l2loopback-dkms linux-headers-" + kern] if shutil.which("apt-get") else [])
    loaded = os.path.isdir("/sys/module/v4l2loopback")
    sb = run("mokutil", "--sb-state")[1]
    if installed and not loaded and "enabled" in sb:
        out.append(("Secure Boot", WARN,
                    "Secure Boot is on, so an unsigned driver is refused. Enrol the DKMS key, then restart and "
                    "choose \"Enroll MOK\". Turning Secure Boot off is not needed.",
                    ["mokutil --import /var/lib/dkms/mok.pub"] if os.path.exists("/var/lib/dkms/mok.pub") else []))
    dev = outputs.find_device()
    clash = other_loopback_conf()
    setup = ["echo '%s' > %s" % (modprobe_text(phones).strip(), MODCONF), "echo v4l2loopback > /etc/modules-load.d/fokaldesk.conf",
             "modprobe -r v4l2loopback || true", "modprobe v4l2loopback"]
    if clash and not dev:
        out.append(("FokalDesk Camera", BAD, "Another program configures the camera driver in %s. Merge this line into "
                    "it by hand: %s" % (clash, modprobe_text(phones).strip()), []))
    else:
        add("FokalDesk Camera", dev, "Apps will find it at %s" % dev, "The virtual camera has not been created.",
            setup)
        if phones and dev:
            add("Camera for each phone", all(outputs.find_device(n) for n in outputs.PHONE_LABELS), "Apps list FokalDesk Phone 1 and 2",
                "The driver was set up for two cameras and needs four. Quit FokalDesk and every app that uses the camera, then "
                "run: fokaldesk doctor --fix", setup)
        if dev:
            add("Camera permission", os.access(dev, os.R_OK | os.W_OK), "You can write to " + dev,
                "Your user cannot use %s. Log out and in after fixing." % dev,
                ["usermod -aG video " + os.environ.get("SUDO_USER", os.environ.get("USER", "$USER"))])
    code, info = run("pactl", "info")
    add("Sound server", code == 0, next((l.split(": ", 1)[1] for l in info.splitlines() if l.startswith("Server Name")), "running"),
        "pactl cannot reach PipeWire or PulseAudio.", ["apt-get install -y pulseaudio-utils"] if not shutil.which("pactl") else [])
    add("USB with debugging", shutil.which("adb"), "adb is installed", "Optional: adb is the most reliable USB route.",
        ["apt-get install -y adb"], soft=True)
    add("USB without debugging", any(os.path.exists(d + "/70-fokaldesk.rules") for d in ("/etc/udev/rules.d", "/usr/lib/udev/rules.d")),
        "Permission rule is installed", "Optional: needed for a plain USB cable with debugging off.",
        ["install -m644 %s /etc/udev/rules.d/70-fokaldesk.rules" % (Path(__file__).parent / "assets/70-fokaldesk.rules"),
         "udevadm control --reload", "udevadm trigger"], soft=True)
    if on_wayland():
        from . import portal
        need = portal.missing()
        add("Screen scenes", not need, "Wayland; your desktop will ask what to share", "Wayland: " + need + ".",
            ["apt-get install -y " + need[8:]] if need.startswith("install ") else [])
        out.append(("Hotkeys", WARN, "On Wayland, bind commands such as 'fokaldesk ctl scene 2' in your desktop's shortcut "
                    "settings. Zoom to the cursor and the keystroke display need an X11 session.", []))
    else:
        add("Screen scenes", True, "X11 session", "")
    add("Fast colour engine", native.lib is not None, "Built for this CPU", "Using the slower fallback. " + native.why(), soft=True)
    for mod, name in (("rapidocr", "Secret hiding"), ("vosk", "Live captions")):
        add(name, importlib.util.find_spec(mod), "%s is installed" % mod, "Optional: %s is not installed" % mod, soft=True)
    return out


def fix_commands():
    seen = []
    for c in checks():
        seen += [x for x in c[3] if x not in seen]
    return seen


def main(fix=False):
    marks = {OK: "\033[32m✓\033[0m", WARN: "\033[33m!\033[0m", BAD: "\033[31m✗\033[0m"}
    r = checks()
    for t, s, d, _ in r:
        print(" %s %-24s %s" % (marks[s], t, d))
    cmds = fix_commands()
    if not cmds:
        print("\nNothing to fix." if all(x[1] != BAD for x in r) else "\nSome items need a manual step.")
        return 0 if all(x[1] != BAD for x in r) else 1
    print("\nCommands that would fix this%s:" % ("" if plat.WINDOWS else " (as root)"))
    for c in cmds:
        print("   " + c)
    if plat.WINDOWS:
        return 1
    if not fix:
        print("\nRun `fokaldesk doctor --fix` to apply them.")
        return 1
    if input("\nRun these now? [y/N] ").strip().lower() != "y":
        return 1
    pre = [] if os.geteuid() == 0 else ["sudo"]
    for c in cmds:
        print("+ " + c)
        if subprocess.run(pre + ["sh", "-c", c]).returncode:
            print("  that step failed; continuing")
    print()
    return main()
