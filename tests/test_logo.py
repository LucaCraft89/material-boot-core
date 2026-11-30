"""A logo of your own: what is accepted, what comes out (always a fresh PNG), how it is drawn (silhouette or colour), the settings that name it, and that a broken
file never breaks the firmware-logo path."""

import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from material_boot import conf as mgconf
from material_boot import logo, scenes


def enc(im, fmt, **kw):
    b = io.BytesIO()
    im.save(b, fmt, **kw)
    return b.getvalue()


def emblem(opaque=False):
    """A red disc with a hole on a transparent (or white) ground, 300x200."""
    im = Image.new("RGBA", (300, 200), (255, 255, 255, 255) if opaque else (0, 0, 0, 0))
    for x in range(60, 240):
        for y in range(20, 180):
            if (x - 150) ** 2 + (y - 100) ** 2 < 80**2 and (x - 150) ** 2 + (y - 100) ** 2 > 30**2:
                im.putpixel((x, y), (200, 20, 20, 255))
    return im


class Sanitize(unittest.TestCase):
    def test_png_jpeg_and_webp_come_out_as_a_small_png(self):
        big = emblem().resize((1500, 1000))
        for fmt in ("PNG", "JPEG", "WEBP"):
            src = big.convert("RGB") if fmt == "JPEG" else big
            out = Image.open(io.BytesIO(logo.sanitize(enc(src, fmt))))
            self.assertEqual((out.format, out.mode), ("PNG", "RGBA"), fmt)
            self.assertLessEqual(max(out.size), logo.MAX_SIDE, fmt)

    def test_what_is_not_a_plain_picture_is_refused(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><script>alert(1)</script></svg>'
        gif = enc(Image.new("P", (8, 8)), "GIF")
        for name, raw in (
            ("svg", svg),
            ("empty", b""),
            ("text", b"hello"),
            ("gif", gif),
            ("bmp", enc(Image.new("RGB", (8, 8)), "BMP")),
            ("truncated", enc(emblem(), "PNG")[:200]),
            ("huge file", b"\x89PNG" + b"0" * (logo.MAX_BYTES + 1)),
        ):
            with self.assertRaises(logo.LogoError, msg=name):
                logo.sanitize(raw)

    def test_too_many_pixels_is_refused(self):
        raw = enc(Image.new("L", (6000, 5000)), "PNG")  # 30 M pixels, compresses to almost nothing
        self.assertLess(len(raw), logo.MAX_BYTES)
        with self.assertRaises(logo.LogoError):
            logo.sanitize(raw)

    def test_metadata_does_not_survive(self):
        from PIL import PngImagePlugin

        info = PngImagePlugin.PngInfo()
        info.add_text("secret", "GPS 12.3,45.6")
        raw = enc(emblem(), "PNG", pnginfo=info)
        self.assertIn(b"GPS", raw)
        self.assertNotIn(b"GPS", logo.sanitize(raw))


class Render(unittest.TestCase):
    def test_silhouette_from_alpha_is_dark_and_square_and_keeps_the_hole(self):
        im = logo.render(logo.sanitize(enc(emblem(), "PNG")), 120)
        self.assertEqual(im.size, (120, 120))
        self.assertEqual(im.getpixel((60, 60))[3], 0, "the hole in the middle is empty")
        solid = [im.getpixel((x, 60)) for x in range(120) if im.getpixel((x, 60))[3] > 250]
        self.assertTrue(solid and all(p[:3] == logo.INK for p in solid), "every drawn pixel is the ink colour")

    def test_silhouette_from_an_opaque_picture_uses_the_difference_from_the_background(self):
        im = logo.render(logo.sanitize(enc(emblem(opaque=True).convert("RGB"), "PNG")), 120)
        self.assertEqual(im.getpixel((2, 2))[3], 0, "the white ground is not part of the logo")
        self.assertGreater(max(im.getpixel((x, 60))[3] for x in range(120)), 250)
        self.assertEqual(im.getpixel((60, 60))[3], 0)

    def test_colour_keeps_the_colours(self):
        im = logo.render(logo.sanitize(enc(emblem(), "PNG")), 120, "colour")
        reds = [im.getpixel((x, y)) for x in range(120) for y in range(120) if im.getpixel((x, y))[3] > 250]
        self.assertTrue(reds and all(p[0] > 150 and p[1] < 80 for p in reds))

    def test_a_blank_picture_is_none(self):
        self.assertIsNone(logo.render(logo.sanitize(enc(Image.new("RGBA", (40, 40)), "PNG")), 64))

    def test_the_logo_is_trimmed_and_centred(self):
        im = logo.render(logo.sanitize(enc(emblem(), "PNG")), 100)
        box = im.getchannel("A").getbbox()
        self.assertLessEqual(abs(box[0] - (100 - box[2])), 1)
        self.assertLessEqual(abs(box[1] - (100 - box[3])), 1)
        self.assertEqual(max(box[2] - box[0], box[3] - box[1]), 100, "it fills the square on its longer side")


class Settings(unittest.TestCase):
    def test_only_the_one_path_or_nothing_names_a_logo(self):
        self.assertTrue(mgconf._conf_ok("LOGO_FILE", ""))
        self.assertTrue(mgconf._conf_ok("LOGO_FILE", mgconf.LOGO_PATH))
        for bad in ("/etc/shadow", "../x.png", "logo.png", "/var/lib/material-boot/other.png"):
            self.assertFalse(mgconf._conf_ok("LOGO_FILE", bad), bad)
        self.assertTrue(mgconf._conf_ok("LOGO_STYLE", "colour"))
        self.assertFalse(mgconf._conf_ok("LOGO_STYLE", "neon"))

    def test_load_conf_ignores_another_path(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c"
            f.write_text("LOGO_FILE=/etc/shadow\nLOGO_STYLE=colour\n")
            c = mgconf.load_conf(f)
            self.assertEqual((c["LOGO_FILE"], c["LOGO_STYLE"]), ("", "colour"))
            f.write_text(f"LOGO_FILE={mgconf.LOGO_PATH}\n")
            self.assertEqual(mgconf.load_conf(f)["LOGO_FILE"], mgconf.LOGO_PATH)


class MachineLogo(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.p = Path(self.d.name)
        (self.p / "glyphs").mkdir()
        Image.new("RGBA", (32, 32), (0, 0, 0, 255)).save(self.p / "glyphs/tux.png")

    def tearDown(self):
        self.d.cleanup()

    def conf(self, **kw):
        return dict(mgconf.CONF_DEFAULTS, **kw)

    def test_your_logo_comes_first_and_follows_the_style(self):
        f = self.p / "logo.png"
        f.write_bytes(logo.sanitize(enc(emblem(), "PNG")))
        sil = scenes.machine_logo(self.p, 80, src="/nonexistent", conf=self.conf(LOGO_FILE=str(f)))
        col = scenes.machine_logo(self.p, 80, src="/nonexistent", conf=self.conf(LOGO_FILE=str(f), LOGO_STYLE="colour"))
        tux = scenes.machine_logo(self.p, 80, src="/nonexistent")
        self.assertNotEqual(sil.tobytes(), tux.tobytes())
        self.assertNotEqual(sil.tobytes(), col.tobytes())
        self.assertEqual(sil.getpixel((40, 40))[3], 0, "the hole of the emblem, not the penguin's body")

    def test_a_missing_or_broken_file_falls_back_to_the_firmware_path(self):
        tux = scenes.machine_logo(self.p, 80, src="/nonexistent")
        bad = self.p / "bad.png"
        bad.write_bytes(b"not a picture")
        for f in (self.p / "gone.png", bad):
            got = scenes.machine_logo(self.p, 80, src="/nonexistent", conf=self.conf(LOGO_FILE=str(f)))
            self.assertEqual(got.tobytes(), tux.tobytes(), f.name)
            self.assertIsNone(scenes.machine_logo(self.p, 80, conf=self.conf(LOGO_FILE=str(f)), custom_only=True))

    def test_without_a_conf_nothing_changes(self):
        f = self.p / "logo.png"
        f.write_bytes(logo.sanitize(enc(emblem(), "PNG")))
        self.assertEqual(
            scenes.machine_logo(self.p, 80, src="/nonexistent").tobytes(),
            scenes.machine_logo(self.p, 80, src="/nonexistent", conf=self.conf()).tobytes(),
        )


if __name__ == "__main__":
    unittest.main()
