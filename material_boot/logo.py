"""A logo of your own for the cookie (GRUB's machine-logo.png, the Plymouth splash, every preview). Pillow + stdlib.

The picture comes from a person, so it is never stored as sent: `sanitize` decodes it (PNG, JPEG or WebP only, no SVG: an SVG can carry script; size and pixel
limits), flattens animation to the first frame and encodes a fresh RGBA PNG at most 512 px on a side. That PNG is what the editor stages and what the root helper
writes (it runs `sanitize` again: it does not trust the caller) to LOGO_PATH. `render` then makes the picture the theme draws: a dark silhouette like the firmware's
logo (the default) or the picture in full colour.
"""

import io
from pathlib import Path

from PIL import Image, ImageChops

from .conf import LOGO_PATH  # the one place the helper writes and LOGO_FILE may name

FORMATS = ("PNG", "JPEG", "MPO", "WEBP")  # MPO: a JPEG with extra frames (some phones); only its first frame is read
MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 24_000_000
MAX_SIDE = 512
INK = (0x14, 0x14, 0x18)  # the silhouette's colour: the same as the firmware logo's


class LogoError(ValueError):
    """The picture cannot be used; the message is meant for the person."""


def sanitize(raw):
    """PNG bytes (RGBA, at most MAX_SIDE on a side) decoded from `raw`, or LogoError."""
    if not raw or len(raw) > MAX_BYTES:
        raise LogoError(f"the logo must be between 1 byte and {MAX_BYTES // 1024 // 1024} MB")
    old = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow refuses a bigger picture while it is open (a decompression bomb)
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in FORMATS:
                raise LogoError("the logo must be a PNG, JPEG or WebP picture (SVG is not accepted)")
            if im.width * im.height > MAX_PIXELS:
                raise LogoError("the logo picture is too large")
            im.seek(0)
            im = im.convert("RGBA")
    except LogoError:
        raise
    except Exception:
        raise LogoError("that is not a readable PNG, JPEG or WebP picture") from None
    finally:
        Image.MAX_IMAGE_PIXELS = old
    im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _mask(im):
    """Where the logo is, as an 8-bit mask. A picture with a transparent background: its alpha. An opaque one (a JPEG): how far each pixel is from the
    background colour, taken from the four corners."""
    a = im.getchannel("A")
    if a.getextrema()[0] < 250:
        return a
    rgb = im.convert("RGB")
    w, h = rgb.size
    px = [rgb.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    bg = tuple(sorted(c[i] for c in px)[1] for i in range(3))  # the middle of four: one odd corner does not decide
    diff = Image.new("RGB", rgb.size, bg)
    d = ImageChops.difference(rgb, diff).convert("L")
    return d.point(lambda v: 0 if v < 24 else min(255, v * 3))


def render(png_bytes_or_path, size, style="silhouette"):
    """The square RGBA picture of side `size` the theme draws: `silhouette` (a dark shape from the picture's alpha or its difference from the background) or
    `colour` (the picture as it is). Trimmed to what is drawn and centred. None when the picture is blank."""
    src = io.BytesIO(png_bytes_or_path) if isinstance(png_bytes_or_path, (bytes, bytearray)) else png_bytes_or_path
    with Image.open(src) as im:
        im = im.convert("RGBA")
    mask = _mask(im)
    box = mask.point(lambda v: 255 if v > 8 else 0).getbbox()
    if box is None:
        return None
    if style == "colour":
        base = im.copy()
        base.putalpha(mask if im.getchannel("A").getextrema()[0] < 250 else Image.new("L", im.size, 255))
    else:
        base = Image.new("RGBA", im.size, INK + (255,))
        base.putalpha(mask)
    base = base.crop(box)
    sc = size / max(base.size)
    base = base.resize((max(1, round(base.width * sc)), max(1, round(base.height * sc))), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(base, ((size - base.width) // 2, (size - base.height) // 2))
    return out


def installed_path(conf, root=""):
    """The file `conf` points to (under `root`), or None when no logo of your own is chosen or it is not there."""
    v = (conf or {}).get("LOGO_FILE", "")
    if v != LOGO_PATH:
        return None
    p = Path(root) / v.lstrip("/") if root else Path(v)
    return p if p.is_file() else None
