"""The editor's server over real HTTP on 127.0.0.1: authentication, Host/Origin checks, state, preview, uploads, presets and an apply job through the
real helper (as a normal user, in a scratch root, with a fake `material-boot` command). Builds the shared data once (needs Pillow and an SVG converter). usage: python3 tests/test_ui_server.py"""

import http.client
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build_data():
    out = Path(tempfile.mkdtemp(prefix="mb-data-"))
    r = subprocess.run([sys.executable, str(ROOT / "scripts/build_data.py"), "--out", str(out)], capture_output=True)
    return out if r.returncode == 0 else None


DATA = build_data()
# the entry preview and the Ventoy pages are the GRUB part's: a checkout of it (MATERIAL_GRUB_SRC, or ../material-grub) lets those tests run
_g = Path(os.environ.get("MATERIAL_GRUB_SRC") or ROOT.parent / "material-grub") / "install/bin"
GRUB_MODS = _g if (_g / "cmd_scenes.py").is_file() else None
needs_grub = unittest.skipUnless(GRUB_MODS, "no checkout of material-grub (MATERIAL_GRUB_SRC)")
ENTRIES = [
    {
        "class": "mg_aaaaaaaaaa",
        "key": "fedora",
        "kind": "kernel",
        "level": "top",
        "title": "Fedora Linux 6.1",
        "kver": "6.1",
    },
    {"class": "mg_bbbbbbbbbb", "key": "windows11", "kind": "plain", "level": "top", "title": "Windows Boot Manager"},
]


@unittest.skipIf(os.geteuid() == 0, "the helper ignores the test environment as root, by design: run as a normal user")
@unittest.skipUnless(DATA and (DATA / "subtitles.json").is_file(), "the shared data could not be built here")
class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        (t / "state").mkdir()
        (t / "state/entries.json").write_text(json.dumps(ENTRIES))
        (t / "state/menu.json").write_text(json.dumps([{"level": "top", "items": [e["class"] for e in ENTRIES]}]))
        (t / "mg.conf").write_text("STYLE=rail\n")
        fake = t / "apply.sh"
        # logs every call; `plymouth ...` exits with FAKE_PLY_RC, everything else with FAKE_APPLY_RC
        fake.write_text(
            '#!/bin/sh\necho "$@" >> "$MG_TEST_LOG"\necho applying the menu\n'
            'if [ "$1" = plymouth ]; then exit ${FAKE_PLY_RC:-0}; fi\nexit ${FAKE_APPLY_RC:-0}\n'
        )
        fake.chmod(0o755)
        # a stand-in for the Plymouth part: a manifest and an entry whose `preview` writes a PNG that carries the conf it was given
        (t / "plugins").mkdir()
        (t / "plugins/plymouth.json").write_text(
            json.dumps(
                {
                    "manifest": 2,
                    "name": "plymouth",
                    "title": "Plymouth boot splash",
                    "version": "0.9.9",
                    "core_api": 2,
                    "entry": str(t / "plymouth_entry.py"),
                    "summary": "test double",
                }
            )
        )
        (t / "plugins/grub.json").write_text(
            json.dumps(
                {
                    "manifest": 2,
                    "name": "grub",
                    "title": "GRUB theme",
                    "version": "0.9.9",
                    "core_api": 2,
                    "entry": str(t / "grub_entry.py"),
                    "summary": "test double",
                }
            )
        )
        (t / "grub_entry.py").write_text("def main(argv, core):\n    return 0\n")
        (t / "plymouth_entry.py").write_text(
            "import sys\nfrom pathlib import Path\nfrom PIL import Image, PngImagePlugin\n"
            "def main(argv, core):\n"
            "    if argv[0] != 'preview':\n        return 2\n"
            "    screen, out = argv[1], argv[2]\n"
            "    size = argv[argv.index('--size') + 1]\n"
            "    root = Path(argv[argv.index('--root') + 1])\n"
            "    w, h = (int(v) for v in size.split('x'))\n"
            "    if '--geometry' in argv:\n"
            "        import json\n"
            "        Path(argv[argv.index('--geometry') + 1]).write_text(json.dumps({'ring': 1, 'L': 100.0, 'noind': '--no-indicator' in argv}))\n"
            "    im = Image.new('RGB', (w, h), (30, 40, 50))\n"
            "    info = PngImagePlugin.PngInfo()\n"
            "    info.add_text('conf', (root / 'etc/material-grub.conf').read_text())\n"
            "    info.add_text('screen', screen)\n"
            "    lg = root / 'var/lib/material-boot/logo.png'\n"
            "    info.add_text('logo', 'yes' if lg.is_file() and lg.stat().st_size > 50 else '')\n"
            "    info.add_text('icons', ','.join(sorted(p.name for p in (root / 'etc/material-grub/icons').iterdir())))\n"
            "    im.save(out, pnginfo=info)\n"
            "    return 0\n"
        )
        cls.env = {
            "MATERIAL_DATA": str(DATA),
            "MATERIAL_GRUB_MODULES": str(GRUB_MODS or ""),
            "MATERIAL_STATE_DIR": str(t / "state"),
            "MATERIAL_CONF": str(t / "mg.conf"),
            "MATERIAL_OVERRIDES": str(t / "root/etc/material-grub/overrides.json"),
            "XDG_CONFIG_HOME": str(t / "cfg"),
            "XDG_CACHE_HOME": str(t / "cache"),
            "MG_HELPER_ROOT": str(t / "root"),
            "MG_HELPER_APPLY": str(fake),
            "MG_TEST_LOG": str(t / "apply.log"),
            "MATERIAL_PLUGIN_PATH": str(t / "plugins"),
            "MG_GUI_HELPER": json.dumps([sys.executable, "-m", "material_boot.ui.helper"]),
            "PYTHONPATH": str(ROOT),
        }
        cls.saved = {k: os.environ.get(k) for k in cls.env}
        os.environ.update(cls.env)
        sys.path.insert(0, str(ROOT))
        from material_boot.ui import server as mgserver

        cls.mgserver = mgserver
        cls.srv = mgserver.make_server(0)
        cls.app = cls.srv.app
        cls.port = cls.app.port
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.t = t

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.app.close()
        cls.srv.server_close()
        for k, v in cls.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, auth=True, host=None, raw=False):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        h = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
        if auth:
            h.setdefault("X-MG-Token", self.app.token)
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        if data is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/json"
        c.request(method, path, data, h)
        r = c.getresponse()
        payload = r.read()
        c.close()
        return r.status, (payload if raw else (json.loads(payload) if payload[:1] in (b"{", b"[") else payload)), r

    # ------------------------------------------------------------ security
    def test_index_needs_the_token_then_a_cookie(self):
        st, body, _ = self.req("GET", "/", auth=False)
        self.assertEqual(st, 403)
        st, _, r = self.req("GET", "/?t=wrong", auth=False)
        self.assertEqual(st, 403)
        st, _, r = self.req("GET", f"/?t={self.app.token}", auth=False)
        self.assertEqual((st, r.getheader("Location")), (302, "/"))
        cookie = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        st, body, _ = self.req("GET", "/", auth=False, headers={"Cookie": f"mg={self.app.token}"})
        self.assertEqual(st, 200)
        self.assertIn(self.app.token.encode(), body)  # the page gets the token for its API calls
        self.assertNotIn(b"__MG_TOKEN__", body)

    def test_api_refuses_without_token_wrong_host_and_foreign_origin(self):
        self.assertEqual(self.req("GET", "/api/state", auth=False)[0], 403)
        self.assertEqual(self.req("GET", "/api/state", headers={"X-MG-Token": "nope"})[0], 403)
        self.assertEqual(self.req("GET", "/api/state", host="evil.example:80")[0], 403)  # DNS rebinding
        self.assertEqual(self.req("GET", "/api/state", headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.req("POST", "/api/ping", {}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.req("OPTIONS", "/api/apply", auth=False)[0], 403)  # no CORS preflight ever succeeds
        st, _, r = self.req("GET", "/api/ping", headers={"Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(st, 200)
        self.assertNotIn("Access-Control-Allow-Origin", dict(r.getheaders()))

    def test_cookie_alone_cannot_change_things(self):
        st, _, _ = self.req("POST", "/api/ping", {}, auth=False, headers={"Cookie": f"mg={self.app.token}"})
        self.assertEqual(st, 403)  # a cross-site form post would carry the cookie but not the header

    def test_static_files_are_confined(self):
        for p in ("/../mgserver.py", "/%2e%2e/mgserver.py", "/fonts/../../x", "/fonts/other.ttf"):
            self.assertIn(self.req("GET", p)[0], (403, 404, 400), p)
        st, body, r = self.req("GET", "/fonts/GoogleSansFlex-VF.ttf", raw=True)
        self.assertEqual((st, r.getheader("Content-Type")), (200, "font/ttf"))
        self.assertIn("script-src 'self'", r.getheader("Content-Security-Policy"))

    # ------------------------------------------------------------ API
    def test_state(self):
        st, d, _ = self.req("GET", "/api/state")
        self.assertEqual(st, 200)
        self.assertEqual([e["class"] for e in d["entries"]], ["mg_aaaaaaaaaa", "mg_bbbbbbbbbb"])
        self.assertEqual((d["conf"]["STYLE"], d["demo"], len(d["seeds"])), ("rail", False, 32))
        self.assertIn("fedora", d["catalog"])
        self.assertIn(d["overrides"]["seed"]["mode"], ("multi", "single"))  # the apply test may have written one first

    @needs_grub
    def test_preview_png_and_validation(self):
        draft = {
            "conf": {"STYLE": "list"},
            "overrides": {"entries": [{"match": {"key": "fedora"}, "color": "#E95420", "name": "Hi"}]},
        }
        st, png, r = self.req(
            "POST", "/api/preview", {"draft": draft, "class": "mg_aaaaaaaaaa", "scale": 0.25}, raw=True
        )
        self.assertEqual((st, r.getheader("Content-Type")), (200, "image/png"))
        from PIL import Image

        self.assertEqual(Image.open(io.BytesIO(png)).size, (480, 270))
        bad = {"draft": {"conf": {"STYLE": "neon"}}, "class": "mg_aaaaaaaaaa"}
        self.assertEqual(self.req("POST", "/api/preview", bad)[0], 400)

    def test_icon_upload_and_thumbnail(self):
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGBA", (40, 40), (10, 200, 10, 255)).save(buf, "PNG")
        st, d, _ = self.req("POST", "/api/icon?name=mine.png", buf.getvalue(), headers={"Content-Type": "image/png"})
        self.assertEqual((st, d["name"]), (200, "mine.png"))
        st, png, r = self.req("GET", "/api/icon/mine.png", raw=True)
        self.assertEqual((st, r.getheader("Content-Type")), (200, "image/png"))
        for name, body in (
            ("../x.png", buf.getvalue()),
            ("a.exe", b"MZ"),
            ("bad.png", b"not a picture"),
            ("big.png", b"x" * (5 * 1024 * 1024)),
            ("e.svg", b"<html>"),
        ):
            self.assertEqual(
                self.req("POST", "/api/icon?name=" + name, body, headers={"Content-Type": "application/octet-stream"})[
                    0
                ],
                400,
                name,
            )

    def test_presets_roundtrip(self):
        draft = {"conf": {"STYLE": "split"}, "overrides": {"seed": {"mode": "single", "color": "#7E57C2"}}}
        self.assertEqual(self.req("POST", "/api/presets/save", {"name": "My look", "draft": draft})[0], 200)
        self.assertEqual(self.req("POST", "/api/presets/save", {"name": "../evil", "draft": draft})[0], 400)
        st, d, _ = self.req("GET", "/api/state")
        self.assertEqual([p["name"] for p in d["presets"]], ["My look"])
        st, d, _ = self.req("POST", "/api/presets/load/My%20look", {})
        self.assertEqual((st, d["draft"]["overrides"]["seed"]["color"]), (200, "#7E57C2"))
        st, exp, _ = self.req("GET", "/api/presets/export/My%20look")
        self.assertEqual(self.req("POST", "/api/presets/import", dict(exp, name="Imported"))[0], 200)
        self.assertEqual(
            self.req("POST", "/api/presets/import", {"preset": 1, "name": "x", "conf": {"EVIL": "1"}})[0], 400
        )
        self.assertEqual(self.req("DELETE", "/api/presets/My%20look")[0], 200)
        self.assertEqual(self.req("POST", "/api/presets/load/My%20look", {})[0], 404)

    def events(self, jid):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        c.request(
            "GET", f"/api/jobs/{jid}/events", headers={"Host": f"127.0.0.1:{self.port}", "X-MG-Token": self.app.token}
        )
        r = c.getresponse()
        out = []
        for line in r.read().decode().splitlines():
            if line.startswith("data: "):
                out.append(json.loads(line[6:]))
        return out

    def test_apply_job_streams_events_and_writes_through_the_helper(self):
        draft = {
            "conf": {"STYLE": "list", "HINTS": "off"},
            "overrides": {
                "seed": {"mode": "single", "color": "#7E57C2"},
                "entries": [{"match": {"key": "fedora"}, "name": "Mine"}],
            },
        }
        st, d, _ = self.req("POST", "/api/apply", {"draft": draft})
        self.assertEqual(st, 200)
        ev = self.events(d["job"])
        kinds = [e["event"] for e in ev]
        self.assertEqual(kinds[-1], "done")
        self.assertTrue(ev[-1]["ok"], ev)
        self.assertIn("step", kinds)
        self.assertTrue(any(e.get("text") == "applying the menu" for e in ev))
        root = self.t / "root"
        self.assertIn("STYLE=list", (root / "etc/material-grub.conf").read_text())
        self.assertEqual(
            json.loads((root / "etc/material-grub/overrides.json").read_text())["seed"]["color"], "#7E57C2"
        )

    # ------------------------------------------------------------ a logo of your own
    def png(self, color=(200, 20, 20, 255), size=(300, 200), fmt="PNG"):
        from PIL import Image

        im = Image.new("RGBA", size, (0, 0, 0, 0))
        for x in range(size[0] // 4, size[0] * 3 // 4):
            for y in range(size[1] // 4, size[1] * 3 // 4):
                im.putpixel((x, y), color)
        b = io.BytesIO()
        (im.convert("RGB") if fmt == "JPEG" else im).save(b, fmt)
        return b.getvalue()

    def test_logo_upload_is_checked_staged_and_shown(self):
        from material_boot import conf as mgconf

        self.app.logo_staged.unlink(missing_ok=True)
        root = self.t / "root"
        self.assertFalse((root / mgconf.LOGO_PATH.lstrip("/")).exists())
        self.assertEqual(self.req("GET", "/api/logo")[0], 404)
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>'
        for bad in (svg, b"", b"junk", b"x" * (3 * 1024 * 1024)):
            self.assertEqual(
                self.req("POST", "/api/logo", bad, headers={"Content-Type": "application/octet-stream"})[0], 400
            )
        self.assertEqual(self.req("GET", "/api/logo")[0], 404, "a refused picture is not kept")
        st, d, _ = self.req("POST", "/api/logo", self.png(), headers={"Content-Type": "image/png"})
        self.assertEqual((st, d), (200, {"ok": True}))
        st, png, r = self.req("GET", "/api/logo?style=silhouette", raw=True)
        self.assertEqual((st, r.getheader("Content-Type")), (200, "image/png"))
        from PIL import Image

        sil = Image.open(io.BytesIO(png))
        self.assertEqual(sil.size, (120, 120))
        col = Image.open(io.BytesIO(self.req("GET", "/api/logo?style=colour", raw=True)[1]))
        self.assertNotEqual(sil.getpixel((60, 60)), col.getpixel((60, 60)))
        self.assertEqual(self.req("GET", "/api/logo?style=neon")[0], 400)
        self.assertFalse((root / mgconf.LOGO_PATH.lstrip("/")).exists(), "nothing is written until Apply")

    def test_apply_writes_the_logo_through_the_helper_and_taking_it_out_removes_it(self):
        from material_boot import conf as mgconf

        root, lp = self.t / "root", self.t / "root" / mgconf.LOGO_PATH.lstrip("/")
        self.req("POST", "/api/logo", self.png(), headers={"Content-Type": "image/png"})
        draft = {"conf": {"LOGO_FILE": mgconf.LOGO_PATH, "LOGO_STYLE": "colour"}, "overrides": {}}
        st, d, _ = self.req("POST", "/api/apply", {"draft": draft})
        ev = self.events(d["job"])
        self.assertTrue(ev[-1]["ok"], ev)
        self.assertTrue(lp.is_file(), "the helper wrote the logo")
        from PIL import Image

        self.assertEqual(Image.open(lp).format, "PNG")
        self.assertIn(f"LOGO_FILE={mgconf.LOGO_PATH}", (root / "etc/material-grub.conf").read_text())
        self.assertIn("LOGO_STYLE=colour", (root / "etc/material-grub.conf").read_text())
        # the previews draw it too: the Plymouth stand-in gets the file under its scratch root
        st, d, _ = self.req("POST", "/api/apply", {"draft": {"conf": {"LOGO_FILE": ""}, "overrides": {}}})
        self.assertTrue(self.events(d["job"])[-1]["ok"])
        self.assertFalse(lp.exists(), "taking the logo out removes the picture")

    def test_the_helper_does_not_trust_the_logo_it_is_sent(self):
        import base64
        import subprocess

        from material_boot import conf as mgconf

        lp = self.t / "root" / mgconf.LOGO_PATH.lstrip("/")
        lp.unlink(missing_ok=True)
        env = dict(os.environ)
        for name, payload in (("svg", b"<svg><script/></svg>"), ("junk", b"junk")):
            req = {
                "verb": "apply",
                "conf": {"LOGO_FILE": mgconf.LOGO_PATH},
                "overrides": {},
                "logo": base64.b64encode(payload).decode(),
            }
            r = subprocess.run(
                [sys.executable, "-m", "material_boot.ui.helper"],
                input=json.dumps(req),
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertNotEqual(r.returncode, 0, name)
            self.assertIn("the logo", r.stdout, name)
            self.assertFalse(lp.exists(), name)
        # a conf that names a logo nobody sent and nobody installed is refused
        req = {"verb": "apply", "conf": {"LOGO_FILE": mgconf.LOGO_PATH}, "overrides": {}}
        r = subprocess.run(
            [sys.executable, "-m", "material_boot.ui.helper"],
            input=json.dumps(req),
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("none was sent", r.stdout)
        # another path is not a setting at all
        req = {"verb": "apply", "conf": {"LOGO_FILE": "/etc/shadow"}, "overrides": {}}
        r = subprocess.run(
            [sys.executable, "-m", "material_boot.ui.helper"],
            input=json.dumps(req),
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertIn("not allowed", r.stdout)

    def test_a_failed_apply_puts_the_old_logo_back(self):
        from material_boot import conf as mgconf

        lp = self.t / "root" / mgconf.LOGO_PATH.lstrip("/")
        self.req("POST", "/api/logo", self.png((10, 200, 10, 255)), headers={"Content-Type": "image/png"})
        st, d, _ = self.req("POST", "/api/apply", {"draft": {"conf": {"LOGO_FILE": mgconf.LOGO_PATH}, "overrides": {}}})
        self.assertTrue(self.events(d["job"])[-1]["ok"])
        before = lp.read_bytes()
        self.req("POST", "/api/logo", self.png((200, 10, 10, 255)), headers={"Content-Type": "image/png"})
        os.environ["FAKE_APPLY_RC"] = "1"
        try:
            st, d, _ = self.req(
                "POST", "/api/apply", {"draft": {"conf": {"LOGO_FILE": mgconf.LOGO_PATH}, "overrides": {}}}
            )
            ev = self.events(d["job"])
        finally:
            del os.environ["FAKE_APPLY_RC"]
        self.assertFalse(ev[-1]["ok"])
        self.assertEqual(lp.read_bytes(), before, "the previous logo is back")
        st, d, _ = self.req("POST", "/api/apply", {"draft": {"conf": {"LOGO_FILE": ""}, "overrides": {}}})
        self.events(d["job"])

    def test_a_failed_first_apply_leaves_no_logo_behind(self):
        from material_boot import conf as mgconf

        lp = self.t / "root" / mgconf.LOGO_PATH.lstrip("/")
        lp.unlink(missing_ok=True)
        self.req("POST", "/api/logo", self.png(), headers={"Content-Type": "image/png"})
        os.environ["FAKE_APPLY_RC"] = "1"
        try:
            st, d, _ = self.req(
                "POST", "/api/apply", {"draft": {"conf": {"LOGO_FILE": mgconf.LOGO_PATH}, "overrides": {}}}
            )
            ev = self.events(d["job"])
        finally:
            del os.environ["FAKE_APPLY_RC"]
        self.assertFalse(ev[-1]["ok"])
        self.assertFalse(lp.exists(), "the logo that was written for the failed apply is taken out again")

    def test_plymouth_preview_gets_the_logo_under_its_scratch_root(self):
        from material_boot import conf as mgconf

        self.req("POST", "/api/logo", self.png(), headers={"Content-Type": "image/png"})
        draft = {"conf": {"LOGO_FILE": mgconf.LOGO_PATH}, "overrides": {}}
        st, png, _ = self.req(
            "POST", "/api/plymouth/preview", {"draft": draft, "screen": "boot", "size": "640x360"}, raw=True
        )
        self.assertEqual(st, 200)
        from PIL import Image

        self.assertIn(f"LOGO_FILE={mgconf.LOGO_PATH}", Image.open(io.BytesIO(png)).text["conf"])
        self.assertTrue(Image.open(io.BytesIO(png)).text["logo"], "the picture is in the scratch root")

    def test_apply_failure_restores_and_reports(self):
        root = self.t / "root"
        before = (root / "etc/material-grub.conf").read_text() if (root / "etc/material-grub.conf").exists() else ""
        os.environ["FAKE_APPLY_RC"] = "3"
        try:
            st, d, _ = self.req("POST", "/api/apply", {"draft": {"conf": {"STYLE": "clean"}, "overrides": {}}})
            ev = self.events(d["job"])
        finally:
            del os.environ["FAKE_APPLY_RC"]
        self.assertFalse(ev[-1]["ok"])
        self.assertTrue(any(e["event"] == "error" and "previous settings are back" in e["msg"] for e in ev), ev)
        after = (root / "etc/material-grub.conf").read_text() if (root / "etc/material-grub.conf").exists() else ""
        self.assertEqual(after, before)

    # ------------------------------------------------------------ Plymouth (the optional part; here a test double)
    def log_lines(self):
        f = self.t / "apply.log"
        return f.read_text().splitlines() if f.exists() else []

    def test_state_knows_the_plymouth_part_and_its_keys(self):
        st, d, _ = self.req("GET", "/api/state")
        self.assertEqual((d["plymouth"]["installed"], d["plymouth"]["version"]), (True, "0.9.9"))
        self.assertEqual(
            (d["conf"]["PLYMOUTH"], d["conf"]["PLYMOUTH_BAR"], d["conf"]["PLYMOUTH_MOTION"]),
            ("on", "indeterminate", "full"),
        )
        self.assertEqual(d["choices"]["PLYMOUTH_MOTION"], ["full", "calm", "off"])

    def test_state_without_the_part_says_so(self):
        saved = os.environ["MATERIAL_PLUGIN_PATH"]
        os.environ["MATERIAL_PLUGIN_PATH"] = str(self.t / "no-plugins-here")
        try:
            st, d, _ = self.req("GET", "/api/state")
            self.assertEqual(
                self.req("POST", "/api/plymouth/preview", {"draft": {"conf": {}, "overrides": {}}})[0], 404
            )
            self.assertEqual(self.req("POST", "/api/plymouth/run", {"action": "apply"})[0], 404)
        finally:
            os.environ["MATERIAL_PLUGIN_PATH"] = saved
        self.assertEqual(d["plymouth"]["installed"], False)

    def test_plymouth_preview_runs_the_part_with_the_unsaved_draft(self):
        from PIL import Image

        draft = {"conf": {"PLYMOUTH_BAR": "progress", "STYLE": "split"}, "overrides": {}}
        st, png, r = self.req(
            "POST", "/api/plymouth/preview", {"draft": draft, "screen": "password", "size": "640x360"}, raw=True
        )
        self.assertEqual((st, r.getheader("Content-Type")), (200, "image/png"))
        im = Image.open(io.BytesIO(png))
        self.assertEqual(im.size, (640, 360))
        self.assertIn("PLYMOUTH_BAR=progress", im.text["conf"], "the draft, not the saved settings, reaches the part")
        self.assertIn("STYLE=split", im.text["conf"])
        self.assertEqual(im.text["screen"], "password")

    def test_plymouth_preview_moving_gives_a_still_without_the_indicator_and_its_numbers(self):
        import base64

        draft = {"conf": {}, "overrides": {}}
        body = {"draft": draft, "screen": "boot", "size": "640x360", "moving": True}
        st, d, _ = self.req("POST", "/api/plymouth/preview", body)
        self.assertEqual(st, 200, d)
        self.assertEqual(
            d["indicator"],
            {"ring": 1, "L": 100.0, "noind": True},
            "the part was asked for no indicator and for its numbers",
        )
        from PIL import Image

        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(d["png"]))).size, (640, 360))
        # the other screens have no indicator: they stay a plain picture
        st, png, r = self.req("POST", "/api/plymouth/preview", dict(body, screen="shutdown"), raw=True)
        self.assertEqual((st, r.getheader("Content-Type")), (200, "image/png"))

    def test_plymouth_preview_validates_everything(self):
        ok = {"conf": {}, "overrides": {}}
        for body in (
            {"draft": {"conf": {"PLYMOUTH_MOTION": "wild"}}},  # not an allowed value
            {"draft": ok, "screen": "bios"},
            {"draft": ok, "size": "99999x99999"},
            {"draft": ok, "size": "wide"},
            {"draft": ok, "size": "1280x720; rm -rf /"},
        ):
            self.assertEqual(self.req("POST", "/api/plymouth/preview", body)[0], 400, body)

    def test_apply_runs_the_plymouth_step_after_grub_and_never_edits_the_kernel_line_unasked(self):
        (self.t / "apply.log").write_text("")
        st, d, _ = self.req("POST", "/api/apply", {"draft": {"conf": {"STYLE": "rail"}, "overrides": {}}})
        ev = self.events(d["job"])
        self.assertTrue(ev[-1]["ok"], ev)
        self.assertEqual(self.log_lines(), ["grub apply", "plymouth apply --if-changed --no-cmdline"])
        self.assertTrue(any(e["event"] == "warn" and "command line was not edited" in e["msg"] for e in ev), ev)

    def test_apply_with_the_box_ticked_may_edit_the_kernel_line(self):
        (self.t / "apply.log").write_text("")
        st, d, _ = self.req(
            "POST", "/api/apply", {"draft": {"conf": {"STYLE": "rail"}, "overrides": {}}, "plymouth_cmdline": True}
        )
        self.assertTrue(self.events(d["job"])[-1]["ok"])
        self.assertEqual(self.log_lines(), ["grub apply", "plymouth apply --if-changed --yes"])

    def test_a_failed_plymouth_step_does_not_undo_the_menu(self):
        (self.t / "apply.log").write_text("")
        os.environ["FAKE_PLY_RC"] = "1"
        try:
            st, d, _ = self.req("POST", "/api/apply", {"draft": {"conf": {"STYLE": "clean"}, "overrides": {}}})
            ev = self.events(d["job"])
        finally:
            del os.environ["FAKE_PLY_RC"]
        self.assertTrue(ev[-1]["ok"], "the menu was applied")
        self.assertTrue(any(e["event"] == "warn" and "boot splash could not be applied" in e["msg"] for e in ev), ev)
        self.assertNotIn("re-applying", " ".join(self.log_lines()))
        self.assertIn("STYLE=clean", (self.t / "root/etc/material-grub.conf").read_text(), "the menu settings stayed")

    def test_run_apply_and_remove_alone(self):
        for action, expect in (
            ("apply", "plymouth apply --if-changed --no-cmdline"),
            ("remove", "plymouth remove --yes"),
        ):
            (self.t / "apply.log").write_text("")
            st, d, _ = self.req("POST", "/api/plymouth/run", {"action": action})
            self.assertEqual(st, 200)
            ev = self.events(d["job"])
            self.assertTrue(ev[-1]["ok"], ev)
            self.assertEqual(self.log_lines(), [expect])
        self.assertEqual(self.req("POST", "/api/plymouth/run", {"action": "reboot"})[0], 400)

    # ------------------------------------------------------------ Ventoy
    def stick(self):
        d = Path(tempfile.mkdtemp(dir=self.t))
        (d / "ventoy").mkdir()
        (d / "ISO").mkdir()
        (d / "ISO/Fedora-Workstation-44.iso").write_bytes(b"")
        return d

    def stick_png(self, color=(200, 20, 20, 255)):
        return self.png(color)

    @needs_grub
    def test_a_logo_of_your_own_on_the_stick_is_checked_stored_and_applied_only_with_a_file(self):
        from material_boot import conf as mgconf

        d = self.stick()
        q = f"?path={d}"
        self.assertEqual(self.req("GET", "/api/ventoy/logo" + q)[0], 404)
        for bad in (b"<svg><script/></svg>", b"", b"junk"):
            self.assertEqual(
                self.req("POST", "/api/ventoy/logo" + q, bad, headers={"Content-Type": "application/octet-stream"})[0],
                400,
            )
        self.assertFalse((d / "ventoy/material-grub-logo.png").exists())
        st, j, _ = self.req(
            "POST",
            "/api/ventoy/apply",
            {"path": str(d), "draft": {"conf": {"LOGO_FILE": mgconf.LOGO_PATH}, "overrides": {}}, "res": "basic"},
        )
        self.assertEqual(st, 400, "a logo of your own is named but none is on the stick")
        self.assertEqual(
            self.req("POST", "/api/ventoy/logo" + q, self.stick_png(), headers={"Content-Type": "image/png"})[0], 200
        )
        from PIL import Image

        self.assertEqual(Image.open(d / "ventoy/material-grub-logo.png").format, "PNG", "stored as a fresh PNG")
        self.assertEqual(self.req("GET", "/api/ventoy/logo" + q + "&style=colour", raw=True)[0], 200)
        st, s, _ = self.req("GET", "/api/ventoy/state" + q)
        self.assertEqual((s["own_logo"], s["conf"]["LOGO_FILE"], s["conf"]["LOGO_STYLE"]), (True, "", "silhouette"))

    @needs_grub
    def test_the_ventoy_preview_draws_the_image_with_the_unsaved_draft(self):
        pkg = os.environ.get("MATERIAL_GRUB_PKG") or str(GRUB_MODS.parents[1] / "dist/material-grub")
        if not (Path(pkg) / "res/1920x1080").is_dir():
            self.skipTest("no built GRUB package for the Ventoy preview")
        from PIL import Image

        from material_boot import conf as mgconf

        os.environ["MATERIAL_GRUB_PKG"] = pkg
        try:
            d = self.stick()
            q = f"?path={d}"
            files = self.req("GET", "/api/ventoy/state" + q)[1]["files"]
            rel = files[0]["path"]

            def shot(conf, **kw):
                st, png, r = self.req(
                    "POST",
                    "/api/ventoy/preview",
                    {"path": str(d), "file": rel, "scale": 0.6, "draft": {"conf": conf, "overrides": kw.get("ov", {})}},
                    raw=True,
                )
                self.assertEqual((st, r.getheader("Content-Type")), (200, "image/png"), png[:200])
                return Image.open(io.BytesIO(png))

            a = shot({"STYLE": "list"})
            self.assertEqual(
                a.size,
                (1152, 648),
                "1080p unless a size is asked for, whatever sizes the installed package was built for",
            )
            st, png, _ = self.req(
                "POST",
                "/api/ventoy/preview",
                {"path": str(d), "file": rel, "res": "3440x1440", "scale": 0.5, "draft": {"conf": {}, "overrides": {}}},
                raw=True,
            )
            self.assertEqual(
                (st, Image.open(io.BytesIO(png)).size),
                (200, (1720, 720)),
                "a size chosen on the page is drawn at that size: the scene scaled to it, as the theme's icon_width x icon_height make GRUB do",
            )
            self.assertEqual(
                Image.open(
                    io.BytesIO(
                        self.req(
                            "POST",
                            "/api/ventoy/preview",
                            {
                                "path": str(d),
                                "file": rel,
                                "res": "auto",
                                "scale": 0.5,
                                "draft": {"conf": {}, "overrides": {}},
                            },
                            raw=True,
                        )[1]
                    )
                ).size,
                (960, 540),
            )
            self.assertNotEqual(a.tobytes(), shot({"STYLE": "full"}).tobytes(), "the style of the draft is drawn")
            ov = {"entries": [{"match": {"title": files[0]["name"]}, "name": "My Fedora"}]}
            self.assertNotEqual(a.tobytes(), shot({"STYLE": "list"}, ov=ov).tobytes(), "a name in the draft is drawn")
            # the list on the screen has the other images of the stick too, not only this one
            (d / "ISO" / "ubuntu-24.04.iso").write_bytes(b"")
            self.assertNotEqual(
                a.tobytes(),
                shot({"STYLE": "list"}).tobytes(),
                "a second image on the stick is a second row in the picture",
            )
            # the cookie's logo: the Ventoy one, then a red one of your own in full colour
            spot = (round(1152 / 2 + 750 * 0.6 + 60 * 0.6), round(648 / 2 - 460 * 0.6 + 60 * 0.6))
            self.req(
                "POST",
                "/api/ventoy/logo" + q,
                self.stick_png((220, 30, 30, 255)),
                headers={"Content-Type": "image/png"},
            )
            mine = shot({"STYLE": "list", "LOGO_FILE": mgconf.LOGO_PATH, "LOGO_STYLE": "colour"})
            r, g_, b = mine.getpixel(spot)[:3]
            self.assertTrue(r > 150 and b < 90, f"the logo of your own is in the cookie, got {(r, g_, b)}")
            self.assertEqual(
                self.req(
                    "POST",
                    "/api/ventoy/preview",
                    {"path": str(d), "file": "ISO/nope.iso", "draft": {"conf": {}, "overrides": {}}},
                )[0],
                400,
            )
            self.assertEqual(
                self.req(
                    "POST",
                    "/api/ventoy/preview",
                    {"path": str(d), "file": rel, "draft": {"conf": {"LOGO_FILE": "/etc/x"}, "overrides": {}}},
                )[0],
                400,
            )
        finally:
            os.environ.pop("MATERIAL_GRUB_PKG", None)

    @needs_grub
    def test_the_ventoy_preview_is_the_stick_that_apply_writes(self):
        """The picture of the preview against what Write to the stick really makes: the scene of the image from the written theme and the logo where theme.txt puts it
        (snapshot mode: the same picture to the pixel); in the dynamic mode the same except where GRUB draws the rows itself at run time."""
        from PIL import Image, ImageChops

        pkg = os.environ.get("MATERIAL_GRUB_PKG") or str(GRUB_MODS.parents[1] / "dist/material-grub")
        if not (Path(pkg) / "res/1920x1080").is_dir():
            self.skipTest("no built GRUB package for the Ventoy preview")
        os.environ["MATERIAL_GRUB_PKG"] = pkg
        try:
            # a size the package was built for, and one it was not (an ultrawide: the theme is written for that size, the scene is scaled to it by GRUB)
            for res, mode in (
                ("1920x1080", "snapshot"),
                ("1920x1080", "dynamic"),
                ("3440x1440", "snapshot"),
                ("3440x1440", "dynamic"),
            ):
                W, H = (int(v) for v in res.split("x"))
                d = self.stick()
                (d / "ISO" / "ubuntu-24.04.iso").write_bytes(b"")
                rel = next(
                    f["path"]
                    for f in self.req("GET", f"/api/ventoy/state?path={d}")[1]["files"]
                    if "Fedora" in f["name"]
                )
                draft = {
                    "conf": {"STYLE": "list", "MODE": mode, "COOKIE": "on", "LOGO": "on"},
                    "overrides": {"entries": [{"match": {"title": "Fedora-Workstation-44.iso"}, "color": "#2E7D32"}]},
                }
                st, png, _ = self.req(
                    "POST",
                    "/api/ventoy/preview",
                    {"path": str(d), "file": rel, "res": res, "scale": 1.0, "draft": draft},
                    raw=True,
                )
                self.assertEqual(st, 200, png[:300])
                shown = Image.open(io.BytesIO(png)).convert("RGB")
                self.assertEqual(shown.size, (W, H))
                st, j, _ = self.req("POST", "/api/ventoy/apply", {"path": str(d), "draft": draft, "res": res})
                self.assertEqual(st, 200, j)
                self.assertTrue(self.events(j["job"])[-1]["ok"])
                theme = d / f"ventoy/themes/material_{res}"
                text = (theme / "theme.txt").read_text()
                rules = json.loads((d / "ventoy/ventoy.json").read_text())["menu_class"]
                cls = next(r["class"] for r in rules if r["key"] in Path(rel).name)
                real = Image.open(theme / f"icons/{cls}.png").convert("RGBA")
                sizes = [(int(a), int(b)) for a, b in re.findall(r"icon_width = (\d+)\s+icon_height = (\d+)", text)]
                self.assertIn((W, H), sizes, "the theme has GRUB draw the scene over the whole screen")
                iw, ih = W, H
                real = real.resize((iw, ih), Image.BICUBIC)  # what GRUB does with a scene of another size
                m = re.search(r"# mg:begin logo.*?left = 50%([+-]\d+).*?top = 50%([+-]\d+)", text, re.S)
                logo = Image.open(theme / "machine-logo.png").convert("RGBA")
                lx, ly = W // 2 + int(m[1]), H // 2 + int(m[2])
                self.assertTrue(
                    0 <= lx and lx + logo.width <= W and 0 <= ly and ly + logo.height <= H,
                    f"{res}: the logo is on the screen, got {(lx, ly)}",
                )
                real.alpha_composite(logo, (lx, ly))
                box = ImageChops.difference(shown, real.convert("RGB")).getbbox()
                if mode == "snapshot":
                    self.assertIsNone(box, f"{res}: the preview is the written scene with its logo, to the pixel")
                else:
                    self.assertIsNotNone(box, "the rows the stick will have are in the preview")
                    self.assertTrue(
                        box[0] >= round(W * 0.47) - 2
                        and box[1] >= round(H * 0.09)
                        and box[3] <= round(H * (110 + 7 * 88 + 10) / 1080),
                        f"{res}: and they are only where GRUB draws them, got {box}",
                    )
        finally:
            os.environ.pop("MATERIAL_GRUB_PKG", None)

    # ---- the stick's colour scheme (SCHEME=dark|light in ventoy/material-grub.conf)
    @needs_grub
    def test_the_ventoy_state_returns_the_stick_scheme_else_the_one_the_package_was_built_with(self):
        pkg = Path(tempfile.mkdtemp(dir=self.t))
        (pkg / "scheme.txt").write_text("light\n")
        os.environ["MATERIAL_GRUB_PKG"] = str(pkg)
        try:
            d = self.stick()
            st, s, _ = self.req("GET", f"/api/ventoy/state?path={d}")
            self.assertEqual(
                (st, s["conf"]["SCHEME"], s["built_scheme"]),
                (200, "light", "light"),
                "no SCHEME on the stick: the built one",
            )
            (d / "ventoy/material-grub.conf").write_text("STYLE=list\n")
            self.assertEqual(
                self.req("GET", f"/api/ventoy/state?path={d}")[1]["conf"]["SCHEME"],
                "light",
                "a conf without the key: still the built one",
            )
            (d / "ventoy/material-grub.conf").write_text("STYLE=list\nSCHEME=dark\n")
            s = self.req("GET", f"/api/ventoy/state?path={d}")[1]
            self.assertEqual(
                (s["conf"]["SCHEME"], s["built_scheme"]),
                ("dark", "light"),
                "the stick's own choice wins, restored when it is opened",
            )
            (d / "ventoy/material-grub.conf").write_text("SCHEME=light\n")
            self.assertEqual(self.req("GET", f"/api/ventoy/state?path={d}")[1]["conf"]["SCHEME"], "light")
            (d / "ventoy/material-grub.conf").write_text("SCHEME=neon\n")
            self.assertIn(
                self.req("GET", f"/api/ventoy/state?path={d}")[1]["conf"]["SCHEME"],
                ("dark", "light"),
                "a bad value on the stick never reaches the page",
            )
        finally:
            os.environ.pop("MATERIAL_GRUB_PKG", None)

    def test_the_state_gives_every_seed_its_accent_in_both_schemes(self):
        seeds = self.req("GET", "/api/state")[1]["seeds"]
        self.assertEqual(len(seeds), 32)
        for sw in seeds:
            self.assertRegex(sw["color"], r"^#[0-9A-F]{6}$")
            self.assertRegex(sw["dark"], r"^#[0-9A-Fa-f]{6}$")
            self.assertRegex(sw["light"], r"^#[0-9A-Fa-f]{6}$")
        lum = lambda h: sum(int(h[i : i + 2], 16) for i in (1, 3, 5))  # noqa: E731
        self.assertGreater(
            sum(lum(s["dark"]) for s in seeds),
            sum(lum(s["light"]) for s in seeds),
            "dark accents are pale, light ones deep",
        )

    @needs_grub
    def test_the_ventoy_scheme_accepts_only_dark_or_light(self):
        d = self.stick()
        for path in ("/api/ventoy/apply", "/api/ventoy/preview"):
            for bad in ("neon", "", "LIGHT ", "dark;light", 1, None):
                st, j, _ = self.req("POST", path, {"path": str(d), "draft": {"conf": {"SCHEME": bad}, "overrides": {}}})
                self.assertEqual(st, 400, (path, bad, j))
        self.assertFalse((d / "ventoy/material-grub.conf").exists(), "a refused draft writes nothing")

    @needs_grub
    def test_the_ventoy_scheme_is_written_to_the_stick_and_the_preview_follows_the_draft(self):
        pkg = os.environ.get("MATERIAL_GRUB_PKG") or str(GRUB_MODS.parents[1] / "dist/material-grub")
        if not (Path(pkg) / "res/1920x1080").is_dir():
            self.skipTest("no built GRUB package for the Ventoy preview")
        from PIL import Image

        os.environ["MATERIAL_GRUB_PKG"] = pkg
        try:
            d = self.stick()
            (d / "ISO/ubuntu-24.04.iso").write_bytes(b"")
            rel = self.req("GET", f"/api/ventoy/state?path={d}")[1]["files"][0]["path"]

            def shot(scheme):
                conf = {"STYLE": "list", **({"SCHEME": scheme} if scheme else {})}
                st, png, _ = self.req(
                    "POST",
                    "/api/ventoy/preview",
                    {"path": str(d), "file": rel, "scale": 0.5, "draft": {"conf": conf, "overrides": {}}},
                    raw=True,
                )
                self.assertEqual(st, 200, png[:200])
                return Image.open(io.BytesIO(png)).convert("RGB")

            def ink(im):  # the text of the rows on the right: the brightest and the darkest pixels of that column
                w, h = im.size
                px = im.crop((w // 2, h // 6, w - 10, h - h // 6)).convert("L")
                return px.getextrema()

            dark, light = shot("dark"), shot("light")
            self.assertNotEqual(dark.tobytes(), light.tobytes(), "the scheme of the draft is drawn")
            from PIL import ImageStat

            mean = lambda im: ImageStat.Stat(im.convert("L")).mean[0]  # noqa: E731
            self.assertGreater(
                mean(light),
                mean(dark) + 40,
                "the scene itself is drawn in the draft's scheme, whatever the package was built with",
            )
            self.assertGreater(ink(dark)[1], 200, "dark: light text on the rows")
            self.assertLess(ink(light)[0], 80, "light: dark text on the rows")
            built = (Path(pkg) / "scheme.txt").read_text().strip()
            self.assertEqual(
                shot(None).tobytes(),
                (dark if built == "dark" else light).tobytes(),
                "no SCHEME in the draft: the built scheme",
            )
            # written with the other options, and restored when the stick is opened again
            res = "1920x1080"
            for scheme in ("light", "dark"):
                st, j, _ = self.req(
                    "POST",
                    "/api/ventoy/apply",
                    {
                        "path": str(d),
                        "draft": {"conf": {"STYLE": "list", "SCHEME": scheme}, "overrides": {}},
                        "res": res,
                    },
                )
                self.assertEqual(st, 200, j)
                self.assertTrue(self.events(j["job"])[-1]["ok"])
                self.assertIn(f"SCHEME={scheme}", (d / "ventoy/material-grub.conf").read_text().splitlines())
                self.assertEqual(self.req("GET", f"/api/ventoy/state?path={d}")[1]["conf"]["SCHEME"], scheme)
        finally:
            os.environ.pop("MATERIAL_GRUB_PKG", None)

    def test_ventoy_state_rejects_non_sticks(self):
        self.assertEqual(self.req("GET", "/api/ventoy/state?path=/etc")[0], 400)
        self.assertEqual(self.req("GET", "/api/ventoy/state?path=relative")[0], 400)

    def test_opening_a_stick_says_in_human_words_what_is_wrong(self):
        d = self.stick()
        bare = Path(tempfile.mkdtemp(dir=self.t))
        locked = Path(tempfile.mkdtemp(dir=self.t))
        os.chmod(locked, 0)
        try:
            for path, words in (
                ("", "type the folder"),
                ("relative/dir", "starting with /"),
                (str(d / "nothing"), "there is no folder"),
                (str(d / "ISO/Fedora-Workstation-44.iso"), "is a file"),
                (str(bare), "does not look like a Ventoy stick"),
                (str(locked / "stick"), "not allowed"),
            ):
                st, j, _ = self.req("GET", "/api/ventoy/state?path=" + urllib.parse.quote(path, safe=""))
                self.assertEqual(
                    st, 400, (path, j)
                )  # not 500 "internal error": a folder you cannot look into used to end there
                self.assertIn(words, j["error"], path)
            # a stray slash or a space around the path is not a different stick; ~ is the home folder
            for path in (f"{d}/", f"  {d}  "):
                self.assertEqual(self.req("GET", "/api/ventoy/state?path=" + urllib.parse.quote(path, safe=""))[0], 200)
        finally:
            os.chmod(locked, 0o700)

    def test_ventoy_state_warns_about_a_ventoy_json_the_tool_will_not_read(self):
        d = self.stick()
        self.assertEqual(self.req("GET", "/api/ventoy/state?path=" + str(d))[1]["warning"], "")
        (d / "ventoy/ventoy.json").write_text(
            '{"control": []}\n}\n'
        )  # Ventoy accepts a stray brace, strict JSON does not
        st, s, _ = self.req("GET", "/api/ventoy/state?path=" + str(d))
        self.assertEqual(st, 200)
        self.assertIn("not strictly valid JSON", s["warning"])
        self.assertIn("Extra data", s["warning"])
        (d / "ventoy/ventoy.json").write_text("{}")
        self.assertEqual(self.req("GET", "/api/ventoy/state?path=" + str(d))[1]["warning"], "")

    def test_ventoy_requests_with_odd_shapes_are_refused_not_crashed(self):
        d = self.stick()
        for body in ({"path": str(d), "draft": "x"}, {"path": str(d), "draft": ["x"]}, ["not", "an", "object"]):
            for url in ("/api/ventoy/preview", "/api/ventoy/apply"):
                st, j, _ = self.req("POST", url, body)
                self.assertEqual(st, 400, (url, body, j))
                self.assertNotEqual(j["error"], "internal error")
        for scale in (None, "big"):
            st, j, _ = self.req(
                "POST", "/api/ventoy/preview", {"path": str(d), "draft": {"conf": {}, "overrides": {}}, "scale": scale}
            )
            self.assertEqual((st, j["error"]), (400, "the scale of the preview must be a number"))

    def test_a_refused_upload_does_not_spoil_the_next_request_on_the_connection(self):
        # the browser reuses one connection: a body that was never read used to be taken for the start of the next request ("Unsupported method ('xGET')")
        d = self.stick()
        for size in (1, 5000, 9 * 1024 * 1024):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            h = {"X-MG-Token": self.app.token, "Content-Type": "application/octet-stream"}
            c.request("POST", f"/api/ventoy/icon?path={d}&name=notes.txt", b"x" * size, h)
            r = c.getresponse()
            self.assertEqual(r.status, 400)
            r.read()
            c.request("GET", "/api/ping", headers={"X-MG-Token": self.app.token})
            r = c.getresponse()
            self.assertEqual((r.status, json.loads(r.read())), (200, {"ok": True}), size)
            c.close()
        big = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        big.request("POST", f"/api/ventoy/icon?path={d}&name=a.png", b"x" * (9 * 1024 * 1024), h)
        r = big.getresponse()
        self.assertEqual((r.status, "too large" in json.loads(r.read())["error"]), (400, True))

    @needs_grub
    def test_ventoy_icon_upload_checks_the_size_in_pixels_too(self):
        from PIL import Image

        d = self.stick()
        buf = io.BytesIO()
        Image.new("L", (9000, 9000), 7).save(buf, "PNG")  # a few KB on the wire, 81 million pixels to hold
        self.assertLess(len(buf.getvalue()), 1024 * 1024)
        st, j, _ = self.req("POST", f"/api/ventoy/icon?path={d}&name=big.png", buf.getvalue())
        self.assertEqual((st, j["error"]), (400, "the picture is too large"))
        self.assertFalse((d / "ventoy/material-grub-icons/big.png").exists())

    @needs_grub
    def test_a_ventoy_write_that_fails_says_why_and_puts_the_settings_back(self):
        pkg = os.environ.get("MATERIAL_GRUB_PKG") or str(GRUB_MODS.parents[1] / "dist/material-grub")
        if not (Path(pkg) / "res/1920x1080").is_dir():
            self.skipTest("no built GRUB package for the Ventoy tool")
        d = self.stick()
        (d / "ventoy/material-grub.conf").write_text("STYLE=list\nHINTS=on\n")
        before = (d / "ventoy/material-grub.conf").read_text()
        (d / "ventoy/ventoy.json").write_text("{}")
        (d / "ventoy/ventoy.json").chmod(
            0
        )  # the tool cannot read the file it must merge into: fatal (a damaged one is only a warning, see the next test)
        os.environ["MATERIAL_GRUB_PKG"] = pkg
        try:
            st, j, _ = self.req(
                "POST",
                "/api/ventoy/apply",
                {"path": str(d), "draft": {"conf": {"STYLE": "full", "HINTS": "off"}, "overrides": {}}, "res": "basic"},
            )
            self.assertEqual(st, 200, j)
            ev = self.events(j["job"])
        finally:
            os.environ.pop("MATERIAL_GRUB_PKG", None)
            (d / "ventoy/ventoy.json").chmod(0o644)
        self.assertFalse(ev[-1]["ok"], ev[-3:])
        err = next(e for e in ev if e["event"] == "error")
        self.assertIn("ventoy/ventoy.json", err["msg"], "the tool's own reason, not a bare failure")
        self.assertIn("Permission denied", err["msg"])
        self.assertEqual(
            (d / "ventoy/material-grub.conf").read_text(), before, "the settings on the stick are as they were"
        )
        self.assertFalse((d / "ventoy/material-grub-overrides.json").exists())
        self.assertEqual((d / "ventoy/ventoy.json").read_text(), "{}", "the user's file is untouched")

    @needs_grub
    def test_a_damaged_ventoy_json_no_longer_fails_the_write_but_the_tool_says_so(self):
        pkg = os.environ.get("MATERIAL_GRUB_PKG") or str(GRUB_MODS.parents[1] / "dist/material-grub")
        if not (Path(pkg) / "res/1920x1080").is_dir():
            self.skipTest("no built GRUB package for the Ventoy tool")
        d = self.stick()
        (d / "ventoy/ventoy.json").write_text("{ this is not json")
        os.environ["MATERIAL_GRUB_PKG"] = pkg
        try:
            st, s, _ = self.req("GET", f"/api/ventoy/state?path={d}")
            self.assertIn("not strictly valid JSON", s["warning"], "the page warns before the write")
            st, j, _ = self.req(
                "POST",
                "/api/ventoy/apply",
                {"path": str(d), "draft": {"conf": {"STYLE": "full"}, "overrides": {}}, "res": "basic"},
            )
            self.assertEqual(st, 200, j)
            ev = self.events(j["job"])
        finally:
            os.environ.pop("MATERIAL_GRUB_PKG", None)
        self.assertTrue(ev[-1]["ok"], ev[-3:])
        said = " ".join(e.get("text", "") for e in ev if e["event"] == "log")
        self.assertIn("is not valid JSON", said, "the tool's warning is in the job log the page shows")
        self.assertTrue(
            list((d / "ventoy").glob("ventoy.json.damaged-*")), "the damaged file is kept beside the new one"
        )
        self.assertIn("menu_class", json.loads((d / "ventoy/ventoy.json").read_text()))

    @needs_grub
    def test_a_ventoy_write_keeps_the_users_own_keys_and_a_backup(self):
        pkg = os.environ.get("MATERIAL_GRUB_PKG") or str(GRUB_MODS.parents[1] / "dist/material-grub")
        if not (Path(pkg) / "res/1920x1080").is_dir():
            self.skipTest("no built GRUB package for the Ventoy tool")
        d = self.stick()
        mine = {
            "control": [{"VTOY_DEFAULT_SEARCH_ROOT": "/ISO"}],
            "persistence": [{"image": "/ISO/Fedora-Workstation-44.iso", "backend": "/persist/f.dat"}],
            "injection": [{"image": "/ISO/Fedora-Workstation-44.iso", "archive": "/inj/f.tar.gz"}],
            "menu_alias": [{"image": "/ISO/other.iso", "alias": "Mine"}],
        }
        (d / "ventoy/ventoy.json").write_text(json.dumps(mine))
        os.environ["MATERIAL_GRUB_PKG"] = pkg
        try:
            st, j, _ = self.req(
                "POST",
                "/api/ventoy/apply",
                {
                    "path": str(d),
                    "draft": {"conf": {"STYLE": "list", "MODE": "snapshot"}, "overrides": {}},
                    "res": "basic",
                },
            )
            self.assertEqual(st, 200, j)
            ev = self.events(j["job"])
        finally:
            os.environ.pop("MATERIAL_GRUB_PKG", None)
        self.assertTrue(ev[-1]["ok"], ev[-6:])
        vj = json.loads((d / "ventoy/ventoy.json").read_text())
        for k in ("control", "persistence", "injection"):
            self.assertEqual(vj[k], mine[k], f"your own {k} survives the write")
        self.assertIn({"image": "/ISO/other.iso", "alias": "Mine"}, vj["menu_alias"])
        self.assertEqual(
            json.loads((d / "ventoy/ventoy.json.material-grub.bak").read_text()), mine, "a backup of the original"
        )
        # and the stick it reads back shows the one size that is on it, "basic", for the page to select
        self.assertEqual(self.req("GET", "/api/ventoy/state?path=" + str(d))[1]["installed"], ["basic"])

    @needs_grub
    def test_the_ventoy_preview_of_an_image_no_rule_knows_is_the_grey_disc_not_an_error(self):
        pkg = os.environ.get("MATERIAL_GRUB_PKG") or str(GRUB_MODS.parents[1] / "dist/material-grub")
        if not (Path(pkg) / "res/1920x1080").is_dir():
            self.skipTest("no built GRUB package for the Ventoy preview")
        from PIL import Image

        d = self.stick()
        (d / "ISO/mystery-thing-7.iso").write_bytes(b"")
        os.environ["MATERIAL_GRUB_PKG"] = pkg
        try:
            # dynamic mode draws rules by name only: a name no rule knows gets Ventoy's own class for the kind of file (it used to be "made no scene" -> 500)
            st, png, r = self.req(
                "POST",
                "/api/ventoy/preview",
                {
                    "path": str(d),
                    "file": "ISO/mystery-thing-7.iso",
                    "res": "1920x1080",
                    "scale": 0.3,
                    "draft": {"conf": {"MODE": "dynamic", "STYLE": "full"}, "overrides": {}},
                },
                raw=True,
            )
        finally:
            os.environ.pop("MATERIAL_GRUB_PKG", None)
        self.assertEqual((st, r.getheader("Content-Type")), (200, "image/png"), png[:200])
        self.assertEqual(Image.open(io.BytesIO(png)).size, (576, 324))

    @needs_grub
    def test_ventoy_state_icon_and_apply(self):
        d = self.stick()
        st, s, _ = self.req("GET", "/api/ventoy/state?path=" + str(d))
        self.assertEqual(st, 200)
        self.assertEqual([f["name"] for f in s["files"]], ["Fedora-Workstation-44.iso"])
        self.assertEqual(s["files"][0]["key"], "fedora")
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGBA", (32, 32), (200, 0, 0, 255)).save(buf, "PNG")
        self.assertEqual(
            self.req(
                "POST",
                f"/api/ventoy/icon?path={d}&name=logo.png",
                buf.getvalue(),
                headers={"Content-Type": "image/png"},
            )[0],
            200,
        )
        self.assertEqual(
            self.req(
                "POST",
                f"/api/ventoy/icon?path={d}&name=../x.png",
                buf.getvalue(),
                headers={"Content-Type": "image/png"},
            )[0],
            400,
        )
        draft = {
            "conf": {"STYLE": "list"},
            "overrides": {"entries": [{"match": {"title": "Fedora"}, "name": "Mine", "icon": "file:logo.png"}]},
        }
        if os.environ.get(
            "MATERIAL_GRUB_PKG"
        ):  # the drawing needs GRUB's built package (its res/ and scenes/): only with one
            st, j, _ = self.req("POST", "/api/ventoy/apply", {"path": str(d), "draft": draft, "res": "1920x1080"})
            self.assertEqual(st, 200, j)
            ev = self.events(j["job"])
            self.assertTrue(ev[-1]["ok"], ev[-6:])
            vj = json.loads((d / "ventoy/ventoy.json").read_text())
            self.assertTrue(vj["menu_class"][0]["class"].startswith("mgu_"))
            self.assertEqual(vj["menu_alias"][0]["alias"], "Mine")
            self.assertIn("STYLE=list", (d / "ventoy/material-grub.conf").read_text())
        for bad in ({"conf": {"STYLE": "neon"}}, {"overrides": {"seed": {"mode": "x"}}}):
            self.assertEqual(self.req("POST", "/api/ventoy/apply", {"path": str(d), "draft": bad})[0], 400)
        self.assertEqual(
            self.req("POST", "/api/ventoy/apply", {"path": str(d), "draft": draft, "res": "1920x1080; rm -rf /"})[0],
            400,
        )

    def test_apply_rejects_bad_drafts_before_any_helper_runs(self):
        self.assertEqual(self.req("POST", "/api/apply", {"draft": {"conf": {"STYLE": "neon"}}})[0], 400)
        self.assertEqual(
            self.req(
                "POST",
                "/api/apply",
                {"draft": {"overrides": {"entries": [{"match": {"key": "x"}, "icon": "file:../../etc/passwd"}]}}},
            )[0],
            400,
        )


if __name__ == "__main__":
    unittest.main()
