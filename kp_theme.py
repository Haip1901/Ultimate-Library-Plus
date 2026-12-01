"""kp_theme - Monet (Material You) style palette generated from one source color. No Qt.

Computed in OKLCH: keeps the lightness of the base palette (contrast unchanged), changes only the hue.
Backgrounds / frames are lightly tinted with the source color, the accent more strongly. ok / warn / err colors are unchanged.
"""
import math
import os
import sys

PRESETS = {"violet": "#7c5cff", "pink": "#e0569a", "orange": "#e8710a", "amber": "#c99700",
           "teal": "#00a39a", "green": "#3d9a40"}
DYNAMIC = ("wallpaper", "cover")
CHOICES = ("default",) + tuple(PRESETS) + DYNAMIC

_SURFACE = ("bg", "card", "btn", "btn_hover", "btn_press", "field", "field_focus", "log_bg", "dis_bg")
_LINE = ("border", "btn_border", "track", "scroll", "scroll_hover")
_TEXT = ("text", "text2", "text3", "dis_text")


def _lin(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _srgb(v):
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def to_oklch(r, g, b):
    """r, g, b 0..255 -> (L, C, hue in degrees)."""
    r, g, b = _lin(r / 255), _lin(g / 255), _lin(b / 255)
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    bb = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return L, math.hypot(a, bb), math.degrees(math.atan2(bb, a)) % 360


def from_oklch(L, C, h):
    """-> '#rrggbb'. Colors outside the sRGB gamut get their chroma reduced to fit."""
    while True:
        a, b = C * math.cos(math.radians(h)), C * math.sin(math.radians(h))
        l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
        m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
        s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
        out = (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
               -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
               -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)
        if C < 0.001 or all(-0.0005 <= v <= 1.0005 for v in out):
            return "#" + "".join(f"{round(_srgb(min(1.0, max(0.0, v))) * 255):02x}" for v in out)
        C *= 0.92


def palette(base, seed, mode):
    """base: base palette (dict of '#rrggbb') of `mode` (dark | light); seed: source color or None."""
    if not seed:
        return dict(base)
    _L, chroma, hue = to_oklch(*rgb(seed))
    dark = mode == "dark"
    out = dict(base)
    for keys, c in ((_SURFACE, 0.022 if dark else 0.016), (_LINE, 0.032 if dark else 0.024), (_TEXT, 0.014)):
        for k in keys:
            L = to_oklch(*rgb(base[k]))[0]
            if not dark and keys is _SURFACE:
                L = min(L, 0.99)  # pure white cannot be tinted
            out[k] = from_oklch(L, c, hue)
    if dark:
        c = max(0.07, min(chroma, 0.13))
        levels = (0.80, 0.85, 0.74)
        out["on_accent"] = from_oklch(0.18, 0.04, hue)
    else:
        c = max(0.08, min(chroma, 0.17))
        levels = (0.50, 0.54, 0.58)
        out["on_accent"] = "#ffffff"
    for k, L in zip(("accent", "accent_hover", "accent_press"), levels):
        out[k] = from_oklch(L, c, hue)
    return out


def seed_from_pixels(pixels):
    """Most prominent color of an image (list of (r, g, b)). None if the image is nearly black and white."""
    bins = [[0.0, 0, 0, 0, 0] for _ in range(24)]  # weight, score, sum of r, g, b
    total = colorful = 0
    for r, g, b in pixels:
        total += 1
        L, c, h = to_oklch(r, g, b)
        if c < 0.04 or not 0.25 < L < 0.95:
            continue
        colorful += 1
        x = bins[int(h // 15) % 24]
        x[0] += c
        x[1] += 1
        x[2] += r
        x[3] += g
        x[4] += b
    if not total or colorful < 0.02 * total:
        return None
    best = max(range(24), key=lambda i: bins[i][0] + 0.5 * (bins[i - 1][0] + bins[(i + 1) % 24][0]))
    near = [bins[(best + d) % 24] for d in (-1, 0, 1)]
    n = sum(x[1] for x in near)
    return "#" + "".join(f"{round(sum(x[k] for x in near) / n):02x}" for k in (2, 3, 4))


def similar(a, b, degrees=8):
    """Two source colors have almost the same hue (avoids recoloring for tiny differences)."""
    if not a or not b:
        return a == b
    d = abs(to_oklch(*rgb(a))[2] - to_oklch(*rgb(b))[2])
    return min(d, 360 - d) < degrees


# ---------------------------------------------------------------- colors from Windows
def wallpaper_path():
    """Current Windows wallpaper file, '' if none."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.user32.SystemParametersInfoW(0x0073, len(buf), buf, 0)  # SPI_GETDESKWALLPAPER
        if buf.value and os.path.isfile(buf.value):
            return buf.value
    except Exception:
        pass
    p = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Themes", "TranscodedWallpaper")
    return p if os.path.isfile(p) else ""


def system_accent():
    """Windows accent color ('#rrggbb'), None if unreadable."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as k:
            v = winreg.QueryValueEx(k, "AccentColor")[0]  # 0xAABBGGRR
        return f"#{v & 255:02x}{(v >> 8) & 255:02x}{(v >> 16) & 255:02x}"
    except Exception:
        return None
