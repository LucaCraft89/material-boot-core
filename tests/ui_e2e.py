"""The editor in a real browser (Playwright + Chrome/Chromium), end to end: every page, the live preview, drag and drop, per-entry edits, one colour, presets,
Apply (through the real privileged helper in a scratch root, with a fake `material-boot`), a failing Apply, Ventoy, the update page, the responsive
layout, dark and light, and the browser-side security. Saves screenshots to build/ui-shots/.
usage: python3 tests/ui_e2e.py (as a normal user: the helper ignores its test environment as root)      Needs: pip install playwright, a Chrome or Chromium (GUI_BROWSER=/path overrides), the shared data (built here), a checkout of material-grub (MATERIAL_GRUB_SRC) for the entry preview and Ventoy, Pillow."""

import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "build/ui-shots"
GRUB_SRC = Path(os.environ.get("MATERIAL_GRUB_SRC") or ROOT.parent / "material-grub")
ENTRIES = [
    {
        "class": "mg_aaaaaaaa01",
        "key": "fedora",
        "kind": "kernel",
        "level": "top",
        "title": "Fedora Linux (7.3.3-200.fc44.x86_64) 44",
        "kver": "7.3.3-200.fc44.x86_64",
    },
    {
        "class": "mg_aaaaaaaa02",
        "key": "fedora",
        "kind": "advanced",
        "level": "top",
        "title": "Advanced options for Fedora Linux",
    },
    {
        "class": "mg_aaaaaaaa03",
        "key": "windows11",
        "kind": "plain",
        "level": "top",
        "title": "Windows Boot Manager (on /dev/nvme0n1p1)",
    },
    {"class": "mg_aaaaaaaa04", "key": "arch", "kind": "plain", "level": "top", "title": "Arch Linux"},
    {
        "class": "mg_aaaaaaaa05",
        "key": "ubuntu",
        "kind": "plain",
        "level": "top",
        "title": "Ubuntu 24.04.1 LTS (on /dev/sda5)",
    },
    {"class": "mg_aaaaaaaa06", "key": "firmware", "kind": "plain", "level": "top", "title": "UEFI Firmware Settings"},
    {"class": "mg_aaaaaaaa07", "key": "reboot", "kind": "plain", "level": "top", "title": "Restart"},
    {"class": "mg_aaaaaaaa08", "key": "shutdown", "kind": "plain", "level": "top", "title": "Shut down"},
]


def find_browser():
    for c in (
        os.environ.get("GUI_BROWSER"),
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium-browser",
        "/usr/bin/chromium",
    ):
        if c and os.path.exists(c):
            return c
    sys.exit("no Chrome or Chromium found (set GUI_BROWSER=/path/to/chrome)")


def main():
    import subprocess

    from playwright.sync_api import expect, sync_playwright

    tmp = Path(tempfile.mkdtemp())
    data = tmp / "data"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_data.py"), "--out", str(data)], check=True, capture_output=True
    )
    if not (GRUB_SRC / "install/bin/cmd_scenes.py").is_file():
        sys.exit("a checkout of material-grub is needed (MATERIAL_GRUB_SRC=/path): the entry preview is its")
    (tmp / "state").mkdir()
    (tmp / "state/entries.json").write_text(json.dumps(ENTRIES))
    (tmp / "state/menu.json").write_text(json.dumps([{"level": "top", "items": [e["class"] for e in ENTRIES]}]))
    (tmp / "mg.conf").write_text("STYLE=rail\n")
    fake = tmp / "apply.sh"
    fake.write_text(
        "#!/bin/sh\necho 'Generating grub configuration file ...'\nsleep ${FAKE_APPLY_SLEEP:-3}\necho done\nexit ${FAKE_APPLY_RC:-0}\n"
    )
    fake.chmod(0o755)
    stick = tmp / "stick"
    (stick / "ventoy").mkdir(parents=True)
    (stick / "ISO").mkdir()
    for n in ("Fedora-Workstation-44.iso", "ubuntu-24.04.iso"):
        (stick / "ISO" / n).write_bytes(b"")
    # a stand-in for the optional Plymouth part: a manifest and an entry whose `preview` draws a flat picture of the size it is asked for
    (tmp / "plugins").mkdir()
    (tmp / "plugins/plymouth.json").write_text(
        json.dumps(
            {
                "manifest": 2,
                "name": "plymouth",
                "title": "Plymouth boot splash",
                "version": "0.9.9",
                "core_api": 2,
                "entry": str(tmp / "plymouth_entry.py"),
                "summary": "test double",
            }
        )
    )
    (tmp / "plugins/grub.json").write_text(
        json.dumps(
            {
                "manifest": 2,
                "name": "grub",
                "title": "GRUB",
                "version": "0.9.9",
                "core_api": 2,
                "entry": str(tmp / "g.py"),
            }
        )
    )
    (tmp / "g.py").write_text("def main(argv, core):\n    return 0\n")
    (tmp / "plymouth_entry.py").write_text(
        "from PIL import Image\n"
        "def main(argv, core):\n"
        "    if argv[0] != 'preview':\n        return 2\n"
        "    w, h = (int(v) for v in argv[argv.index('--size') + 1].split('x'))\n"
        "    if '--geometry' in argv:\n"
        "        import json\n"
        "        open(argv[argv.index('--geometry') + 1], 'w').write(json.dumps({'ring': 1, 'rx': w/2, 'ry': h/2, 'ra': 100, 'rb': 100, 'rc': 100, 'L': 628.3, 'lam': 31.4, 'amp': 6, 'stroke': 10, 'gap': 16, 'step': 5, 'tstep': 10, 'bx': 0, 'by': 0, 'mode': 'progress', 'every': 1, 'wave': '#6750a4', 'track': '#e8def8', 'W': w, 'H': h, 'speed': 1.1, 'period': 2.4}))\n"
        "    Image.new('RGB', (w, h), (30, 60, 90)).save(argv[2])\n"
        "    return 0\n"
    )
    os.environ.update(
        {
            "MATERIAL_PLUGIN_PATH": str(tmp / "plugins"),
            "MATERIAL_DATA": str(data),
            "MATERIAL_GRUB_MODULES": str(GRUB_SRC / "install/bin"),
            "PYTHONPATH": str(ROOT),
            "MATERIAL_STATE_DIR": str(tmp / "state"),
            "MATERIAL_CONF": str(tmp / "mg.conf"),
            "MATERIAL_OVERRIDES": str(tmp / "root/etc/material-grub/overrides.json"),
            "XDG_CONFIG_HOME": str(tmp / "cfg"),
            "XDG_CACHE_HOME": str(tmp / "cache"),
            "MG_HELPER_ROOT": str(tmp / "root"),
            "MG_HELPER_APPLY": str(fake),
            "MG_GUI_HELPER": json.dumps([sys.executable, "-m", "material_boot.ui.helper"]),
            "MG_BGRT_IMAGE": "/nonexistent/bgrt",  # no firmware logo: the preview shows the penguin
        }
    )
    sys.path.insert(0, str(ROOT))
    from material_boot.ui import server as mgserver

    srv = mgserver.make_server(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app = srv.app
    base = f"http://127.0.0.1:{app.port}"
    url = f"{base}/?t={app.token}"
    shutil.rmtree(SHOTS, ignore_errors=True)
    SHOTS.mkdir(parents=True)
    problems = []

    def shot(page, name):
        page.wait_for_timeout(600)  # the preview cross-fade and the page animations
        page.screenshot(path=str(SHOTS / f"{name}.png"))

    def preview_ready(page):
        try:
            _preview_ready(page)
        except Exception:
            page.screenshot(path=str(SHOTS / "99-failure.png"))
            raise

    def _preview_ready(page):
        page.wait_for_function(
            "() => { const f = document.getElementById('frame'); return f && !f.classList.contains('loading') && [...f.querySelectorAll('img')].some(i => i.style.opacity === '1'); }",
            timeout=30000,
        )

    def check(cond, msg):
        if not cond:
            problems.append(msg)
            print("FAIL:", msg)

    def open_stick(pg):
        pg.get_by_role("button", name="Ventoy").first.click()
        pg.get_by_label("Mount point of the stick").fill(str(stick))
        pg.get_by_role("button", name="Open", exact=True).click()
        expect(pg.locator(".entry", has_text="Fedora-Workstation-44.iso")).to_be_visible()

    def scheme_btn(pg, name):
        return pg.locator(".field", has_text="Colour scheme").get_by_role("button", name=name, exact=True)

    def pv_src(pg):
        return pg.evaluate("document.getElementById('vt-pv')?.src || ''")

    def pv_settled(pg, old=None):
        """The stick's preview picture is loaded (and, with `old`, is a new picture)."""
        pg.wait_for_function(
            "(old) => { const i = document.getElementById('vt-pv'); return i && i.complete && i.naturalWidth > 0 && i.src && i.src !== old; }",
            arg=old or "",
            timeout=90000,
        )
        pg.wait_for_function("() => !document.getElementById('vt-frame').classList.contains('loading')", timeout=90000)
        pg.wait_for_timeout(700)  # the frame's fade

    def pv_extrema(pg):
        """(darkest, brightest) grey level in the column where the rows of the list are drawn: dark text on light rows, or light text on dark rows."""
        import io

        from PIL import Image

        im = Image.open(io.BytesIO(pg.locator("#vt-pv").screenshot())).convert("L")
        w, hh = im.size
        return im.crop((w // 2, hh // 6, w - 10, hh - hh // 6)).getextrema()

    def pv_mean(pg):
        """Mean grey level of the whole preview picture (the scene as well as the rows): a light scheme is far brighter than a dark one."""
        import io

        from PIL import Image, ImageStat

        return ImageStat.Stat(Image.open(io.BytesIO(pg.locator("#vt-pv").screenshot())).convert("L")).mean[0]

    def theme_state(pg):
        return pg.evaluate(
            """() => { const b = document.getElementById('ui-theme'); const d = b.querySelector('svg path').getAttribute('d');
              const c = getComputedStyle(document.body).backgroundColor.match(/\\d+/g).map(Number);
              return {label: b.textContent.trim(), icon: d.startsWith('M12 7a5 5') ? 'sun' : d.startsWith('M12 3a9') ? 'moon' : d,
                aria: b.getAttribute('aria-label'), pressed: b.getAttribute('aria-pressed'), attr: document.documentElement.dataset.theme || null,
                lum: (c[0] * 299 + c[1] * 587 + c[2] * 114) / 1000}; }"""
        )

    def expect_theme(pg, want, what):
        """want = 'dark' or 'light': the INTERFACE is that theme, and the button offers the other one (dark interface -> Light + sun)."""
        for _ in range(20):  # a change of the system theme reaches the page as an event: give it a moment
            st = theme_state(pg)
            if (st["lum"] < 100) == (want == "dark") and st["label"] == ("Light" if want == "dark" else "Dark"):
                break
            pg.wait_for_timeout(100)
        nxt = "light" if want == "dark" else "dark"
        ok = (
            st["label"] == nxt.capitalize()
            and st["icon"] == ("sun" if want == "dark" else "moon")
            and st["aria"] == f"Switch to the {nxt} interface"
            and st["pressed"] == ("true" if want == "dark" else "false")
            and (st["lum"] < 100) == (want == "dark")
        )
        check(ok, f"theme button, {what}: wanted a {want} interface, got {st}")

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=find_browser(), headless=True, args=["--no-sandbox"])

        def new_context(**kw):
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, **kw)
            return ctx

        ctx = new_context(color_scheme="light")
        page = ctx.new_page()
        errors = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("requestfailed", lambda r: errors.append(f"request failed: {r.url} ({r.failure})"))

        def on_fail():
            try:
                page.screenshot(path=str(SHOTS / "99-failure.png"))
            except Exception:
                pass

        import atexit

        atexit.register(on_fail)
        page.goto(url)
        page.wait_for_selector(".nav")
        expect(page.locator("h1")).to_have_text("Overview")
        page.wait_for_selector(".status-row")  # the health checks ran
        shot(page, "01-overview-light")

        # --- style page and the live preview
        page.get_by_role("button", name="Style").first.click()
        expect(page.locator("h1")).to_have_text("Style")
        preview_ready(page)
        shot(page, "02-style-rail-light")
        before = page.locator("#frame img[style*='opacity: 1']").first.get_attribute("src")
        page.locator(".style-card:has(b:text-is('List'))").click()
        expect(page.locator(".chip.dirty")).to_be_visible()
        preview_ready(page)
        after = page.locator("#frame img[style*='opacity: 1']").first.get_attribute("src")
        check(before != after, "the preview did not change when the style changed")
        shot(page, "03-style-list-light")
        page.locator(".style-card:has(b:text-is('Split'))").click()
        preview_ready(page)
        shot(page, "04-style-split-light")
        page.locator(".style-card:has(b:text-is('Clean'))").click()
        preview_ready(page)
        shot(page, "05-style-clean-light")
        page.locator(".style-card:has(b:text-is('Rail'))").click()
        preview_ready(page)

        # --- a logo of your own: upload, see it, change how it is drawn, take it out
        from PIL import Image as _Im

        logo = SHOTS.parent / "e2e-logo.png"
        _im = _Im.new("RGBA", (200, 120), (0, 0, 0, 0))
        _im.paste((220, 30, 30, 255), (20, 10, 180, 110))
        _im.save(logo)
        check(page.locator("img.own-logo:visible").count() == 0, "a logo of your own is shown before any was chosen")
        before = page.locator("#frame img[style*='opacity: 1']").first.get_attribute("src")
        page.locator(".card:has(h2:text-is('Your own logo')) input[type=file]").set_input_files(str(logo))
        page.wait_for_selector("img.own-logo:visible", timeout=15000)
        preview_ready(page)
        check(
            page.locator("#frame img[style*='opacity: 1']").first.get_attribute("src") != before,
            "the preview did not take the new logo",
        )
        check(page.locator(".chip.dirty").count() == 1, "choosing a logo did not mark unsaved changes")
        shot(page, "05b-own-logo-light")
        thumb = "() => { const i = document.querySelector('img.own-logo'); if (!i || !i.complete || !i.naturalWidth) return ''; const c = document.createElement('canvas'); c.width = c.height = 8; const x = c.getContext('2d'); x.drawImage(i, 0, 0, 8, 8); return [...x.getImageData(4, 4, 1, 1).data].join(','); }"
        page.wait_for_function(thumb)
        sil = page.evaluate(thumb)
        page.get_by_role("button", name="Full colour", exact=True).click()
        page.wait_for_function(f"() => ({thumb})() && ({thumb})() !== '{sil}'", timeout=15000)
        page.get_by_role("button", name="Use the firmware's logo").click()
        check(page.locator("img.own-logo:visible").count() == 0, "the logo is still shown after taking it out")

        # --- entries: order, per-entry edit
        page.get_by_role("button", name="Entries").first.click()
        expect(page.locator("h1")).to_have_text("Entries")
        rows = page.locator(".entry")
        check(rows.count() == 8, f"expected 8 entries, got {rows.count()}")
        page.get_by_role("button", name="Windows first", exact=True).click()
        expect(page.locator(".group-head").first).to_have_text("Windows")
        check("Windows" in page.locator(".entry").first.inner_text(), "Windows first did not put Windows on top")
        page.get_by_role("button", name="Free order", exact=True).click()
        # drag the Arch row above the first row
        arch = page.locator(".entry", has_text="Arch Linux")
        arch.drag_to(page.locator(".entry").first)
        check("Arch" in page.locator(".entry").first.inner_text(), "drag and drop did not move Arch to the top")
        # keyboard: Alt+ArrowDown moves it back down one place
        page.locator(".entry").first.focus()
        page.keyboard.press("Alt+ArrowDown")
        check("Arch" not in page.locator(".entry").first.inner_text(), "Alt+ArrowDown did not move the row")
        # select Fedora and customise it
        page.locator(".entry", has_text="Fedora").first.click()
        name = page.locator("#editor input[type=text]").first
        name.fill("Work laptop")
        name.press("Tab")
        check(
            "Work laptop" in page.locator(".entry").first.inner_text()
            or "Work laptop" in page.locator(".entries").inner_text(),
            "the new name is not shown in the list",
        )
        page.locator("#editor .swatch").nth(5).click()  # a colour
        preview_ready(page)
        shot(page, "06-entries-light")
        page.locator("#editor .switch", has_text="Hide this entry").locator(
            "input"
        ).click()  # the real checkbox covers the label
        check("hidden" in page.locator(".entries").inner_text(), "the hidden entry is not marked")
        page.locator("#editor .switch", has_text="Hide this entry").locator("input").click()  # show it again

        # --- colours: one colour for everything
        page.get_by_role("button", name="Colours").first.click()
        page.get_by_role("button", name="One colour for everything", exact=True).click()
        page.get_by_role("button", name="Lavender", exact=True).click()
        page.wait_for_selector(".palette-strip div")
        preview_ready(page)
        shot(page, "07-colours-light")

        # --- presets
        page.get_by_role("button", name="Presets").first.click()
        page.get_by_label("Preset name").fill("E2E look")
        page.get_by_role("button", name="Save preset", exact=True).click()
        expect(page.locator(".card.high h3", has_text="E2E look")).to_be_visible()
        shot(page, "08-presets-light")

        # --- the boot splash page (it exists only because the Plymouth part is installed)
        page.get_by_role("button", name="Boot splash").first.click()
        shots_ready = "() => { const i = [...document.querySelectorAll('.ply-shot img')]; return i.length === 3 && i.every((x) => x.complete && x.naturalWidth > 0); }"
        page.wait_for_function(shots_ready, timeout=30000)
        check(page.locator(".ply-shot img").count() == 3, "the boot splash page does not show its three previews")
        page.get_by_role("button", name="Calm", exact=True).click()
        page.wait_for_function(shots_ready, timeout=30000)
        check(page.locator(".chip.dirty").count() == 1, "changing the motion did not mark unsaved changes")
        # the boot preview's indicator moves: drawn in the browser over a still, so two moments differ; only the boot picture has one
        check(page.locator(".ply-shot canvas.ply-ind").count() == 1, "the boot preview has no moving indicator over it")
        snap = "() => document.querySelector('.ply-shot canvas.ply-ind').toDataURL()"
        a = page.evaluate(snap)
        page.wait_for_timeout(700)
        check(page.evaluate(snap) != a, "the boot preview's indicator does not move")
        check(any(c != "A" for c in a[40:400]) and len(a) > 1500, "the boot preview's indicator draws nothing")
        shot(page, "08b-boot-splash-light")

        # --- apply: a slow fake apply so the progress dialog can be captured
        os.environ["FAKE_APPLY_SLEEP"] = "4"
        page.get_by_role("button", name="Apply", exact=True).click()
        expect(page.locator("dialog[open] .sheet")).to_be_visible()
        page.wait_for_timeout(1200)
        check(page.locator("dialog[open] .part").count() == 2, "the apply dialog does not show the two parts")
        check(page.locator("dialog[open] .part svg.ring path").count() >= 4, "a part has no ring")
        shot(page, "09-apply-progress-light")
        page.locator("dialog .switch", has_text="Verbose log").locator("input").click()
        page.wait_for_timeout(300)
        shot(page, "10-apply-verbose-light")
        expect(page.locator("dialog[open] .steps")).to_contain_text("Your changes are applied", timeout=60000)
        check(
            page.locator("dialog[open] .part[data-state=done]").count() == 2,
            "the parts are not marked done when the apply ends",
        )
        shot(page, "11-apply-done-light")
        page.get_by_role("button", name="Close", exact=True).click()
        root = tmp / "root"
        conf = (root / "etc/material-grub.conf").read_text()
        check("STYLE=rail" in conf, "the conf was not written by the helper: " + conf)
        check("PLYMOUTH_MOTION=calm" in conf, "the boot splash setting was not written by the helper: " + conf)
        ov = json.loads((root / "etc/material-grub/overrides.json").read_text())
        check(ov["seed"] == {"mode": "single", "color": "#7E57C2"}, f"seed not saved: {ov['seed']}")
        check(any(r.get("name") == "Work laptop" for r in ov["entries"]), "the entry name was not saved")
        check(len(ov["order"]) > 0, "the new order was not saved")
        expect(page.locator(".chip.dirty")).to_have_count(0)

        # --- a failing apply is reported and rolled back
        before = (root / "etc/material-grub/overrides.json").read_text()
        os.environ["FAKE_APPLY_RC"] = "3"
        os.environ["FAKE_APPLY_SLEEP"] = "1"
        page.get_by_role("button", name="Colours").first.click()
        page.get_by_role("button", name="A colour per entry", exact=True).click()
        page.get_by_role("button", name="Apply", exact=True).click()
        expect(page.locator("dialog[open] .steps")).to_contain_text("previous settings are back", timeout=60000)
        shot(page, "12-apply-failed-light")
        page.get_by_role("button", name="Close", exact=True).click()
        del os.environ["FAKE_APPLY_RC"]
        check(
            (root / "etc/material-grub/overrides.json").read_text() == before,
            "a failed apply did not restore the previous overrides",
        )

        # --- ventoy
        page.get_by_role("button", name="Ventoy").first.click()
        page.get_by_label("Mount point of the stick").fill(str(stick))
        page.get_by_role("button", name="Open", exact=True).click()
        expect(page.locator(".entry", has_text="Fedora-Workstation-44.iso")).to_be_visible()
        page.locator(".entry", has_text="Fedora-Workstation-44.iso").click()
        vname = page.locator("section.card.high input[type=text]").first
        vname.fill("Work laptop ISO")
        vname.press("Tab")
        shot(page, "13-ventoy-light")
        # a path that cannot be opened says why in plain words and leaves the open stick alone; Enter opens a typed path
        mount = page.get_by_label("Mount point of the stick")
        mount.fill(str(stick / "nothing"))
        mount.press("Enter")
        expect(page.locator(".toast", has_text="there is no folder")).to_be_visible()
        expect(page.get_by_role("heading", name="Look on the stick")).to_be_visible()
        # a stick that has no style of its own is drawn as the full-screen picker (what the tool does), and the page says so
        expect(page.get_by_role("button", name="Full screen", exact=True)).to_have_attribute("aria-pressed", "true")
        # one colour: the swatches and a colour of your own
        page.get_by_role("button", name="One colour", exact=True).click()
        page.locator(".card:has(h2:text-is('Look on the stick')) input[aria-label='Colour as #RRGGBB']").fill("#12ab3c")
        expect(page.get_by_text("unsaved changes", exact=True)).to_be_visible()
        page.get_by_role("button", name="A colour per distro", exact=True).click()
        # a preview that fails says so in the frame (not only in a toast that goes away) and is not asked for again until the draft changes
        asked = []
        page.on("request", lambda r: asked.append(r.url) if "/api/ventoy/preview" in r.url else None)
        page.route(
            "**/api/ventoy/preview",
            lambda r: r.fulfill(status=500, content_type="application/json", body=json.dumps({"error": "boom"})),
        )
        page.get_by_role("button", name="Snapshot", exact=True).click()
        expect(page.locator("#vt-msg")).to_contain_text(
            "could not be drawn: boom", timeout=90000
        )  # a drawing already under way finishes first
        n = len(asked)
        page.locator(".entry", has_text="Fedora-Workstation-44.iso").click()  # a re-render that changes nothing
        page.wait_for_timeout(800)
        check(len(asked) == n, f"a failing preview was asked for again by a re-render ({len(asked) - n} requests)")
        page.unroute("**/api/ventoy/preview")
        page.get_by_role("button", name="Dynamic", exact=True).click()
        # a choice shows at once (it used to show on the next page update), and the screen size is a choice of the page, Automatic first
        page.get_by_role("button", name="Full screen", exact=True).click()
        expect(page.get_by_role("button", name="Full screen", exact=True)).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_role("button", name="List", exact=True)).to_have_attribute("aria-pressed", "false")
        size = page.get_by_label("Screen size of the theme")
        expect(size).to_have_value("auto")
        size.select_option("1920x1080")
        expect(size).to_have_value("1920x1080")
        expect(page.get_by_text("unsaved changes", exact=True)).to_be_visible()
        size.select_option("auto")
        page.get_by_role("button", name="List", exact=True).click()
        expect(page.get_by_role("button", name="List", exact=True)).to_have_attribute("aria-pressed", "true")
        if os.environ.get("MATERIAL_GRUB_PKG"):  # the preview and the apply need GRUB's built package (res/, scenes/)
            ready = (
                "() => { const i = document.getElementById('vt-pv'); return i && i.complete && i.naturalWidth > 0; }"
            )
            page.wait_for_function(ready, timeout=60000)
            before = page.evaluate("document.getElementById('vt-pv').src")
            page.locator(".card:has(h2:text-is('Your own logo')) input[type=file]").set_input_files(
                str(SHOTS.parent / "e2e-logo.png")
            )
            page.wait_for_selector("img.own-logo:visible", timeout=15000)
            page.wait_for_function(
                f"() => {{ const i = document.getElementById('vt-pv'); return i && i.complete && i.naturalWidth > 0 && i.src !== '{before}'; }}",
                timeout=60000,
            )
            shot(page, "13b-ventoy-preview-own-logo-light")
            page.get_by_role("button", name="Use the firmware's logo").click()
        os.environ["FAKE_APPLY_SLEEP"] = "0"
        if os.environ.get("MATERIAL_GRUB_PKG"):  # drawing the stick needs GRUB's built package (res/, scenes/)
            page.get_by_role("button", name="Write to the stick", exact=True).click()
            expect(page.locator("dialog[open] .steps")).to_contain_text("The stick is themed", timeout=120000)
            page.get_by_role("button", name="Close", exact=True).click()
            vj = json.loads((stick / "ventoy/ventoy.json").read_text())
            check(
                any(a["alias"] == "Work laptop ISO" for a in vj.get("menu_alias", [])),
                "the Ventoy alias was not written",
            )

        # --- the stick's colour scheme: a real choice, drawn by the real tool, written to the stick and restored when it is opened again
        has_pkg = bool(os.environ.get("MATERIAL_GRUB_PKG"))
        built = (
            (Path(os.environ["MATERIAL_GRUB_PKG"]) / "scheme.txt").read_text().strip() if has_pkg else "dark"
        ) or "dark"
        other = "light" if built == "dark" else "dark"
        for sch in ("dark", "light"):
            expect(scheme_btn(page, sch.capitalize())).to_be_enabled()
            check(
                scheme_btn(page, sch.capitalize()).get_attribute("aria-disabled") is None,
                f"the {sch} scheme is offered as disabled",
            )
        check(page.get_by_text("Rebuild it with --scheme").count() == 0, "the page still says to rebuild for a scheme")
        expect(scheme_btn(page, built.capitalize())).to_have_attribute(
            "aria-pressed", "true"
        )  # no SCHEME on the stick: the built one
        sw_before = page.evaluate("getComputedStyle(document.querySelector('.swatch[aria-label]')).backgroundColor")
        if has_pkg:
            pv_settled(page)
            was, old = pv_mean(page), pv_src(page)
        scheme_btn(page, other.capitalize()).click()
        expect(scheme_btn(page, other.capitalize())).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_text("unsaved changes", exact=True)).to_be_visible()
        if page.locator(".swatch[aria-label]").count():
            sw_after = page.evaluate("getComputedStyle(document.querySelector('.swatch[aria-label]')).backgroundColor")
            check(sw_before != sw_after, "the colour swatches did not follow the scheme")
        if has_pkg:
            pv_settled(page, old)
            now = pv_mean(page)
            check(
                (now > was + 40) if other == "light" else (now < was - 40),
                f"the preview did not change brightness with the scheme ({built} {was:.0f} -> {other} {now:.0f})",
            )
            shot(page, f"13c-ventoy-scheme-{other}")
            page.get_by_role("button", name="Write to the stick", exact=True).click()
            expect(page.locator("dialog[open] .steps")).to_contain_text("The stick is themed", timeout=180000)
            page.get_by_role("button", name="Close", exact=True).click()
            check(
                f"SCHEME={other}" in (stick / "ventoy/material-grub.conf").read_text().splitlines(),
                f"SCHEME={other} was not written to the stick",
            )
        fresh = ctx.new_page()  # a reload of the page: the stick is opened again and keeps its own choice
        fresh.goto(url)
        fresh.wait_for_selector("#ui-theme")
        open_stick(fresh)
        expect(scheme_btn(fresh, (other if has_pkg else built).capitalize())).to_have_attribute("aria-pressed", "true")
        check(fresh.get_by_text("unsaved changes", exact=True).count() == 0, "opening the stick shows unsaved changes")
        fresh.close()

        # --- update page (the GitHub answer is faked)
        page.route(
            "**/api/update/check",
            lambda r: r.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "current": "0.7.0",
                        "latest": "9.9.9",
                        "newer": True,
                        "url": "https://example.invalid/r",
                        "notes": "",
                    }
                ),
            ),
        )
        page.get_by_role("button", name="Update").first.click()
        page.get_by_role("button", name="Check for updates", exact=True).click()
        expect(page.get_by_text("v9.9.9 is available")).to_be_visible()
        shot(page, "14-update-light")

        # --- logs page
        page.get_by_role("button", name="Logs").first.click()
        expect(page.locator("#layout .logbox")).to_be_visible()

        # Chrome reports the finished streaming fetch of a job's event stream as aborted: not an error of the page
        errors = [e for e in errors if not ("/events" in e and "ERR_ABORTED" in e)]
        # the two the Ventoy page above asked for: a path that is no stick (400) and a preview that was made to fail (500); Chrome logs each as one line
        for expected in ("status of 400 (Bad Request)", "status of 500 (Internal Server Error)"):
            hit = next((e for e in errors if expected in e), None)
            check(hit is not None, f"the expected browser error '{expected}' is missing")
            errors = [e for e in errors if e is not hit]
        check(not errors, "browser errors: " + "; ".join(errors[:5]))
        ctx.close()

        # --- the interface theme button: always the action that happens next, from the first paint, after a click, after a reload, and with the system theme
        for sysc in ("dark", "light"):
            other = "light" if sysc == "dark" else "dark"
            tctx = new_context(color_scheme=sysc)
            t = tctx.new_page()
            terr = []
            t.on("pageerror", lambda e, errs=terr: errs.append(str(e)))
            t.goto(url)
            t.wait_for_selector("#ui-theme")
            expect_theme(t, sysc, f"first load, system {sysc}")
            check(
                theme_state(t)["attr"] is None, "no explicit choice yet: the page follows the system without data-theme"
            )
            t.emulate_media(
                color_scheme=other
            )  # the system theme changes while there is no explicit choice: the button follows
            expect_theme(t, other, f"system changed to {other} (no explicit choice)")
            t.emulate_media(color_scheme=sysc)
            expect_theme(t, sysc, f"system back to {sysc}")
            t.locator("#ui-theme").click()
            expect_theme(t, other, f"after a click, system {sysc}")
            shot(t, f"15-theme-{sysc}-system-clicked")
            t.reload()
            t.wait_for_selector("#ui-theme")
            expect_theme(t, other, f"after a reload, system {sysc}")  # remembered
            t.emulate_media(color_scheme=other)  # an explicit choice is not moved by the system any more
            t.emulate_media(color_scheme=sysc)
            expect_theme(t, other, "an explicit choice ignores the system")
            t.locator("#ui-theme").click()
            expect_theme(t, sysc, "clicked back")
            t.reload()
            t.wait_for_selector("#ui-theme")
            expect_theme(t, sysc, "reload after clicking back")
            # the preview's own Dark/Light control is not the interface theme: neither moves the other
            t.get_by_role("button", name="Entries").first.click()
            preview_ready(t)
            pv_dark = t.locator(".preview .tools .seg").nth(1).get_by_role("button", name="Dark", exact=True)
            expect(pv_dark).to_have_attribute("aria-pressed", "true" if sysc == "dark" else "false")
            t.locator(".preview .tools .seg").nth(1).get_by_role("button", name=other.capitalize(), exact=True).click()
            expect(
                t.locator(".preview .tools .seg").nth(1).get_by_role("button", name=other.capitalize(), exact=True)
            ).to_have_attribute("aria-pressed", "true")
            expect_theme(t, sysc, "the preview's scheme was changed: the interface stays")
            t.locator("#ui-theme").click()
            expect(
                t.locator(".preview .tools .seg").nth(1).get_by_role("button", name=other.capitalize(), exact=True)
            ).to_have_attribute("aria-pressed", "true")
            expect_theme(t, other, "the interface was changed: the preview's scheme stays")
            check(not terr, f"theme: browser errors: {terr[:3]}")
            tctx.close()
        # storage that throws (a private window, blocked site data): the button still works for the visit and the page loads
        bctx = new_context(color_scheme="dark")
        bctx.add_init_script(
            "for (const k of ['getItem', 'setItem']) Storage.prototype[k] = () => { throw new DOMException('blocked', 'SecurityError'); };"
        )
        b = bctx.new_page()
        berr = []
        b.on("pageerror", lambda e, errs=berr: errs.append(str(e)))
        b.goto(url)
        b.wait_for_selector("#ui-theme")
        expect_theme(b, "dark", "storage blocked, first load")
        b.locator("#ui-theme").click()
        expect_theme(b, "light", "storage blocked, after a click")
        check(not berr, f"theme with blocked storage: browser errors: {berr[:3]}")
        bctx.close()

        # --- the Ventoy page in both interface themes, on a desktop and a phone, with both schemes (screenshots to look at)
        for ui_theme in ("dark", "light"):
            for kind, vp in (("desktop", {"width": 1440, "height": 900}), ("phone", {"width": 390, "height": 844})):
                vctx = browser.new_context(
                    viewport=vp, device_scale_factor=1 if kind == "desktop" else 2, color_scheme=ui_theme
                )
                v = vctx.new_page()
                v.goto(url)
                v.wait_for_selector("#ui-theme")
                open_stick(v)
                for sch in ("dark", "light"):
                    old = pv_src(v)
                    if scheme_btn(v, sch.capitalize()).get_attribute("aria-pressed") != "true":
                        scheme_btn(v, sch.capitalize()).click()
                    elif old:
                        old = ""  # already this scheme: the picture on the page is the one to wait for
                    if os.environ.get("MATERIAL_GRUB_PKG"):
                        pv_settled(v, old)
                    scheme_btn(v, sch.capitalize()).scroll_into_view_if_needed()
                    shot(v, f"16-ventoy-{ui_theme}-ui-{sch}-scheme-{kind}")
                    wide = v.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
                    check(not wide, f"the Ventoy page scrolls sideways ({ui_theme} interface, {kind}, {sch} scheme)")
                    if (
                        kind == "desktop"
                    ):  # the colour grid in this scheme: the swatches are the accents the stick will show
                        old = pv_src(v)
                        v.get_by_role("button", name="One colour", exact=True).click()
                        if os.environ.get("MATERIAL_GRUB_PKG"):
                            pv_settled(v, old)
                            v.wait_for_function(
                                "() => !document.getElementById('vt-frame').classList.contains('loading')"
                            )
                        v.locator(".swatches").first.scroll_into_view_if_needed()
                        shot(v, f"17-ventoy-swatches-{ui_theme}-ui-{sch}-scheme")
                        old = pv_src(v)
                        v.get_by_role("button", name="A colour per distro", exact=True).click()
                        if os.environ.get("MATERIAL_GRUB_PKG"):
                            pv_settled(v, old)
                vctx.close()

        # --- dark interface
        dctx = new_context(color_scheme="dark")
        d = dctx.new_page()
        derr = []
        d.on("console", lambda m: derr.append(m.text) if m.type == "error" else None)
        d.goto(url)
        d.wait_for_selector(".nav")
        d.wait_for_selector(".status-row")
        shot(d, "20-overview-dark")
        d.get_by_role("button", name="Entries").first.click()
        preview_ready(d)
        shot(d, "21-entries-dark")
        d.get_by_role("button", name="Colours").first.click()
        d.get_by_role("button", name="One colour for everything", exact=True).click()
        d.get_by_role("button", name="Tangerine", exact=True).click()
        preview_ready(d)
        shot(d, "22-colours-dark")
        check(not derr, "dark: browser errors: " + "; ".join(derr[:5]))
        dctx.close()

        # --- phone width: the bottom bar, no sideways scroll
        mctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, color_scheme="light")
        m = mctx.new_page()
        m.goto(url)
        m.wait_for_selector(".nav")
        m.wait_for_selector(".status-row")
        shot(m, "30-phone-overview")
        m.get_by_role("button", name="Entries").first.click()
        preview_ready(m)
        shot(m, "31-phone-entries")
        wide = m.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
        if wide:
            culprits = m.evaluate(
                "[...document.querySelectorAll('main *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1).slice(0, 5).map(e => e.tagName + '.' + e.className + ' ' + Math.round(e.getBoundingClientRect().right))"
            )
            print("wider than the phone:", culprits)
            print(
                "chain:",
                m.evaluate(
                    "(() => { let e = document.querySelector('main section.card'); const o = []; while (e && e !== document.documentElement) { o.push(e.tagName + '.' + e.className + ' w=' + Math.round(e.getBoundingClientRect().width) + ' disp=' + getComputedStyle(e).display); e = e.parentElement; } return o; })()"
                ),
            )
        check(not wide, "the page scrolls sideways on a phone")
        mctx.close()

        # --- security as seen from a browser: another origin cannot read the API
        xctx = browser.new_context()
        x = xctx.new_page()
        x.goto("about:blank")
        res = x.evaluate(
            "async (u) => { try { const r = await fetch(u + '/api/state'); return 'status ' + r.status; } catch (e) { return 'blocked'; } }",
            base,
        )
        check(res in ("blocked", "status 403"), f"a foreign page could read /api/state: {res}")
        res = x.evaluate(
            "async (u) => { try { const r = await fetch(u + '/api/apply', {method: 'POST', body: '{}'}); return 'status ' + r.status; } catch (e) { return 'blocked'; } }",
            base,
        )
        check(res in ("blocked", "status 403"), f"a foreign page could POST /api/apply: {res}")
        xctx.close()
        browser.close()

    srv.shutdown()
    app.close()
    if problems:
        sys.exit("UI E2E FAILED:\n  " + "\n  ".join(problems))
    print(f"ui e2e ok: {len(list(SHOTS.glob('*.png')))} screenshots in {SHOTS}")


if __name__ == "__main__":
    main()
