#!/usr/bin/python3 -I
"""Push PC status to the offsetkey dongle display.

Sends input method (fcitx5/rime Chinese vs English), Hyprland workspace,
focused app, CPU and memory load to the dongle over its vendor ("raw") USB HID
interface. The firmware side is boards/shields/dongle_display/widgets/
host_status.c; the report layout below must match struct host_status_report.

Installed as ~/.local/bin/offsetkey-host-status, run by the systemd user unit
offsetkey-host-status.service. Access to the hidraw node comes from
/etc/udev/rules.d/70-offsetkey-host-status.rules.
"""
import glob
import json
import os
import socket
import struct

# ---------- names shown for window classes ----------
# Explicit names win over the automatic rule in app_name(). Keys are window
# classes as reported by `hyprctl clients`; values are at most 14 characters.
APP_NAMES = {
    # "google-chrome": "chrome",
}
GENERIC_PARTS = {"desktop", "app", "client", "linux", "main", "gui", "bin", "stable"}
APP_LEN = 14
WORKSPACE_LEN = 3


def ascii_only(s):
    return "".join(c for c in s if 32 <= ord(c) < 127).strip()


def app_name(cls):
    """Short display name for a window class, max 14 characters.

    Reverse-DNS classes (com.vendor.App) are reduced to their last part; if
    that part is a generic word (org.telegram.desktop), the part before it is
    used instead.
    """
    cls = ascii_only(cls)
    if cls in APP_NAMES:
        return APP_NAMES[cls][:APP_LEN]
    parts = [p for p in cls.split(".") if p]
    if len(parts) >= 3:
        parts = parts[1:]
        while len(parts) > 1 and parts[-1].lower() in GENERIC_PARTS:
            parts.pop()
        cls = parts[-1]
    return (cls.lower() or "-")[:APP_LEN]


# ---------- data sources ----------
_cpu_prev = None


def cpu_percent():
    global _cpu_prev
    with open("/proc/stat") as f:
        v = list(map(int, f.readline().split()[1:8]))
    idle, total = v[3] + v[4], sum(v)
    prev, _cpu_prev = _cpu_prev, (idle, total)
    if not prev or total == prev[1]:
        return 0
    return round(100 * (1 - (idle - prev[0]) / (total - prev[1])))


def mem_percent():
    with open("/proc/meminfo") as f:
        info = dict(line.split(":") for line in f)
    total, avail = int(info["MemTotal"].split()[0]), int(info["MemAvailable"].split()[0])
    return round(100 * (total - avail) / total)


def hypr_dir():
    base = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid()), "hypr")
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if sig and os.path.exists(os.path.join(base, sig, ".socket.sock")):
        return os.path.join(base, sig)
    socks = glob.glob(os.path.join(base, "*", ".socket.sock"))
    return os.path.dirname(max(socks, key=os.path.getmtime)) if socks else None


def hypr_query(command):
    d = hypr_dir()
    if not d:
        return {}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            s.connect(os.path.join(d, ".socket.sock"))
            s.sendall(("j/" + command).encode())
            chunks = []
            while True:
                chunk = s.recv(8192)
                if not chunk:
                    break
                chunks.append(chunk)
        return json.loads(b"".join(chunks) or b"{}")
    except (OSError, ValueError):
        return {}


def hypr_state():
    workspace = str(hypr_query("activeworkspace").get("name", ""))
    cls = hypr_query("activewindow").get("class", "")
    return ascii_only(workspace)[:WORKSPACE_LEN], app_name(cls)


# ---------- dongle ----------
ZMK_HID_ID = "00001D50:0000615E"
RAW_USAGE_PAGE = bytes([0x06, 0x60, 0xFF])  # report descriptor starts with Usage Page 0xFF60
MAGIC = 0x4F
REPORT = struct.Struct("<BBBB%ds%ds" % (WORKSPACE_LEN, APP_LEN))
REPORT_SIZE = 32


def find_hidraw():
    for dev in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(os.path.join(dev, "device", "uevent")) as f:
                if ZMK_HID_ID not in f.read().upper():
                    continue
            with open(os.path.join(dev, "device", "report_descriptor"), "rb") as f:
                if f.read(3) != RAW_USAGE_PAGE:
                    continue
        except OSError:
            continue
        return "/dev/" + os.path.basename(dev)
    return None


def build_report(chinese, cpu, mem, workspace, app):
    body = REPORT.pack(MAGIC, 1 if chinese else 0, min(cpu, 100), min(mem, 100),
                       workspace.encode()[:WORKSPACE_LEN], app.encode()[:APP_LEN])
    # Leading 0 = "no report ID" for the hidraw write.
    return b"\0" + body.ljust(REPORT_SIZE, b"\0")


def main():
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    state = dict(chinese=False, cpu=0, mem=0, workspace="", app="-")
    dongle = dict(fd=None, last=None)
    hypr = dict(sock=None, pending=False)

    def fcitx(path, iface, method):
        try:
            reply = bus.call_sync("org.fcitx.Fcitx5", path, iface, method, None, None,
                                  Gio.DBusCallFlags.NO_AUTO_START, 200, None)
            return reply.unpack()[0]
        except GLib.Error:
            return None

    def send(force=False):
        report = build_report(**state)
        if not force and report == dongle["last"]:
            return
        if dongle["fd"] is None:
            path = find_hidraw()
            if not path:
                return
            try:
                dongle["fd"] = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
            except OSError:
                return
        try:
            os.write(dongle["fd"], report)
            dongle["last"] = report
        except OSError:
            try:
                os.close(dongle["fd"])
            except OSError:
                pass
            dongle["fd"], dongle["last"] = None, None

    def refresh_hypr():
        hypr["pending"] = False
        state["workspace"], state["app"] = hypr_state()
        send()
        return False

    def on_hypr_event(sock, _condition):
        try:
            data = sock.recv(65536)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data:
            sock.close()
            hypr["sock"] = None
            return False
        # Whatever happened (workspace switch, focus change, window closed...),
        # just re-read the current state once the burst of events has settled.
        if not hypr["pending"]:
            hypr["pending"] = True
            GLib.timeout_add(30, refresh_hypr)
        return True

    def connect_hypr():
        d = hypr_dir()
        if not d:
            return
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.connect(os.path.join(d, ".socket2.sock"))
            sock.setblocking(False)
        except OSError:
            return
        hypr["sock"] = sock
        GLib.io_add_watch(sock, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, on_hypr_event)

    def poll_ime():
        im = fcitx("/controller", "org.fcitx.Fcitx.Controller1", "CurrentInputMethod")
        state["chinese"] = (im == "rime" and
                            fcitx("/rime", "org.fcitx.Fcitx.Rime1", "IsAsciiMode") is False)
        send()
        return True

    def every_second():
        state["cpu"], state["mem"] = cpu_percent(), mem_percent()
        if hypr["sock"] is None:
            connect_hypr()
            refresh_hypr()
        # Always sent: the firmware blanks the host info when reports stop.
        send(force=True)
        return True

    cpu_percent()
    connect_hypr()
    refresh_hypr()
    poll_ime()
    GLib.timeout_add(250, poll_ime)
    GLib.timeout_add(1000, every_second)
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
