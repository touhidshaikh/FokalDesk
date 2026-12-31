"""A bug report the person can read before sending it themselves. Nothing is sent from here."""
import getpass, platform, re, socket
from pathlib import Path

from . import __version__, plat
from .redact import find_secrets

# Settings that say something about a fault and nothing about the person
SAFE = ("stream", "output", "eyes", "auto", "desk", "sound", "live", "guard")
PRIVATE = ("sound.phone", "sound.mix", "sound.mic", "sound.pc_mic", "sound.backup", "live.server", "desk.corners")


def clean(text, names=()):
    """Without addresses, keys, folders and names."""
    try:
        me = [getpass.getuser(), socket.gethostname()]
    except (OSError, KeyError):
        me = [socket.gethostname()]
    text = text.replace(str(Path.home()), "~")
    for n in sorted({x for x in [*names, *me] if x and len(x) > 3 and x != "root"}, key=len, reverse=True):
        text = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(n), "[name]", text, flags=re.I)
    out = []
    for line in text.splitlines():
        spans = sorted(find_secrets(line, ["token", "ip", "email", "card", "key"]), reverse=True)
        for a, b in spans:
            line = line[:a] + "[removed]" + line[b:]
        line = re.sub(r"(rtmps?://)\S+", r"\1[removed]", line)
        line = re.sub(r"Saved .+", "Saved [file]", line)
        out.append(re.sub(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b", "[removed]", line))
    return "\n".join(out)


def system():
    if plat.WINDOWS:
        return "Windows %s" % platform.version()
    try:
        d = dict(l.split("=", 1) for l in Path("/etc/os-release").read_text().splitlines() if "=" in l)
        name = d.get("PRETTY_NAME", "Linux").strip('"')
    except (OSError, ValueError):
        name = "Linux"
    import os
    return "%s, kernel %s, %s, %s" % (name, platform.release(), os.environ.get("XDG_SESSION_TYPE", "no desktop"),
                                      os.environ.get("XDG_CURRENT_DESKTOP", ""))


def build(engine, checks, log):
    names = [p.get("name", "") for p in engine.pairs.phones.values()] + [l.name or "" for l in engine.links] + \
        [n for _, n in engine.mics] + [i for i, _ in engine.mics]
    rows = ["FokalDesk %s" % __version__, system(), ""]
    rows += ["Setup check"] + ["  %-5s %s: %s" % (c[1], c[0], c[2]) for c in checks] + [""]
    rows.append("Now")
    for i, l in enumerate(engine.links):
        rows.append("  phone %d: %s, %s, %s, %d fps, %d ms" % (i + 1, l.caps.get("model", "?"), l.addr[0], l.state, l.fps, l.latency_ms))
    rows += ["  scene %s, drawing %d ms per frame" % (engine.S["scene"]["current"], engine.render_ms),
             "  screen: %s" % (engine.screen.error or "no fault"), "", "Settings"]
    for s in SAFE:
        rows.append("  %s: %s" % (s, ", ".join("%s=%s" % (k, v) for k, v in engine.S[s].items() if "%s.%s" % (s, k) not in PRIVATE)))
    return clean("\n".join(rows + ["", "Log", log]), names)
