"""The editor's preview of a Ventoy stick: the screen the stick will show for one image, drawn from the unsaved draft by the real Ventoy tool.

The tool writes the theme into a scratch folder (a stick that holds the images to show). What GRUB then puts on the screen is: the scene of the selected image
(`icons/<class>.png`, the class that the stick's menu_class rules give the file name), the cookie's logo (`machine-logo.png`) where theme.txt puts it, and, in
the dynamic mode, the rows and the file name that GRUB draws itself from the names of the files (one pill per image, the selected one lit). This module lays those
three things over each other the way GRUB does, with the tool's own geometry (row_geom, pill_geom), so the picture is the stick's.
"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

KIND_CLASS = {  # the class Ventoy gives an image by its kind when no menu_class rule matches (the tool draws one scene for each)
    ".iso": "vtoyiso",
    ".wim": "vtoywim",
    ".img": "vtoyimg",
    ".vhd": "vtoyvhd",
    ".vhdx": "vtoyvhd",
    ".vtoy": "vtoyvtoy",
}


def pill(theme, prefix, w, ih):
    """A pill assembled from the 9 slices of the pixmap style `prefix_*.png`, as GRUB does with item_pixmap_style: an item rectangle of w x ih grows by the edge
    slices (so its height is ih + two slices, whatever height the theme asked for)."""
    p = {
        k: Image.open(theme / f"{prefix}_{k}.png").convert("RGBA")
        for k in ("nw", "n", "ne", "w", "c", "e", "sw", "s", "se")
    }
    cs = p["nw"].width
    h = ih + 2 * cs
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(p["nw"], (0, 0))
    out.paste(p["ne"], (w - cs, 0))
    out.paste(p["sw"], (0, h - cs))
    out.paste(p["se"], (w - cs, h - cs))
    out.paste(p["n"].resize((w - 2 * cs, cs)), (cs, 0))
    out.paste(p["s"].resize((w - 2 * cs, cs)), (cs, h - cs))
    out.paste(p["w"].resize((cs, h - 2 * cs)), (0, cs))
    out.paste(p["e"].resize((cs, h - 2 * cs)), (w - cs, cs))
    out.paste(p["c"].resize((w - 2 * cs, h - 2 * cs)), (cs, cs))
    return out


def text_in(im, xy, box_w, text, font, color):
    """`text` at xy (left, vertical middle), clipped to box_w wide as GRUB clips a row's text."""
    h = font.size * 3
    layer = Image.new("RGBA", (box_w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((0, h // 2), text, font=font, fill=color, anchor="lm")
    im.alpha_composite(layer, (xy[0], xy[1] - h // 2))


def draw_rows(im, theme, cv, names, sel, light, R):
    """The list GRUB draws in the dynamic list style: a pill per image from the first row on (scrolled so the lit one is in view), the name in each."""
    W, H = im.size
    x0, y0, w, h, pitch, n = cv.row_geom(W, H)
    q = lambda v: round(v * H / 1080)  # noqa: E731
    ink, lit = ((27, 27, 31), (0, 0, 0)) if light else ((230, 225, 229), (255, 255, 255))
    font = R.text_font("Ag", q(26), 420, 100)
    first = max(0, sel - n + 1)
    for j, name in enumerate(names[first : first + n]):
        y = y0 + j * pitch
        on = first + j == sel
        im.alpha_composite(pill(theme, "mgsel" if on else "mgrow", w, h - 2 * (h // 2 - 1)), (x0, y))
        text_in(
            im,
            (x0 + q(30), y + h // 2),
            w - q(60),
            name,
            R.text_font(name, q(26), 420, 100) or font,
            (*(lit if on else ink), 255),
        )


def draw_filename(im, theme, cv, name, light, R):
    """The full-screen style: the file name in a pill under the title (GRUB draws it through the hole of the scene)."""
    W, H = im.size
    left, top, w, h, tx = cv.pill_geom(W, H)
    q = lambda v: round(v * H / 1080)  # noqa: E731
    im.alpha_composite(pill(theme, "mgrow", w, h - 2 * (h // 2 - 1)), (left, top))
    ink = (27, 27, 31, 255) if light else (230, 225, 229, 255)
    text_in(im, (tx, top + h // 2), left + w - tx - q(28), name, R.text_font(name, q(26), 420, 100), ink)


def render(
    *, stick, rel, names, draft, conf, res, gpkg, cv, mgrub, mgoverrides, core_pkg, scenes_mod, tool, env, cache=None
):
    """The picture (PIL RGBA, `res` sized) of the scene for `rel`. `names` are the stick's image paths (the list on the screen). `cache` is a dict that keeps the
    last scratch theme: the dynamic mode draws every distro (a few seconds), and choosing another image changes nothing in it. Raises RuntimeError with a readable message."""
    mode = conf.get("MODE", "dynamic")
    style = "list" if conf.get("STYLE", "list") in ("list", "split") else "full"
    shown = [rel] + [n for n in names if n != rel][:11]
    shown.sort(key=lambda n: names.index(n) if n in names else -1)
    key = json.dumps(
        [conf, draft["overrides"], res, str(gpkg), mode, shown if mode == "snapshot" else None]
        + [[str(p), p.stat().st_mtime_ns] for p in (stick / "ventoy/material-grub-logo.png",) if p.is_file()]
        + sorted(
            f"{p.name}:{p.stat().st_mtime_ns}" for p in (stick / "ventoy/material-grub-icons").glob("*") if p.is_file()
        ),
        sort_keys=True,
    )
    if cache is not None and cache.get("key") == key and Path(cache["dir"].name).is_dir():
        sc, td = Path(cache["dir"].name), cache["dir"]
    else:
        td = tempfile.TemporaryDirectory(prefix="mg-ventoy-preview-")
        sc = Path(td.name)
        (sc / "ventoy").mkdir()
        for n in shown:
            (sc / n).parent.mkdir(parents=True, exist_ok=True)
            (sc / n).write_bytes(b"")
        mgrub.write_conf(sc / "ventoy/material-grub.conf", {**{k: str(v) for k, v in conf.items()}, "MODE": mode})
        mgoverrides.save(draft["overrides"], sc / "ventoy/material-grub-overrides.json")
        for what in ("ventoy/material-grub-icons", "ventoy/material-grub-logo.png"):
            src = stick / what
            if src.is_dir():
                shutil.copytree(src, sc / what)
            elif src.is_file():
                shutil.copy(src, sc / what)
        r = subprocess.run(
            [sys.executable, str(tool), str(sc), "--res", res, *(["--pkg", str(gpkg)] if gpkg else [])],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=180,
            env=env,
        )
        if r.returncode != 0:
            td.cleanup()
            raise RuntimeError(
                "the Ventoy tool could not draw the preview: "
                + (" ".join((r.stdout + r.stderr).split())[-300:] or f"exit status {r.returncode}")
            )
        if cache is not None:
            old = cache.get("dir")
            cache.update(key=key, dir=td)
            if old is not None:
                old.cleanup()
    theme = sc / "ventoy/themes" / ("material_" + res)
    scene = None
    try:
        rules = json.loads((sc / "ventoy/ventoy.json").read_text()).get("menu_class", [])
        cls = next((x["class"] for x in rules if x.get("key") and x["key"] in Path(rel).name), None)
        if cls and (theme / "icons" / f"{cls}.png").is_file():
            scene = theme / "icons" / f"{cls}.png"
    except (OSError, ValueError):
        pass
    if (
        scene is None
    ):  # no rule names this file (an image the catalogue does not know, in the dynamic mode): Ventoy shows the class of its kind, the grey disc
        kind = KIND_CLASS.get(Path(rel).suffix.lower())
        if kind and (theme / "icons" / f"{kind}.png").is_file():
            scene = theme / "icons" / f"{kind}.png"
    if scene is None:
        raise RuntimeError("the Ventoy tool made no scene for this image")
    sw, sh = (int(v) for v in res.split("x"))
    im = Image.open(scene).convert("RGBA")
    if (
        im.size != (sw, sh)
    ):  # the theme gives the scene's menu item icon_width x icon_height = the screen, so GRUB scales the picture to the whole screen
        im = im.resize((sw, sh), Image.BICUBIC)
    # the scheme of the unsaved draft decides (the stick's SCHEME option); a draft without one keeps the scheme the package was built with
    if conf.get("SCHEME") in ("dark", "light"):
        light = conf["SCHEME"] == "light"
    else:
        light = (gpkg / "scheme.txt").is_file() and (gpkg / "scheme.txt").read_text().strip() == "light"
    if mode == "dynamic":  # the rows and the file name are drawn by GRUB at run time, from the names of the files
        R = scenes_mod.Renderer(core_pkg, 1080)
        listing = [Path(n).name for n in (names or [rel])]
        sel = max(0, [Path(n).name for n in (names or [rel])].index(Path(rel).name)) if Path(rel).name in listing else 0
        if style == "list":
            draw_rows(im, theme, cv, listing, sel, light, R)
        elif conf.get("RAW_NAME", "on") == "on":
            draw_filename(im, theme, cv, Path(rel).name, light, R)
    text = (theme / "theme.txt").read_text() if (theme / "theme.txt").is_file() else ""
    m = re.search(
        r"# mg:begin logo.*?left = 50%([+-]\d+).*?top = 50%([+-]\d+).*?width = (\d+).*?height = (\d+)", text, re.S
    )
    logo = theme / "machine-logo.png"
    if m and logo.is_file():  # the cookie's logo is a picture GRUB draws over the scene
        im.alpha_composite(Image.open(logo).convert("RGBA"), (im.width // 2 + int(m[1]), im.height // 2 + int(m[2])))
    return im
