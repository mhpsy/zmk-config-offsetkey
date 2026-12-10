#!/usr/bin/python3 -I
"""Pixel preview of the dongle's 128x64 OLED status screen.

Draws the planned layout with the same font (LVGL unscii-8) and the same icon
bitmaps the firmware uses, fed with live data from this PC. It is a mock-up for
deciding the layout, not the firmware code itself.

  preview.py              live window
  preview.py --png FILE   write one frame to FILE and exit
  preview.py --sample     use fixed sample data instead of live data
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "host-status"))
from offsetkey_host_status import cpu_percent, hypr_state, mem_percent  # noqa: E402
WIDGETS = os.path.join(HERE, "..", "..", "boards", "shields", "dongle_display", "widgets")
W, H, SCALE = 128, 64, 6


# ---------- assets parsed from the firmware sources ----------
def load_font():
    src = open(os.path.join(HERE, "lv_font_unscii_8.c")).read()
    body = src[src.index("glyph_bitmap[] = {"):]
    body = body[:body.index("};")]
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    bitmap = [int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]+", body)]
    glyphs = [tuple(map(int, m)) for m in re.findall(
        r"\.bitmap_index = (\d+), \.adv_w = (\d+), \.box_w = (\d+), \.box_h = (\d+), "
        r"\.ofs_x = (-?\d+), \.ofs_y = (-?\d+)", src)]
    return bitmap, glyphs


def load_icons(filename):
    src = open(os.path.join(WIDGETS, filename)).read()
    icons = {}
    for m in re.finditer(r"uint8_t (\w+)_map\[\] = \{(.*?)\};.*?\.header\.w = (\d+),"
                         r"\s*\.header\.h = (\d+)", src, flags=re.S):
        name, body, w, h = m.group(1), m.group(2), int(m.group(3)), int(m.group(4))
        data = [int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]+",
                                               re.sub(r"/\*.*?\*/", "", body, flags=re.S))][8:]
        stride = (w + 7) // 8
        icons[name] = [[(data[y * stride + x // 8] >> (7 - x % 8)) & 1 for x in range(w)]
                       for y in range(h)]
    return icons


FONT_BITMAP, FONT_GLYPHS = load_font()
ICONS = {}
for f in ("modifiers_sym.c", "output_status_sym.c", "host_status.c"):
    ICONS.update(load_icons(f))


# ---------- tiny framebuffer ----------
class Screen:
    def __init__(self):
        self.px = [[0] * W for _ in range(H)]

    def set(self, x, y, on=1):
        if 0 <= x < W and 0 <= y < H:
            self.px[y][x] = on

    def rect(self, x, y, w, h, on=1):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                self.set(xx, yy, on)

    def icon(self, name, x, y, invert=False):
        for yy, row in enumerate(ICONS[name]):
            for xx, bit in enumerate(row):
                if bit:
                    self.set(x + xx, y + yy, 0 if invert else 1)

    def text(self, s, x, y, invert=False):
        """8px unscii text, 9px pitch (letter-space 1) like the firmware style."""
        for ch in s:
            code = ord(ch)
            if 32 <= code < 128:
                idx, _adv, bw, bh, ox, oy = FONT_GLYPHS[code - 32 + 1]
                top = y + 9 - oy - bh
                for i in range(bw * bh):
                    if (FONT_BITMAP[idx + i // 8] >> (7 - i % 8)) & 1:
                        self.set(x + ox + i % bw, top + i // bw, 0 if invert else 1)
            x += 9
        return x

    @staticmethod
    def text_width(s):
        return len(s) * 9 - 1


# ---------- data ----------
SAMPLE = dict(workspace="3", app="firefox", cpu=23, mem=61, chinese=True, caps=False,
              layer="base", batt=(85, 72), mods=("control",), usb_ok=True)


def busctl(path, iface, method):
    try:
        out = subprocess.run(["busctl", "--user", "call", "org.fcitx.Fcitx5", path, iface, method],
                             capture_output=True, text=True, timeout=1).stdout.strip()
        return out.split(" ", 1)[1].strip('"') if " " in out else None
    except Exception:
        return None


def live():
    d = dict(SAMPLE, mods=())
    d["workspace"], d["app"] = hypr_state()
    d["workspace"] = d["workspace"] or "?"
    d["cpu"], d["mem"] = cpu_percent(), mem_percent()
    im = busctl("/controller", "org.fcitx.Fcitx.Controller1", "CurrentInputMethod")
    d["chinese"] = im == "rime" and busctl("/rime", "org.fcitx.Fcitx.Rime1", "IsAsciiMode") == "false"
    return d


# ---------- layout ----------
def draw(d):
    s = Screen()

    # top-left: output (USB + ready mark, selection bar above)
    s.rect(3, 0, 11, 2)
    s.icon("sym_usb", 1, 4)
    s.icon("sym_ok" if d["usb_ok"] else "sym_nok", 3, 6)

    # top-middle: workspace number in an inverted box
    ws = d["workspace"][:3]
    bw = Screen.text_width(ws) + 6
    s.rect(22, 3, bw, 13)
    s.text(ws, 25, 5, invert=True)

    # top-right: battery of the two halves
    for i, level in enumerate(d["batt"]):
        y = i * 10
        label = "%3u%%" % level
        s.text(label, W - 7 - Screen.text_width(label), y)
        s.rect(W - 5, y, 5, 8)                      # battery body
        s.set(W - 5, y, 0), s.set(W - 1, y, 0)      # rounded top = terminal
        empty = 0 if level > 90 else 1 if level > 70 else 2 if level > 50 else 3 if level > 30 else 4
        if level <= 10:
            empty = 5
        s.rect(W - 4, y + 2, 3, empty, 0)

    # focused app
    s.text(d["app"][:14], 1, 22)

    # cpu / mem
    s.text("CPU%u%% MEM%u%%" % (d["cpu"], d["mem"]), 1, 33)

    # bottom-left: modifiers (Arch / Alt / Ctrl / Shift)
    for i, name in enumerate(("win", "alt", "control", "shift")):
        x, active = 1 + 15 * i, name in d["mods"]
        s.icon(name, x, 48 if active else 49)
        if active:
            s.rect(x, 62, 14, 2)

    # bottom-right: IME + caps, layer
    if d["chinese"]:
        s.icon("ime_zh", 67, 44)
    else:
        s.text("EN", 66, 45)
    if d["caps"]:
        s.text("CAPS", 88, 45)
    s.text(d["layer"][:6], 66, 55)
    return s


# ---------- output ----------
def paint(cr, s):
    cr.set_source_rgb(0.02, 0.02, 0.03)
    cr.paint()
    cr.set_source_rgb(0.75, 0.9, 1.0)
    for y in range(H):
        for x in range(W):
            if s.px[y][x]:
                cr.rectangle(x * SCALE, y * SCALE, SCALE - 1, SCALE - 1)
    cr.fill()


def main():
    sample = "--sample" in sys.argv
    get = (lambda: SAMPLE) if sample else live
    if "--png" in sys.argv:
        import cairo
        import time
        if not sample:
            live(), time.sleep(0.3)  # prime the CPU delta
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W * SCALE, H * SCALE)
        paint(cairo.Context(surf), draw(get()))
        surf.write_to_png(sys.argv[sys.argv.index("--png") + 1])
        return

    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk

    def activate(app):
        win = Gtk.ApplicationWindow(application=app, title="dongle display preview")
        win.set_default_size(W * SCALE, H * SCALE)
        win.set_resizable(False)
        area = Gtk.DrawingArea()
        area.set_content_width(W * SCALE)
        area.set_content_height(H * SCALE)
        area.set_draw_func(lambda _a, cr, _w, _h: paint(cr, draw(get())))
        win.set_child(area)
        GLib.timeout_add(500, lambda: (area.queue_draw(), True)[1])
        win.present()

    app = Gtk.Application(application_id="dev.offsetkey.DisplayPreview")
    app.connect("activate", activate)
    app.run(None)


if __name__ == "__main__":
    main()
