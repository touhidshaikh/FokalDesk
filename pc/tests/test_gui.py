"""Opens the real window without a screen and uses the new pages."""
import json, os, subprocess, sys

CODE = r'''
import os, sys, time
sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tests"]
from fokaldesk import plugins
from fokaldesk.gui import window as W
from test_editor import SECRET, clip
import cv2
p = clip(os.environ["FOKALDESK_MEDIA"] + "/a.mp4", 3, lambda im, t: cv2.putText(im, SECRET, (60, 300), 0, .95, (235, 235, 235), 2, cv2.LINE_AA))
app = W.setup_app([]); w = W.Window(); w.show()
def until(f, s=40):
    e = time.time() + s
    while not f():
        assert time.time() < e, "timed out"
        app.processEvents(); time.sleep(.01)
s = w.settings_page
s.plug_example(); s.set_plugin(w.engine.plugins.all[0], True)
row = lambda: [w.scene_row.itemAt(i).widget().text() for i in range(w.scene_row.count())]
assert row()[-1] == "Example" and len(row()) == 6
w.engine.do("scene", "Example"); until(lambda: w.scene_btn["Example"].isChecked())
s.set_plugin(w.engine.plugins.all[0], False); assert len(row()) == 5; until(lambda: w.S["scene"]["current"] == "Camera")
s.set_key("mute", "ctrl+alt+1"); assert w.S["hotkeys"]["scene1"] == "" and w.S["hotkeys"]["mute"] == "ctrl+alt+1"
for i in range(w.nav.id(w.nav.buttons()[-1]) + 1): w.show_page(i)
for n in s.names: s.open(n); app.processEvents()
ed = w.editor; ed.open(str(p)); until(lambda: ed.view.img is not None)
ed.scan(); until(lambda: not ed.job.running and ed.edit.scanned); assert ed.finds.count() >= 1
ed.drawing = "cover"; ed.on_box(.1, .1, .3, .3); assert ed.edit.findings[-1]["kind"] == "manual"
ed.b_reel.click(); until(lambda: ed.view.img.height() > ed.view.img.width())
ed.toggle(); time.sleep(.3); app.processEvents(); assert ed.player.now > .2; ed.toggle()
w.S.set("general.confirm", False); w.close(); print("window ok"); sys.stdout.flush(); os._exit(0)
'''


def test_window(tmp_path):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=str(tmp_path / "c"), APPDATA=str(tmp_path / "c"),
               FOKALDESK_MEDIA=str(tmp_path / "m"), XDG_RUNTIME_DIR=str(tmp_path))
    (tmp_path / "m").mkdir()
    r = subprocess.run([sys.executable, "-W", "ignore", "-c", CODE, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))], env=env,
                       capture_output=True, text=True, timeout=180)
    assert "window ok" in r.stdout, r.stdout + r.stderr[-3000:]
