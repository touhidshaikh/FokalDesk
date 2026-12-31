"""Asks GitHub which version is the newest. Only if the person turned it on, and at most once a day."""
import json, re, urllib.error, urllib.request

from . import __version__

API = "https://api.github.com/repos/touhidshaikh/FokalDesk/releases/latest"
PAGE = "https://github.com/touhidshaikh/FokalDesk/releases/latest"
ISSUES = "https://github.com/touhidshaikh/FokalDesk/issues/new"
DAY = 86400


def numbers(v):
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})(?:\.(\d{1,4}))?", str(v).strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None


def newer(tag, mine=__version__):
    a, b = numbers(tag), numbers(mine)
    return ".".join(map(str, a)) if a and b and a > b else ""


def look(url=API):
    """-> the newer version, or "" if this is the newest. Raises OSError."""
    q = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "FokalDesk"})
    try:
        with urllib.request.urlopen(q, timeout=10) as r:
            return newer(json.loads(r.read(200000)).get("tag_name", ""))
    except urllib.error.HTTPError as e:
        if e.code == 404:       # nothing was released yet
            return ""
        raise
    except (ValueError, AttributeError):
        return ""
