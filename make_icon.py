"""Draw the app icon (vinyl disc + 3 waveform colors bass / mid / treble) into app.ico and icon.png. Needs Pillow."""
import os

from PIL import Image, ImageDraw

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SS = 8  # draw SS times larger, then downscale for smooth edges


def lerp(a, b, t):
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def draw(size):
    n = size * SS
    small = size <= 32  # small sizes: drop grooves and tonearm to avoid mush
    grad = Image.new("RGBA", (1, n))
    for y in range(n):
        grad.putpixel((0, y), lerp((58, 34, 120), (12, 14, 34), y / (n - 1)) + (255,))
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, n - 1, n - 1), radius=int(n * 0.22), fill=255)
    img.paste(grad.resize((n, n)), (0, 0), mask)
    d = ImageDraw.Draw(img)

    cx, cy = (n * 0.5, n * 0.5) if small else (n * 0.47, n * 0.53)

    def circle(r, **kw):
        d.ellipse((cx - r * n, cy - r * n, cx + r * n, cy + r * n), **kw)

    r = 0.43 if small else 0.38
    circle(r + (0.025 if small else 0.012), fill=(120, 130, 190, 255))  # light rim separating the disc from the background
    circle(r, fill=(10, 10, 14, 255))
    if not small:
        for k in (0.34, 0.30, 0.26, 0.22):
            circle(k, outline=(46, 46, 60, 255), width=max(1, n // 200))
    # disc label: 3 arcs red / green / blue
    lab = 0.24 if small else 0.17
    box = (cx - lab * n, cy - lab * n, cx + lab * n, cy + lab * n)
    for start, color in ((-90, (255, 68, 96)), (30, (46, 214, 128)), (150, (56, 150, 255))):
        d.pieslice(box, start, start + 120, fill=color + (255,))
    circle(0.075 if small else 0.05, fill=(245, 246, 255, 255))
    circle(0.028 if small else 0.017, fill=(10, 10, 14, 255))
    if not small:  # tonearm
        w = int(n * 0.036)
        pivot, bend, tip = (n * 0.83, n * 0.17), (n * 0.83, n * 0.46), (n * 0.70, n * 0.62)
        white = (240, 242, 255, 255)
        d.line((pivot, bend, tip), fill=white, width=w, joint="curve")
        for (x, y), rr in ((pivot, 0.075), (tip, 0.034)):
            d.ellipse((x - rr * n, y - rr * n, x + rr * n, y + rr * n), fill=white)
        d.ellipse((pivot[0] - n * 0.03, pivot[1] - n * 0.03, pivot[0] + n * 0.03, pivot[1] + n * 0.03),
                  fill=(58, 34, 120, 255))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    images = [draw(s) for s in SIZES]
    images[-1].save(os.path.join(here, "app.ico"), sizes=[(s, s) for s in SIZES], append_images=images[:-1])
    images[-1].save(os.path.join(here, "icon.png"))


if __name__ == "__main__":
    main()
