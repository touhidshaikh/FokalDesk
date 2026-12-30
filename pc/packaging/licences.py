"""Collects the licence texts of everything a package contains.  python packaging/licences.py OUT_FOLDER"""
import re, sys
from importlib import metadata as M
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def closure():
    """The installed packages that requirements.txt leads to."""
    todo = [re.split(r"[<>=!~;\[ ]", l)[0] for l in (ROOT / "requirements.txt").read_text().splitlines() if l.strip()]
    seen = {}
    while todo:
        n = todo.pop()
        k = re.sub(r"[-_.]+", "-", n).lower()
        if k in seen:
            continue
        try:
            d = M.distribution(n)
        except M.PackageNotFoundError:      # for another system
            continue
        seen[k] = d
        todo += [re.split(r"[<>=!~;\[ (]", r)[0] for r in d.requires or () if "extra ==" not in r]
    return dict(sorted(seen.items()))


def name(d):
    m = d.metadata
    t = m.get("License-Expression") or ""
    if not t:
        t = ", ".join(c.split("::")[-1].strip() for c in m.get_all("Classifier") or () if c.startswith("License ::") and c.count("::") > 1)
    return t or (m.get("License") or "").strip().split("\n")[0][:70] or "see its licence file"


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows, missing = [], []
    for k, d in closure().items():
        rows.append("%s %s: %s" % (d.metadata["Name"], d.version, name(d)))
        files = [f for f in d.files or () if re.search(r"(licen[cs]e|copying|notice|copyright)", f.name, re.I) and not f.name.endswith((".py", ".pyc"))]
        for i, f in enumerate(files):
            p = Path(d.locate_file(f))
            if p.is_file():
                (out / ("%s%s-%s.txt" % (k, "" if not i else "-%d" % i, p.stem[:40]))).write_bytes(p.read_bytes())
        if not files:
            missing.append(k)
    (out / "LIST.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print("\n".join(rows))
    if missing:
        print("No licence file inside: " + ", ".join(missing))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "licences")
