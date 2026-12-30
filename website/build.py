"""Builds the website into the top folder of the repository, where GitHub Pages serves it. Needs Pillow.

    python website/build.py

Edit src.html (start page) and pages/*.html, never the finished files.
"""
import base64, io, re, shutil
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

SITE = "https://fokaldesk.touhidshaikh.com"
REPO = "https://github.com/touhidshaikh/FokalDesk"
RELEASED = False      # True once the first release is on GitHub: shows the download buttons
PLAY = ""             # the Google Play address, once the app is public there
EMAIL = ""            # your public support address. Google Play needs one too
DATE = "31 December 2026"

here = Path(__file__).parent
out = here.parent
assets = here.parent / "pc/fokaldesk/assets"


def uri(name):
    im = Image.open(assets / name).convert("RGBA").resize((300, 300), Image.LANCZOS)
    b = io.BytesIO()
    im.quantize(64).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


contact = ('<p>Write to <a href="mailto:%s">%s</a>, or open an issue on <a href="%s/issues">GitHub</a>. Issues are public.</p>' % (EMAIL, EMAIL, REPO) if EMAIL else
           '<p>Open an issue on <a href="%s/issues">GitHub</a>. Issues are public, so leave out personal details and say if you would like a private answer.</p>' % REPO)
values = {"__MARK_DARK__": uri("mark.png"), "__MARK_LIGHT__": uri("mark-light.png"), "__REPO__": REPO, "__RELEASED__": str(RELEASED).lower(), "__PLAY__": PLAY,
          "__DATE__": DATE, "__CONTACT__": contact, "__SITE__": SITE,
          "__VERSION__": re.search(r'"(.+)"', (here.parent / "pc/fokaldesk/__init__.py").read_text()).group(1)}


def fill(s):
    for _ in range(2):
        for k, v in values.items():
            s = s.replace(k, v)
    left = re.findall(r"__[A-Z]+__", s)
    assert not left, left
    return s


def between(s, a, b):
    i = s.index(a)
    return s[i:s.index(b, i) + len(b)]


home = (here / "src.html").read_text(encoding="utf-8")
(out / "index.html").write_text(fill(home), encoding="utf-8")

# The other pages share the start page's base styles, header and footer
base = between(home, "<style>", "</style>")
i = home.index("<body>")
head = home[i + 6:home.index("</header>") + 9].replace('href="#top"', 'href="index.html"').replace('href="#', 'href="index.html#')
foot = between(home, "<style>\nfooter{", "</footer>").replace('href="#', 'href="index.html#')
prose = """<style>
.doc{max-width:760px;margin:auto;padding:calc(64px + clamp(40px,7vw,88px)) max(5vw,16px) clamp(64px,9vw,120px)}
.doc h2{font-size:28px;max-width:none;margin-top:52px;scroll-margin-top:84px}.doc h3{margin-top:28px}
.doc p,.doc li{max-width:68ch}.doc ul{padding-left:22px;margin:12px 0 0}.doc li{margin-top:8px}.doc li::marker{color:var(--red)}
.doc code{background:var(--plane);padding:2px 6px;border-radius:3px;font-size:.92em;overflow-wrap:anywhere}
.doc a:not(.btn){text-underline-offset:3px}.tbl{overflow-x:auto;margin-top:14px}
.doc table{border-collapse:collapse;width:100%}.doc th,.doc td{text-align:left;vertical-align:top;padding:12px 16px 12px 0;border-bottom:1px solid var(--line)}
@media(max-width:560px){.doc td:first-child{min-width:120px}}
</style>"""
pages = []
for f in sorted((here / "pages").glob("*.html")):
    s = f.read_text(encoding="utf-8")
    title, desc = (re.search("<!-- %s: (.*?) -->" % k, s).group(1) for k in ("title", "description"))
    s = re.sub(r"<!-- (title|description): .*? -->\n", "", s)
    lost = f.stem == "404"
    html = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>%s, FokalDesk</title>
<meta name="description" content="%s">
%s<link rel="icon" href="__MARK_DARK__">
%s
%s
</head>
<body>
%s
<main class="doc">
%s</main>
%s
</body>
</html>
""" % (title, desc, '<meta name="robots" content="noindex">\n' if lost else '<link rel="canonical" href="%s/%s">\n' % (SITE, f.name), base, prose, head, s, foot)
    if lost:      # shown at any depth, so its links start at the top
        html = html.replace('href="index.html', 'href="/').replace('"privacy.html', '"/privacy.html').replace('"terms.html', '"/terms.html').replace(
            '"support.html', '"/support.html').replace("url(fonts/", "url(/fonts/")
    else:
        pages.append(f.name)
    (out / f.name).write_text(fill(html), encoding="utf-8")

for d in ("fonts", "img"):
    shutil.rmtree(out / d, ignore_errors=True)
    shutil.copytree(here / d, out / d)

# Picture for link previews
im = Image.new("RGB", (1200, 630), "#1b1e25")
mark = Image.open(assets / "mark-light.png").convert("RGBA").resize((330, 330), Image.LANCZOS)
im.paste(mark, (80, 150), mark)
face = next(assets.glob("*SemiBold*.ttf"), None) or next(assets.glob("*Bold*.ttf"))
d = ImageDraw.Draw(im)
d.text((470, 196), "FokalDesk", font=ImageFont.truetype(str(face), 84), fill="#eceef1")
d.multiline_text((474, 312), "Your Android phone, as a studio\ncamera for your PC", font=ImageFont.truetype(str(face), 38), fill="#a9b2bd", spacing=12)
im.save(out / "img/share.png", optimize=True)

(out / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: %s/sitemap.xml\n" % SITE)
(out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "".join(
    "<url><loc>%s/%s</loc></url>\n" % (SITE, p) for p in [""] + pages) + "</urlset>\n")
(out / ".nojekyll").write_text("")      # serve these files as they are
print("Built index.html, " + ", ".join(pages) + " and 404.html")
if not EMAIL:
    print("EMAIL is empty: add your support address before you submit the privacy policy to Google Play")
