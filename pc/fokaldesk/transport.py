"""Byte-stream transports: TCP (Wi-Fi, USB tethering, adb) and USB accessory."""
import socket, subprocess, time

from .plat import NOWIN, WINDOWS, adb
from .proto import PORT


class TcpIO:
    def __init__(self, sock):
        self.s = sock
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.f = sock.makefile("rb", buffering=256 * 1024)

    def read_exact(self, n):
        d = self.f.read(n)
        if d is None or len(d) < n:
            raise ConnectionError("connection closed")
        return d

    def write(self, b):
        self.s.sendall(b)

    def set_timeout(self, t):
        self.s.settimeout(t)

    def close(self):
        try:
            self.s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.f.close()
        self.s.close()


def tcp_connect(host, port=PORT, timeout=4):
    return TcpIO(socket.create_connection((host, port), timeout))


# --- adb: used when USB debugging is already on -----------------------------
def adb_devices():
    if not adb():
        return []
    try:
        out = subprocess.run([adb(), "devices", "-l"], capture_output=True, text=True, timeout=6, **NOWIN).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    r = []
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) >= 2 and p[1] == "device" and not p[0].startswith("emulator") and ":" not in p[0]:
            model = next((x[6:].replace("_", " ") for x in p if x.startswith("model:")), p[0])
            r.append((p[0], model))
    return r


def adb_connect(serial):
    out = subprocess.run([adb(), "-s", serial, "forward", "tcp:0", "tcp:%d" % PORT],
                         capture_output=True, text=True, timeout=8, **NOWIN)
    if out.returncode:
        raise ConnectionError("adb: " + out.stderr.strip())
    port = int(out.stdout.strip())
    try:
        io = tcp_connect("127.0.0.1", port)
    except OSError:
        adb_unforward(serial, port)
        raise
    close = io.close

    def close_and_remove():
        close()
        adb_unforward(serial, port)
    io.close = close_and_remove
    return io


def adb_unforward(serial, port):
    subprocess.run([adb(), "-s", serial, "forward", "--remove", "tcp:%d" % port],
                   capture_output=True, timeout=5, **NOWIN)


# --- Android Open Accessory: plain USB cable, no debugging needed -----------
GOOGLE = 0x18D1
ACCESSORY_PIDS = (0x2D00, 0x2D01)
IDENT = ("FokalDesk", "FokalDesk", "FokalDesk PC", "1", "", "fokaldesk")
PHONE_VENDORS = {0x18D1, 0x04E8, 0x2717, 0x22B8, 0x2A70, 0x0BB4, 0x12D1, 0x0FCE, 0x1004, 0x22D9,
                 0x2D95, 0x0B05, 0x17EF, 0x2A45, 0x1BBB, 0x0E8D, 0x05C6, 0x19D2, 0x29A9, 0x2AE5, 0x0421, 0x3725}


def split_short(data, chunk=16384):
    """Split so each transfer ends in a short packet, or exactly fills a read.

    USB bulk reads only finish on a short packet or a full buffer, and the
    Android accessory driver never sends zero-length packets.
    """
    out = [data[i:i + chunk] for i in range(0, len(data), chunk)]
    if out and len(out[-1]) != chunk and len(out[-1]) % 512 == 0:
        last = out.pop()
        out += [last[:-1], last[-1:]]
    return out


class AoaIO:
    def __init__(self, dev):
        import usb.util
        self.dev, self.usb = dev, usb
        try:
            dev.set_configuration()
        except usb.core.USBError:
            pass
        itf = dev.get_active_configuration()[(0, 0)]
        ends = list(itf)
        self.ein = next(e for e in ends if usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN)
        self.eout = next(e for e in ends if usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT)
        self.buf = bytearray()
        self.timeout = 5000
        self.closed = False

    def set_timeout(self, t):
        self.timeout = int((t or 8) * 1000)

    def read_exact(self, n):
        end = time.time() + self.timeout / 1000
        while len(self.buf) < n:
            if self.closed:
                raise ConnectionError("closed")
            try:
                self.buf += self.ein.read(16384, 500)
            except self.usb.core.USBTimeoutError:
                if time.time() > end:
                    raise ConnectionError("USB timeout")
            except self.usb.core.USBError as e:
                raise ConnectionError(str(e)) from e
        d = bytes(self.buf[:n])
        del self.buf[:n]
        return d

    def write(self, b):
        try:
            for c in split_short(bytes(b)):
                self.eout.write(c, 4000)
        except self.usb.core.USBError as e:
            raise ConnectionError(str(e)) from e

    def close(self):
        self.closed = True
        try:
            self.usb.util.dispose_resources(self.dev)
        except Exception:
            pass


def aoa_candidates():
    """USB devices that look like phones, as (bus, address, name)."""
    if WINDOWS:   # Windows would need a driver swapped for each phone; use adb or Wi-Fi there
        return []
    try:
        import usb.core
        r = []
        for d in usb.core.find(find_all=True):
            if d.idVendor in PHONE_VENDORS and d.bDeviceClass in (0, 0xEF, 0xFF):
                try:
                    name = d.product or "Android phone"
                except Exception:
                    name = "Android phone"
                r.append((d.bus, d.address, name))
        return r
    except Exception:
        return []


def aoa_connect(bus, address):
    import usb.core

    def accessory():
        return next((x for x in usb.core.find(find_all=True, idVendor=GOOGLE)
                     if x.idProduct in ACCESSORY_PIDS and x.bus == bus), None)
    d = accessory()
    if d is None:
        dev = usb.core.find(custom_match=lambda x: x.bus == bus and x.address == address)
        if dev is None:
            raise ConnectionError("phone was unplugged")
        try:
            v = dev.ctrl_transfer(0xC0, 51, 0, 0, 2, 1000)
            if len(v) < 2 or v[0] | v[1] << 8 < 1:
                raise ConnectionError("this phone does not support USB accessory mode")
            for i, s in enumerate(IDENT):
                dev.ctrl_transfer(0x40, 52, 0, i, s.encode() + b"\0", 1000)
            dev.ctrl_transfer(0x40, 53, 0, 0, None, 1000)
        except usb.core.USBError as e:
            raise ConnectionError("USB: %s (run 'fokaldesk doctor' if this is a permission error)" % e) from e
        for _ in range(40):
            time.sleep(0.2)
            d = accessory()
            if d is not None:
                break
        else:
            raise ConnectionError("phone did not enter accessory mode")
        time.sleep(0.5)
    io = AoaIO(d)
    # The app opens after the user accepts Android's prompt, so allow time.
    io.set_timeout(30)
    return io


# --- Wi-Fi discovery ---------------------------------------------------------
class Discovery:
    def __init__(self):
        self.found = {}
        self.zc = None

    def start(self):
        try:
            from zeroconf import ServiceBrowser, Zeroconf
            self.zc = Zeroconf()
            ServiceBrowser(self.zc, "_fokaldesk._tcp.local.", self)
        except Exception as e:
            self.error = str(e)

    def add_service(self, zc, typ, name):
        i = zc.get_service_info(typ, name, 2500)
        if i:
            addrs = [a for a in i.parsed_addresses() if ":" not in a]
            if addrs:
                self.found[name] = (name.split("._fokaldesk")[0], addrs[0], i.port)

    update_service = add_service

    def remove_service(self, zc, typ, name):
        self.found.pop(name, None)

    def stop(self):
        if self.zc:
            self.zc.close()
