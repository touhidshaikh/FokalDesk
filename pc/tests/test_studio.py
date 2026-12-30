import copy, os, sys, time
import cv2, numpy as np, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fokaldesk import look, native, sound
from fokaldesk.settings import DEFAULTS
from fokaldesk.sim import backdrop, person

L = lambda **k: {**copy.deepcopy(DEFAULTS["look"]), **k}
D = DEFAULTS["desk"]


def scene(): return person(backdrop(1280, 720), 1.0)


@pytest.mark.parametrize("use_c", [True, False])
def test_grade(use_c, monkeypatch):
    if use_c and not native.lib: pytest.skip("not built")
    if not use_c: monkeypatch.setattr(native, "lib", None)
    im = scene(); k = look.Look()
    assert k.process(im, L(), D) is im                                   # no effects, no cost
    assert k.process(im, L(exposure=30), D).mean() > im.mean() + 8
    g = k.process(im, L(saturation=-100), D).astype(int)
    assert np.abs(g[..., 0] - g[..., 2]).max() <= 6
    w = k.process(im, L(temperature=50), D).astype(int)
    assert w[..., 2].mean() - w[..., 0].mean() > im[..., 2].mean() - im[..., 0].mean() + 10


def test_cube(tmp_path):
    f = tmp_path / "swap.cube"          # swaps red and blue
    n = 5; v = [f"{b/4} {g/4} {r/4}" for b in range(n) for g in range(n) for r in range(n)]
    f.write_text("TITLE \"x\"\nLUT_3D_SIZE 5\n" + "\n".join(v))
    im = scene(); out = look.Look().process(im, L(lut=str(f)), D)
    assert np.abs(out.astype(int) - im[..., ::-1]).max() <= 4
    f.write_text("LUT_3D_SIZE 5\n0 0 0\n"); k = look.Look()
    k.process(im, L(lut=str(f)), D); assert "valid" in k.grade.error


def test_background_keeps_person():
    im = scene(); k = look.Look()
    for _ in range(4): out = k.process(im, L(background="color", bg_color="#0000FF"), D)
    assert np.abs(out[40, 40].astype(int) - (255, 0, 0)).max() < 12        # backdrop replaced
    f = im[300:330, 640:690].astype(int)
    assert np.abs(out[300:330, 640:690] - f).mean() < 6                    # face untouched


def test_chroma():
    im = np.full((360, 640, 3), look.hex_bgr("#00B140"), np.uint8); cv2.circle(im, (320, 180), 90, (140, 170, 215), -1)
    out = look.Look().process(im, L(background="color", bg_color="#101010", chroma=True), D)
    assert out[10, 10].max() < 24 and abs(int(out[180, 320, 2]) - 215) < 4


def test_autoframe_centres_off_centre_person():
    im = scene(); im = np.roll(im, 260, 1); k = look.Look()
    for _ in range(150): out = k.process(im, L(autoframe=True, framing=70), D)
    cols = np.flatnonzero((look.Segmenter().mask(out)[60:140] > .6).any(0))
    assert k.box[0] > 0.6 and k.box[2] < 0.95


def test_desk_flattens():
    im = np.full((720, 1280, 3), (40, 52, 74), np.uint8)
    q = np.float32([[420, 120], [900, 150], [1050, 640], [280, 600]])
    page = np.full((800, 600, 3), 235, np.uint8); page[:30] = 20
    cv2.warpPerspective(page, cv2.getPerspectiveTransform(np.float32([[0, 0], [600, 0], [600, 800], [0, 800]]), q),
                        (1280, 720), im, borderMode=cv2.BORDER_TRANSPARENT)
    k = look.Look(); out = k.process(im, L(), {**D, "enabled": True})
    assert np.abs(k.quad - look.order_quad(q)).max() < 45
    assert out[400, 640].min() > 215


def run(x, **kw):
    v, S = sound.VoiceChain(), {**DEFAULTS["sound"], **kw}
    return np.concatenate([v.process(x[i:i + 960], S) for i in range(0, len(x), 960)]), v


def test_denoise_and_limit():
    rng = np.random.default_rng(0); t = np.arange(48000 * 4) / 48000
    noise = rng.normal(0, .02, len(t)); voice = sum(np.sin(2*np.pi*150*k*t)/k for k in range(1, 14)) * .15 * (np.sin(2*np.pi*1.5*t) > 0)
    raw = dict(highpass=False, presence=0, compressor=False, limiter=False)
    y, _ = run((noise + voice).astype("f4"), gate=80, **raw)
    quiet = (np.sin(2*np.pi*1.5*(t - .01)) < -.5) & (t > 2); loud = (np.sin(2*np.pi*1.5*(t - .01)) > .5) & (t > 2)
    n_db = 20*np.log10(y[quiet].std() / noise[quiet].std()); v_db = 20*np.log10(y[loud].std() / (noise + voice)[loud].std())
    print(n_db, v_db); assert n_db < -10 and v_db > -2
    y, v = run((voice * 5).astype("f4"), gain=12)
    assert np.abs(y).max() <= .8901 and v.clipped is not None
    assert not run(voice.astype("f4"), mute=True)[0].any()


def test_delay():
    x = np.zeros(48000, "f4"); x[4800] = .5
    S = {**DEFAULTS["sound"], **sound.PRESETS["Raw"], "limiter": False}; v = sound.VoiceChain()
    y = np.concatenate([v.process(x[i:i+960], S, 100) for i in range(0, 48000, 960)])
    assert np.argmax(y) == 4800 + 4800


def test_speed():
    im = cv2.resize(scene(), (1920, 1080)); k = look.Look()
    for name, kw in dict(grade=dict(contrast=20), blur=dict(background="blur"), all=dict(background="blur", autoframe=True, contrast=20)).items():
        k.process(im, L(**kw), D); t = time.time()
        for _ in range(8): k.process(im, L(**kw), D)
        print(name, round((time.time() - t) / 8 * 1000, 1), "ms")
