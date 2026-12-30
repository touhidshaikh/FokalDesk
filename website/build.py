"""Puts the logo into src.html and writes index.html, one file that can be hosted anywhere. Needs Pillow."""
import base64, io
from pathlib import Path
from PIL import Image

here = Path(__file__).parent


def uri(name):
    im = Image.open(here.parent / "pc/fokaldesk/assets" / name).convert("RGBA").resize((300, 300), Image.LANCZOS)
    b = io.BytesIO()
    im.quantize(64).save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


s = (here / "src.html").read_text()
s = s.replace("__MARK_DARK__", uri("mark.png")).replace("__MARK_LIGHT__", uri("mark-light.png"))
(here / "index.html").write_text(s)
print(len(s) // 1024, "KB")
