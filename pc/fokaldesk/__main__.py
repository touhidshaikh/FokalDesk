import argparse, sys, time


def main():
    from . import plat
    plat.setup()
    p = argparse.ArgumentParser(prog="fokaldesk", description="Your phone as a studio camera and microphone.")
    p.add_argument("--background", action="store_true", help="start minimised")
    s = p.add_subparsers(dest="cmd")
    d = s.add_parser("doctor", help="check the setup")
    d.add_argument("--fix", action="store_true", help="offer to run the fixes")
    d.add_argument("--screen", action="store_true", help="test Wayland screen sharing step by step")
    c = s.add_parser("ctl", help="control a running FokalDesk")
    c.add_argument("action", help="scene, mute, record, replay, cut, zoom, snapshot, mark, live, angle, prompter or status")
    c.add_argument("arg", nargs="?")
    h = s.add_parser("run", help="run without a window")
    h.add_argument("--phone", required=True, help="IP address, or 'usb'")
    m = s.add_parser("sim", help="start a simulated phone for testing")
    m.add_argument("--port", type=int, default=47110)
    t = s.add_parser("selftest", help="check that everything in this build works")
    t.add_argument("--camera", action="store_true", help="also read the virtual camera back (Windows)")
    t.add_argument("--report", help="write the result to this file")
    a = p.parse_args()
    if a.cmd == "selftest":
        from .selftest import main as f
        return f(a.camera, a.report)
    if a.cmd == "doctor":
        if a.screen:
            from .portal import test
            return test()
        from .doctor import main as f
        return f(a.fix)
    if a.cmd == "ctl":
        from .control import send
        r = send(a.action, a.arg)
        if r is None:
            print("FokalDesk is not running", file=sys.stderr)
            return 1
        print(r if isinstance(r, str) else "\n".join("%s: %s" % kv for kv in r.items()))
        return 0
    if a.cmd == "sim":
        from .sim import main as f
        return f(a.port)
    if a.cmd == "run":
        return headless(a.phone)
    from .gui.window import main as f
    return f(a.background)


def headless(phone):
    from . import transport
    from .control import Server
    from .engine import Engine
    e = Engine()
    e.preview_on = False
    e.on_log = lambda lv, m: print(m, flush=True)
    e.confirm = lambda c, n: input("Pairing with %s. Does the phone show %s? [y/N] " % (n, c)).strip().lower() == "y"
    if phone == "usb":
        found = transport.adb_devices()
        u = transport.aoa_candidates()
        if not found and not u:
            print("No phone found on USB", file=sys.stderr)
            return 1
        addr = ("adb", found[0][0]) if found else ("aoa", u[0][0], u[0][1])
    else:
        addr = ("tcp", phone.split(":")[0], int(phone.split(":")[1]) if ":" in phone else transport.PORT)
    e.start()
    srv = Server(e)
    e.connect(addr)
    try:
        while e.links:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    srv.close()
    e.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
