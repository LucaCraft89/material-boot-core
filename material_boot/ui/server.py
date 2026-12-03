"""The GUI's local web server: stdlib only, 127.0.0.1, one random port, a one-time token. Serves the web UI and a small JSON API.

Safety (a web page in your browser could try to talk to a local server, so the server does not trust the browser):
  - it listens on 127.0.0.1 only, and checks the Host header (DNS rebinding) and the Origin header;
  - the page is opened with a secret token in the link; it becomes a SameSite=Strict cookie, and every API call must also carry it in a header
    (a header cannot be sent cross-site without a CORS preflight, which this server never allows);
  - it never runs anything as root itself: changes go to the privileged helper (pkexec shows the system's own authentication dialog);
  - the helper accepts a fixed list of requests and validates every value again.
"""

import base64
import functools
import hmac
import http.server
import json
import mimetypes
import os
import re
import secrets
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .. import conf as mgconf
from .. import (
    custom as mgcustom,  # noqa: F401  (imported early: a broken install fails at start, not on the first preview)
)
from .. import logo as mglogo
from .. import overrides as mgoverrides
from .. import presets as mgpresets
from . import paths as mgpaths
from . import plymouth as mgplymouth
from . import state as mgstate

PKG = mgpaths.data_dir()  # the core's shared data: what the GRUB package used to be for the editor

WEB = mgpaths.WEB
RELEASES = "https://api.github.com/repos/LucaCraft89/material-boot-core/releases/latest"
MAX_BODY = 8 * 1024 * 1024
HELPER_INSTALLED = "/usr/libexec/material-boot-ui-helper"


def cfg_dir():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "material-boot-ui"


def cache_dir():
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "material-boot-ui"


def helper_command():
    """How to run the privileged helper. MG_GUI_HELPER (a JSON list) replaces it for tests and for trying the GUI from a checkout without installing."""
    custom = os.environ.get("MG_GUI_HELPER")
    if custom:
        return json.loads(custom)
    if Path(HELPER_INSTALLED).is_file():
        return ["pkexec", HELPER_INSTALLED]
    return ["pkexec", sys.executable, str(mgpaths.HERE / "helper.py")]


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


class Job:
    """A running privileged request: its events (the installer's JSON event lines) are kept so a page that reconnects sees them all."""

    def __init__(self, jid):
        self.id, self.events, self.done = jid, [], False
        self.cv = threading.Condition()

    def add(self, ev):
        with self.cv:
            self.events.append(ev)
            if ev.get("event") == "done":
                self.done = True
            self.cv.notify_all()

    def wait(self, start, timeout=15):
        with self.cv:
            if len(self.events) <= start and not self.done:
                self.cv.wait(timeout)
            return self.events[start:], self.done


class App:
    def __init__(self, token, port, idle=0):
        self.token, self.port, self.idle = token, port, idle
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.jobs = {}
        self.lock = threading.Lock()
        self.last_ping = time.time()
        self.staging = cache_dir() / "icons"
        self.staging.mkdir(parents=True, exist_ok=True)
        self.logo_staged = (
            cache_dir() / "logo.png"
        )  # the picture uploaded in this session (already decoded and encoded again), not yet applied
        self.logo_staged.unlink(missing_ok=True)
        self.previewer = None
        self.vt_cache = {}  # the last scratch theme of the Ventoy preview
        self.vt_lock = threading.Lock()
        self.pv_lock = threading.Lock()
        self.job_busy = False

    def previewer_(self):
        with self.pv_lock:
            if self.previewer is None:
                from . import preview as mgpreview

                self.previewer = mgpreview.Previewer(PKG)
            return self.previewer

    def close(self):
        if self.vt_cache.get("dir") is not None:
            self.vt_cache["dir"].cleanup()
        if self.previewer is not None:
            self.previewer.close()

    def sync_staging(self):
        """The icons folder of the system, mirrored into the user's staging folder (the preview and the apply step read pictures from there)."""
        src = mgoverrides.icon_dir()
        try:
            for f in src.iterdir():
                if f.suffix.lower() in mgoverrides.IMAGE_EXT and not (self.staging / f.name).exists():
                    (self.staging / f.name).write_bytes(f.read_bytes())
        except OSError:
            pass

    # -------- jobs
    def start_job(self, request):
        with self.lock:
            if self.job_busy:
                raise RuntimeError("another change is still running")
            self.job_busy = True
        jid = secrets.token_hex(6)
        job = Job(jid)
        self.jobs[jid] = job
        threading.Thread(target=self._run_job, args=(job, request), daemon=True).start()
        return job

    def start_callable(self, fn):
        """Like start_job, but `fn(emit)` runs in-process (Ventoy sticks are written as the user: no root involved)."""
        with self.lock:
            if self.job_busy:
                raise RuntimeError("another change is still running")
            self.job_busy = True
        job = Job(secrets.token_hex(6))
        self.jobs[job.id] = job

        def run():
            try:
                fn(job.add)
            except Exception as e:
                job.add({"event": "error", "msg": str(e), "code": 1})
                job.add({"event": "done", "rc": 1, "ok": False})
            finally:
                with self.lock:
                    self.job_busy = False

        threading.Thread(target=run, daemon=True).start()
        return job

    def _run_job(self, job, request):
        try:
            cmd = helper_command()
            job.add({"event": "info", "msg": "Asking the system for permission..."})
            p = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace"
            )
            err = []
            t = threading.Thread(target=lambda: err.extend(p.stderr.readlines()), daemon=True)
            t.start()
            p.stdin.write(json.dumps(request))
            p.stdin.close()
            for line in p.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                    if not isinstance(ev, dict) or "event" not in ev:
                        raise ValueError
                except ValueError:
                    ev = {"event": "log", "text": line, "level": "info"}
                if ev.get("event") == "done":
                    continue  # the real "done" is sent below, after the exit status is known
                job.add(ev)
            rc = p.wait()
            t.join(2)
            if rc in (126, 127) or (rc != 0 and not any(e.get("event") == "error" for e in job.events)):
                tail = " ".join(x.strip() for x in err[-3:])
                refused = rc in (126, 127)
                job.add(
                    {
                        "event": "error",
                        "msg": "The system did not allow it (the authentication was cancelled or refused)."
                        if refused
                        else f"The helper stopped with status {rc}. {tail}",
                        "code": rc,
                    }
                )
            for x in err:
                if x.strip() and rc != 0:
                    job.add({"event": "log", "text": x.rstrip(), "level": "warn"})
            job.add({"event": "done", "rc": rc, "ok": rc == 0})
        except Exception as e:  # never leave the page waiting forever
            job.add({"event": "error", "msg": f"could not start the helper: {e}", "code": 1})
            job.add({"event": "done", "rc": 1, "ok": False})
        finally:
            with self.lock:
                self.job_busy = False

    def logo_file(self):
        """The logo of your own the previews and the apply step use: the one staged in this session, else the installed one, else None."""
        for f in (self.logo_staged, Path(os.environ.get("MG_HELPER_ROOT") or "/") / mgconf.LOGO_PATH.lstrip("/")):
            if f.is_file():
                return f
        return None

    def with_logo(self, draft):
        """The draft with LOGO_FILE pointing at the file the previews can read (or empty when there is none): previews draw what Apply would write."""
        f = self.logo_file() if draft["conf"].get("LOGO_FILE") else None
        return {**draft, "conf": {**draft["conf"], "LOGO_FILE": str(f) if f else ""}}

    def apply_request(self, draft, plymouth_cmdline=False):
        clean, errs = mgstate.check_draft(draft)
        if errs:
            raise ValueError("; ".join(errs))
        icons = {}
        for r in clean["overrides"]["entries"]:
            ic = r.get("icon", "")
            if ic.startswith("file:") and (self.staging / ic[5:]).is_file():
                icons[ic[5:]] = base64.b64encode((self.staging / ic[5:]).read_bytes()).decode()
        logo = None
        if (
            clean["conf"].get("LOGO_FILE") and self.logo_staged.is_file()
        ):  # only a picture staged in this session is sent; an installed one stays as it is
            logo = base64.b64encode(self.logo_staged.read_bytes()).decode()
        return {
            "verb": "apply",
            "logo": logo,
            "conf": clean["conf"],
            "overrides": clean["overrides"],
            "icons": icons,
            "plymouth_cmdline": plymouth_cmdline,
        }


def install_kind():
    return "package" if Path("/usr/share/material-grub-src").is_dir() else "source"


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "material-boot-ui"
    protocol_version = "HTTP/1.1"
    app = None

    def log_message(self, fmt, *args):  # quiet: the terminal shows the link, not every request
        if os.environ.get("MG_GUI_DEBUG"):
            sys.stderr.write("gui: " + fmt % args + "\n")

    # ---------------------------------------------------------------- helpers
    def send(self, code, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def fail(self, code, msg):
        self.send(code, {"error": msg})

    def cookie_ok(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "mg" and hmac.compare_digest(v, self.app.token):
                return True
        return False

    def header_ok(self):
        return hmac.compare_digest(self.headers.get("X-MG-Token", ""), self.app.token)

    def host_ok(self):
        return self.headers.get("Host", "") in self.app.hosts

    def origin_ok(self):
        o = self.headers.get("Origin")
        return o is None or o in {f"http://{h}" for h in self.app.hosts}

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("the request is too large (at most 8 MB; a picture can be up to 4 MB)")
        self.body_read = True
        return self.rfile.read(n)

    def drop_body(self):
        """A request refused before its body was read must not leave the body on the connection: the browser reuses it, and the next request would be read from the middle
        of the picture (the page then saw "Unsupported method ('xGET')" on an unrelated call). What is too large to read is dropped with the connection."""
        if getattr(self, "body_read", False):
            return
        self.body_read = True
        try:
            left = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            left = 0
        if left > 16 * MAX_BODY:
            self.close_connection = True
        while left > 0 and not self.close_connection:
            chunk = self.rfile.read(min(left, 1 << 20))
            if not chunk:
                self.close_connection = True
            left -= len(chunk)

    def json_body(self):
        try:
            return json.loads(self.body() or b"{}")
        except ValueError:
            raise ValueError("the request is not valid JSON") from None

    # ---------------------------------------------------------------- dispatch
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")

    def do_OPTIONS(self):  # no CORS: a preflight is always refused
        self.fail(403, "cross-origin requests are not allowed")

    def route(self, method):
        self.body_read = False
        try:
            return self.dispatch(method)
        finally:
            self.drop_body()

    def dispatch(self, method):
        try:
            if not self.host_ok():
                return self.fail(403, "unexpected Host header")
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            path = u.path
            if method == "GET" and path == "/":
                return self.index(q)
            if not (self.cookie_ok() or self.header_ok()):
                return self.fail(403, "not authorised: open the link printed by material-boot ui")
            if method != "GET" and not (self.header_ok() and self.origin_ok()):
                return self.fail(403, "missing or wrong token")
            if method == "GET" and path.startswith("/api/") and not self.origin_ok():
                return self.fail(403, "cross-origin requests are not allowed")
            if method == "GET" and not path.startswith("/api/"):
                return self.static(path)
            fn, groups = ROUTES.get((method, path)), ()
            if fn is None:
                for (m, pat), f in PATTERNS:
                    hit = re.fullmatch(pat, path) if m == method else None
                    if hit:
                        fn, groups = f, hit.groups()
                        break
            if fn is None:
                return self.fail(404, "no such request")
            return fn(self, q, groups)
        except ValueError as e:
            return self.fail(400, str(e))
        except BrokenPipeError:
            return None
        except Exception as e:  # a bug must not kill the server or leak a traceback to the page
            sys.stderr.write(f"gui: {method} {self.path}: {e!r}\n")
            return self.fail(500, "internal error")

    # ---------------------------------------------------------------- pages
    def index(self, q):
        app = self.app
        if q.get("t", [""])[0]:
            if not hmac.compare_digest(q["t"][0], app.token):
                return self.fail(403, "wrong token")
            return self.send(
                302,
                b"",
                "text/plain",
                {
                    "Location": "/"
                    + (
                        "#" + q["view"][0]
                        if re.fullmatch(r"[a-z]{3,12}(:[A-Za-z0-9/_.%-]{1,200})?", q.get("view", [""])[0])
                        else ""
                    ),
                    "Set-Cookie": f"mg={app.token}; HttpOnly; SameSite=Strict; Path=/",
                },
            )
        if not self.cookie_ok():
            return self.send(
                403,
                "<h1>Material Boot</h1><p>Open the link printed in the terminal by <code>material-boot ui</code>.</p>",
                "text/html; charset=utf-8",
            )
        html = (WEB / "index.html").read_text().replace("__MG_TOKEN__", app.token)
        return self.send(200, html, "text/html; charset=utf-8")

    def static(self, path):
        name = path.lstrip("/")
        if name.startswith("fonts/"):
            for d in (
                PKG / "fonts" if PKG else None,
                Path("/usr/share/material-boot/assets/fonts"),
                mgpaths.HERE.parent.parent / "assets/fonts",
            ):
                f = d / name[6:] if d else None
                if f and f.name == "GoogleSansFlex-VF.ttf" and f.is_file():
                    return self.send(200, f.read_bytes(), "font/ttf")
            return self.fail(404, "no such file")
        f = (WEB / name).resolve()
        if WEB.resolve() not in f.parents or not f.is_file() or f.name == "index.html":
            return self.fail(404, "no such file")
        return self.send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")


# -------------------------------------------------------------------- API
@functools.lru_cache(maxsize=1)
def seed_swatches():
    """The seed colours with the accent (primary role) each one gets in the dark and in the light scheme, so a swatch can show what the screen will look like. Without the palette
    library only the seeds are returned and the page draws the seed itself."""
    from .. import seeds as mgseeds

    out = []
    for name, color in mgseeds.SEEDS:
        sw = {"name": name, "color": color}
        try:
            from .. import palette as mgpalette

            sw["dark"] = mgpalette.scheme(color, True)["primary"]
            sw["light"] = mgpalette.scheme(color, False)["primary"]
        except Exception:
            pass
        out.append(sw)
    return out


def api_state(h, q, g):
    h.app.sync_staging()
    st = mgstate.read_state(PKG)
    st["icons"] = sorted({*st["icons"], *(f.name for f in h.app.staging.iterdir() if f.is_file())})
    st["install_kind"] = install_kind()
    st["seeds"] = seed_swatches()
    st["presets"] = [{"name": n, **info} for n, info in mgpresets.listing(cfg_dir() / "overrides.json")]
    return h.send(200, st)


def status_summary():
    """The health of the core and of every part, from the parts' own `doctor` hooks (the same rows as `material-boot core doctor`)."""
    from .. import __version__, plugins
    from ..cli import real_core

    conf = mgconf.load_conf()
    rows = [("ok", "material-boot", f"version {__version__}")]
    found = plugins.discover()
    ctx = plugins.make_ctx(core=real_core())
    for p in found:
        if p.problem:
            rows.append(("FAIL", p.name, f"{p.version}: {p.problem}"))
            continue
        rows.append(("ok", p.name, f"{p.version}  {p.title}"))
        if "doctor" not in p.hooks:
            continue
        r = plugins.call_hook(p, "doctor", ctx)
        if not r.ok:
            rows.append(("FAIL", p.name, str(r.error)))
            continue
        for level, text in r.value or []:
            lv = str(level).lower()
            rows.append(
                (
                    "FAIL"
                    if lv in ("fail", "error")
                    else "warn"
                    if lv.startswith("warn")
                    else "info"
                    if lv == "info"
                    else "ok",
                    p.name,
                    str(text),
                )
            )
    return {
        "installed": any(not p.problem for p in found),
        "version": __version__,
        "style": conf.get("STYLE"),
        "scheme": conf.get("SCHEME"),
        "config": conf,
        "failed": sum(1 for r in rows if r[0] == "FAIL"),
        "warnings": sum(1 for r in rows if r[0] == "warn"),
        "last_error": None,
        "checks": [{"status": s_, "check": w, "detail": x} for s_, w, x in rows],
    }


def api_status(h, q, g):
    return h.send(200, status_summary())


def api_ping(h, q, g):
    h.app.last_ping = time.time()
    return h.send(200, {"ok": True})


def api_preview(h, q, g):
    req = h.json_body()
    draft, errs = mgstate.check_draft(req.get("draft", {}))
    if errs:
        return h.fail(400, "; ".join(errs))
    draft = h.app.with_logo(draft)
    ents, menu, _ = mgstate.entries()
    if not any(e["class"] == req.get("class") for e in ents):
        ents, menu = [e for e in ents], menu
    pv = h.app.previewer_()
    try:
        png = pv.render(
            ents,
            menu,
            draft,
            req.get("class", ""),
            req.get("dark", True) is not False,
            req.get("scale", 0.5),
            req.get("aspect", "16x9"),
            icon_dir=h.app.staging,
        )
    except (KeyError, StopIteration):
        return h.fail(400, "unknown entry")
    return h.send(200, png, "image/png")


def api_icon_upload(h, q, g):
    name = q.get("name", [""])[0]
    if not mgoverrides._icon_ok("file:" + name):
        return h.fail(
            400, "the file name must be letters, digits, - _ . and end in .png .jpg .jpeg .svg .webp .gif or .bmp"
        )
    raw = h.body()
    if not raw or len(raw) > 4 * 1024 * 1024:
        return h.fail(400, "the picture must be between 1 byte and 4 MB")
    if name.lower().endswith(".svg"):
        if b"<svg" not in raw[:65536].lower():
            return h.fail(400, "that is not an SVG file")
    else:
        import io

        from PIL import Image

        try:
            im = Image.open(io.BytesIO(raw))
            im.verify()
            if im.width * im.height > 50_000_000:
                return h.fail(400, "the picture is too large")
        except Exception:
            return h.fail(400, "that is not a readable picture")
    (h.app.staging / name).write_bytes(raw)
    return h.send(200, {"name": name})


def api_logo_upload(h, q, g):
    """A logo of your own: PNG, JPEG or WebP, up to 2 MB. It is decoded and encoded again here (never kept as sent) and staged; Apply writes it."""
    try:
        png = mglogo.sanitize(h.body())
    except mglogo.LogoError as e:
        return h.fail(400, str(e))
    h.app.logo_staged.write_bytes(png)
    return h.send(200, {"ok": True})


def api_logo_get(h, q, g):
    """The logo of your own as the theme draws it ({style: silhouette|colour}, 120 px), or 404 when there is none: it is what the Style page shows."""
    f = h.app.logo_file()
    if f is None:
        return h.fail(404, "no logo of your own")
    style = q.get("style", ["silhouette"])[0]
    if style not in ("silhouette", "colour"):
        return h.fail(400, "unknown style")
    im = mglogo.render(f, 120, style)
    if im is None:
        return h.fail(415, "that picture shows nothing")
    import io

    out = io.BytesIO()
    im.save(out, "PNG")
    return h.send(200, out.getvalue(), "image/png")


def api_icon_get(h, q, g):
    f = h.app.staging / urllib.parse.unquote(g[0])
    if not mgoverrides._icon_ok("file:" + f.name) or not f.is_file():
        return h.fail(404, "no such picture")
    im = mgcustom.load_image(f, 256)
    if im is None:
        return h.fail(415, "cannot read that picture")
    import io

    im.thumbnail((256, 256))
    out = io.BytesIO()
    im.save(out, "PNG")
    return h.send(200, out.getvalue(), "image/png")


def api_palette(h, q, g):
    from .. import palette as mgpalette

    seed = q.get("seed", [""])[0]
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", seed):
        return h.fail(400, "seed must look like #RRGGBB")
    return h.send(200, {"dark": mgpalette.scheme(seed, True), "light": mgpalette.scheme(seed, False)})


def api_glyph(h, q, g):
    name = urllib.parse.unquote(g[0])
    f = PKG / "glyphs" / f"{name}.png" if PKG and re.fullmatch(r"[a-z0-9_-]{1,40}", name) else None
    if f is None or not f.is_file():
        return h.fail(404, "no such icon")
    return h.send(200, f.read_bytes(), "image/png", {"Cache-Control": "max-age=3600"})


def grub_only():
    """The Ventoy pages and the entry preview are Material GRUB's: without it they say so instead of failing."""
    if not mgpaths.use_grub_modules():
        raise ValueError("this needs Material GRUB, which is not installed")


# ---------------------------------------------------------------- Ventoy (written as the user: a mounted stick belongs to them)
def ventoy_path(path):
    grub_only()
    import ventoy_sticks

    raw = str(path or "").strip()
    if not raw:
        raise ValueError("type the folder where the stick is mounted, for example /run/media/you/Ventoy")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ValueError("type the whole path of the stick, starting with /, for example /run/media/you/Ventoy")
    try:
        if not p.exists():
            raise ValueError(
                f"there is no folder {p}. Is the stick plugged in and mounted? Your file manager mounts it when you open it."
            )
        if not p.is_dir():
            raise ValueError(f"{p} is a file. Type the folder of the stick: the one that holds the ventoy folder.")
        if not ventoy_sticks.check(str(p)):
            raise ValueError(
                f"{p} does not look like a Ventoy stick: it has no ventoy folder. Type the top folder of the stick, the one that holds the ventoy folder."
            )
        p = p.resolve()
        vdir = p / "ventoy"
        if vdir.is_dir() and not os.access(vdir, os.W_OK):
            raise ValueError("the stick is read-only for you: remount it or run the GUI with enough permissions")
    except PermissionError:
        raise ValueError(f"you are not allowed to look into {p}") from None
    return p


def api_ventoy_sticks(h, q, g):
    grub_only()
    import ventoy_sticks

    return h.send(200, {"sticks": ventoy_sticks.detect()})


def package_scheme(pkg):
    """The scheme the GRUB package was built with (its scheme.txt: the scenes and images are baked in it), "dark" when it says nothing."""
    try:
        return "light" if (Path(pkg) / "scheme.txt").read_text().strip() == "light" else "dark"
    except OSError:
        return "dark"


def api_ventoy_state(h, q, g):
    grub_only()
    import cmd_ventoy
    import mgrub

    stick = ventoy_path(q.get("path", [""])[0])
    rules = mgrub.load_rules(PKG)
    conf = mgrub.load_conf(str(stick / "ventoy/material-grub.conf"))
    ov, problems = mgoverrides.load(stick / cmd_ventoy.OVERRIDES)
    files = [
        {"path": r, "name": Path(r).name, "key": cmd_ventoy.key_of(Path(r).name, rules)} for r in cmd_ventoy.scan(stick)
    ]
    icons_dir = stick / cmd_ventoy.ICONS
    icons = (
        sorted(f.name for f in icons_dir.iterdir() if f.suffix.lower() in mgoverrides.IMAGE_EXT)
        if icons_dir.is_dir()
        else []
    )
    themes = (
        sorted(d.name[len("material_") :] for d in (stick / cmd_ventoy.THEMES).glob("material_*") if d.is_dir())
        if (stick / cmd_ventoy.THEMES).is_dir()
        else []
    )
    gp = Path(os.environ.get("MATERIAL_GRUB_PKG") or "/usr/share/material-grub")
    avail = sorted(p.name for p in (gp / "res").iterdir()) if (gp / "res").is_dir() else ["1920x1080"]
    warning = ""  # Ventoy's own file that the tool must merge into: said now, not only when Write fails
    try:
        json.loads((stick / "ventoy/ventoy.json").read_text() or "{}")
    except FileNotFoundError:
        pass
    except PermissionError:
        warning = (
            "ventoy/ventoy.json on the stick cannot be read by you, so the theme cannot be written until that is fixed."
        )
    except (ValueError, OSError) as e:
        warning = f"ventoy/ventoy.json on the stick is not strictly valid JSON ({e}). Ventoy itself may accept it; if writing the theme fails, that file is the reason."
    built = package_scheme(gp)
    out_conf = {k: conf[k] for k in VENTOY_CONF}
    # a stick that was themed before the scheme was a choice has no SCHEME line: it was drawn in the scheme the package was built with, so that is what the page shows
    conf_file = stick / "ventoy/material-grub.conf"
    has_scheme = conf_file.is_file() and re.search(r"^\s*SCHEME\s*=", conf_file.read_text(errors="replace"), re.M)
    if not has_scheme:
        out_conf["SCHEME"] = built
    return h.send(
        200,
        {
            "path": str(stick),
            "built_scheme": built,
            "conf": out_conf,
            "own_logo": (stick / cmd_ventoy.LOGOFILE).is_file(),
            "overrides": ov,
            "problems": problems,
            "warning": warning,
            "files": files,
            "icons": icons,
            "installed": themes,
            "resolutions": avail,
            "styles": ["list", "full"],
        },
    )


def api_ventoy_icon(h, q, g):
    stick = ventoy_path(q.get("path", [""])[0])  # first: it puts the GRUB part's modules on the path
    import cmd_ventoy

    name = q.get("name", [""])[0]
    if not mgoverrides._icon_ok("file:" + name):
        return h.fail(400, "the file name must be letters, digits, - _ . and end in a picture extension")
    raw = h.body()
    if not raw or len(raw) > 4 * 1024 * 1024:
        return h.fail(400, "the picture must be between 1 byte and 4 MB")
    if not name.lower().endswith(".svg"):
        import io

        from PIL import Image

        try:
            im = Image.open(io.BytesIO(raw))
            im.verify()
            if im.width * im.height > 50_000_000:
                return h.fail(400, "the picture is too large")
        except Exception:
            return h.fail(400, "that is not a readable picture")
    elif b"<svg" not in raw[:65536].lower():
        return h.fail(400, "that is not an SVG file")
    d = stick / cmd_ventoy.ICONS
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(raw)
    return h.send(200, {"name": name})


def api_ventoy_icon_get(h, q, g):
    stick = ventoy_path(q.get("path", [""])[0])  # first: it puts the GRUB part's modules on the path
    import cmd_ventoy

    name = q.get("name", [""])[0]
    f = stick / cmd_ventoy.ICONS / name
    if not mgoverrides._icon_ok("file:" + name) or not f.is_file():
        return h.fail(404, "no such picture")
    im = mgcustom.load_image(f, 256)
    if im is None:
        return h.fail(415, "cannot read that picture")
    import io

    im.thumbnail((256, 256))
    out = io.BytesIO()
    im.save(out, "PNG")
    return h.send(200, out.getvalue(), "image/png")


VENTOY_CONF = ("STYLE", "SCHEME", "COOKIE", "LOGO", "LOGO_FILE", "LOGO_STYLE", "HINTS", "RAW_NAME", "TIMEOUT", "MODE")


def api_ventoy_logo(h, q, g):
    """A logo of your own for the stick's cookie: decoded and encoded again (see material_boot.logo) and written to the stick, like the icons."""
    stick = ventoy_path(q.get("path", [""])[0])
    import cmd_ventoy

    try:
        png = mglogo.sanitize(h.body())
    except mglogo.LogoError as e:
        return h.fail(400, str(e))
    (stick / cmd_ventoy.LOGOFILE).write_bytes(png)
    return h.send(200, {"ok": True})


def api_ventoy_logo_get(h, q, g):
    stick = ventoy_path(q.get("path", [""])[0])
    import cmd_ventoy

    f = stick / cmd_ventoy.LOGOFILE
    style = q.get("style", ["silhouette"])[0]
    if style not in ("silhouette", "colour"):
        return h.fail(400, "unknown style")
    if not f.is_file():
        return h.fail(404, "no logo of your own on this stick")
    im = mglogo.render(f, 120, style)
    if im is None:
        return h.fail(415, "that picture shows nothing")
    import io

    out = io.BytesIO()
    im.save(out, "PNG")
    return h.send(200, out.getvalue(), "image/png")


def ventoy_req(h):
    req = h.json_body()
    if not isinstance(req, dict):
        raise ValueError("the request is not valid")
    return req


def ventoy_draft(req):
    """The unsaved draft of a request ({draft: {conf, overrides}}), checked: (draft, conf). Raises ValueError, which the page shows, for anything else."""
    import mgrub

    d = req.get("draft") if isinstance(req, dict) else None
    if d is None:
        d = {}
    if not isinstance(d, dict):
        raise ValueError("the settings are not valid")
    draft, errs = mgstate.check_draft({"conf": {}, "overrides": d.get("overrides", {})})
    if errs:
        raise ValueError("; ".join(errs))
    conf = d.get("conf", {})
    if not isinstance(conf, dict) or any(
        k not in VENTOY_CONF or not mgrub._conf_ok(k, str(v)) for k, v in conf.items()
    ):
        raise ValueError("the options are not valid")
    return draft, conf


def api_ventoy_preview(h, q, g):
    """The Ventoy scene of one image as the theme would draw it with the unsaved draft: {path, draft: {conf, overrides}, file}. The real Ventoy tool draws it into a
    scratch folder (a stick with only that one image, in snapshot mode) and the cookie's logo is put on it where the theme puts it. Ventoy draws the list of images itself."""
    grub_only()
    import cmd_ventoy
    import mgrub

    req = ventoy_req(h)
    stick = ventoy_path(req.get("path", ""))
    try:
        scale = min(1.0, max(0.25, float(req.get("scale", 0.8))))
    except (TypeError, ValueError):
        raise ValueError("the scale of the preview must be a number") from None
    draft, conf = ventoy_draft(req)
    rel = (
        req.get("file", "") or "ISO/Fedora-Workstation-44.iso"
    )  # no image on the stick yet: a sample name shows the look
    if req.get("file") and rel not in cmd_ventoy.scan(stick):
        return h.fail(400, "that image is not on the stick")
    gpkg = Path(
        os.environ.get("MATERIAL_GRUB_PKG") or "/usr/share/material-grub"
    )  # the GRUB package the tool draws from (where it installs, else the environment's)
    if not (gpkg / "res").is_dir():
        return h.fail(500, "the theme package is missing")
    # The size drawn: the one chosen on the page, else the first size "Automatic" writes (the display's own when the package was built for it), so the picture is
    # the one the stick gets. Not an invented 1080p: a package built for one ultrawide screen has only scenes of that shape.
    want = str(req.get("res", "auto"))
    m = re.fullmatch(r"(\d{3,4})x(\d{3,4})", want)
    avail = sorted(p.name for p in (gpkg / "res").iterdir())
    res = want if m and 320 <= int(m[1]) <= 7680 and 180 <= int(m[2]) <= 4320 else cmd_ventoy.default_res(avail)[0]
    names = cmd_ventoy.scan(stick)
    if rel not in names:  # a sample (no image on the stick yet)
        names = (
            [rel, "ISO/ubuntu-24.04.iso", "ISO/debian-12.iso", "ISO/archlinux.iso", "ISO/Win11_x64.iso"]
            if not names
            else names
        )
    import io

    from PIL import Image

    from .. import scenes as mgscenes
    from . import ventoy_preview

    try:
        with h.app.vt_lock:  # one drawing at a time: the scratch theme of the last one is kept for the next
            im = ventoy_preview.render(
                stick=stick,
                rel=rel,
                names=names,
                draft=draft,
                conf=conf,
                res=res,
                gpkg=gpkg,
                cv=cmd_ventoy,
                mgrub=mgrub,
                mgoverrides=mgoverrides,
                core_pkg=PKG,
                scenes_mod=mgscenes,
                tool=mgpaths.use_grub_modules() / "material-grub-ventoy",
                env={**os.environ, "MATERIAL_LIB": str(mgpaths.HERE.parent.parent)},
                cache=h.app.vt_cache,
            )
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        return h.fail(500, str(e))
    if scale < 1.0:
        im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
    out = io.BytesIO()
    im.convert("RGB").save(out, "PNG")
    return h.send(200, out.getvalue(), "image/png")


def api_ventoy_apply(h, q, g):
    grub_only()
    import cmd_ventoy
    import mgrub

    req = ventoy_req(h)
    stick = ventoy_path(req.get("path", ""))
    draft, conf = ventoy_draft(req)
    if conf.get("LOGO_FILE") and not (stick / cmd_ventoy.LOGOFILE).is_file():
        return h.fail(400, "the settings name a logo of your own, but none is on the stick: choose a picture first")
    res = str(
        req.get("res", "auto")
    )  # auto: the common sizes and this screen's, the display decides at boot; basic: one plain theme for any screen
    if res not in ("auto", "basic") and not re.fullmatch(r"\d{3,5}x\d{3,5}(,\d{3,5}x\d{3,5})*", res):
        return h.fail(400, "bad resolution")

    def run(emit):
        conf_file, ov_file = stick / "ventoy/material-grub.conf", stick / cmd_ventoy.OVERRIDES
        before = {f: f.read_bytes() if f.is_file() else None for f in (conf_file, ov_file)}

        def put_back():  # a stick that could not be themed keeps the settings it had: nothing half done is left behind
            for f, raw in before.items():
                try:
                    f.write_bytes(raw) if raw is not None else f.unlink(missing_ok=True)
                except OSError:
                    pass

        emit({"event": "step", "n": 1, "total": 3, "msg": "Saving your settings on the stick"})
        try:
            conf_file.parent.mkdir(
                exist_ok=True
            )  # a fresh Ventoy stick has no /ventoy folder until something puts one there
            mgrub.write_conf(conf_file, {k: str(v) for k, v in conf.items()})
            mgoverrides.save(draft["overrides"], ov_file)
        except OSError as e:
            put_back()
            emit({"event": "error", "msg": f"could not write to the stick: {e.strerror or e}"})
            emit({"event": "done", "rc": 1, "ok": False})
            return
        emit({"event": "ok", "msg": "settings saved"})
        emit({"event": "step", "n": 2, "total": 3, "msg": "Drawing the theme and updating ventoy.json"})
        p = subprocess.Popen(
            [
                sys.executable,
                str(mgpaths.use_grub_modules() / "material-grub-ventoy"),
                str(stick),
                *(
                    ["--pkg", os.environ["MATERIAL_GRUB_PKG"]] if os.environ.get("MATERIAL_GRUB_PKG") else []
                ),  # else the GRUB package where it installs
                "--res",
                res,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            env={
                **os.environ,
                "MATERIAL_LIB": str(mgpaths.HERE.parent.parent),
            },  # the GRUB tool finds the core (this very code) there
        )
        lines = []
        with p.stdout:
            for line in p.stdout:
                if line.strip():
                    lines.append(line.strip())
                    emit({"event": "log", "text": line.rstrip(), "level": "info"})
        rc = p.wait()
        if rc != 0:
            put_back()
            # the tool's own words, not a bare "failed": its last line (a warning, or the exception's message) says what went wrong
            why = next((x for x in reversed(lines) if not x.startswith(("File ", "Traceback", "~", "^"))), "")
            if "JSONDecodeError" in why or "PermissionError" in why:
                what = "could not read ventoy/ventoy.json on the stick" + (
                    " (no permission)" if "Permission" in why else " as JSON"
                )
            else:
                what = "failed"
            emit(
                {
                    "event": "error",
                    "msg": f"The Ventoy tool {what}"
                    + (f": {why[:300]}" if why else "")
                    + ". Your settings on the stick are back as they were.",
                    "code": rc,
                }
            )
            emit({"event": "done", "rc": rc, "ok": False})
            return
        emit({"event": "step", "n": 3, "total": 3, "msg": "Done"})
        emit({"event": "ok", "msg": "The stick is themed. Eject it safely before unplugging."})
        emit({"event": "done", "rc": 0, "ok": True})

    try:
        job = h.app.start_callable(run)
    except RuntimeError as e:
        return h.fail(409, str(e))
    return h.send(200, {"job": job.id})


def api_plymouth_preview(h, q, g):
    """A still of the Plymouth boot splash for the unsaved draft: {draft, screen: boot|password|shutdown, size: "1280x720", moving?: true}. With moving (boot only) the answer is JSON {png: base64, indicator: {numbers}}: the picture has no indicator, the page draws it. 404 when the part is not installed."""
    if not mgstate.plymouth_info()["installed"]:
        return h.fail(404, "the Plymouth part is not installed")
    req = h.json_body()
    draft, errs = mgstate.check_draft(req.get("draft", {}))
    if errs:
        return h.fail(400, "; ".join(errs))
    screen, size = req.get("screen", "boot"), req.get("size", "1280x720")
    if screen not in mgplymouth.SCREENS:
        return h.fail(400, "unknown screen")
    try:
        mgplymouth.parse_size(size)
        spec = {} if (req.get("moving") is True and screen == "boot") else None
        png = mgplymouth.still(
            draft, screen, size, icon_dirs=(cfg_icons(), h.app.staging), spec_out=spec, logo=h.app.logo_file()
        )
    except ValueError as e:
        return h.fail(400, str(e))
    except RuntimeError as e:
        return h.fail(500, str(e))
    if spec is not None:  # the still without the indicator and the numbers to draw it moving
        return h.send(200, {"png": base64.b64encode(png).decode("ascii"), "indicator": spec})
    return h.send(200, png, "image/png")


def api_plymouth_run(h, q, g):
    """Apply or remove the boot splash alone: {action: apply|remove, cmdline: bool}, as a job with the usual progress events."""
    req = h.json_body()
    if req.get("action") not in ("apply", "remove"):
        return h.fail(400, "the action must be apply or remove")
    if not mgstate.plymouth_info()["installed"]:
        return h.fail(404, "the Plymouth part is not installed")
    try:
        job = h.app.start_job({"verb": "plymouth", "action": req["action"], "cmdline": req.get("cmdline") is True})
    except RuntimeError as e:
        return h.fail(409, str(e))
    return h.send(200, {"job": job.id})


def cfg_icons():
    """Where the installed pictures for custom entries live (the helper writes them there)."""
    return Path(os.environ.get("MG_HELPER_ROOT") or "/") / "etc/material-grub/icons"


def api_apply(h, q, g):
    req = h.json_body()
    try:
        job = h.app.start_job(h.app.apply_request(req.get("draft", {}), req.get("plymouth_cmdline") is True))
    except RuntimeError as e:
        return h.fail(409, str(e))
    return h.send(200, {"job": job.id})


def api_update_check(h, q, g):
    cur = mgstate.installed_version(PKG) or "0"
    try:
        r = urllib.request.Request(
            RELEASES, headers={"User-Agent": "material-boot-ui", "Accept": "application/vnd.github+json"}
        )
        with urllib.request.urlopen(r, timeout=8) as resp:
            data = json.loads(resp.read(1_000_000))
        latest = str(data.get("tag_name", "")).lstrip("v")
        return h.send(
            200,
            {
                "current": cur,
                "latest": latest,
                "newer": version_tuple(latest) > version_tuple(cur),
                "url": data.get("html_url", ""),
                "notes": str(data.get("body", ""))[:4000],
            },
        )
    except Exception as e:
        return h.send(200, {"current": cur, "error": f"could not reach GitHub ({type(e).__name__})"})


def api_update_run(h, q, g):
    try:
        job = h.app.start_job({"verb": "update"})
    except RuntimeError as e:
        return h.fail(409, str(e))
    return h.send(200, {"job": job.id})


def api_job_events(h, q, g):
    job = h.app.jobs.get(g[0])
    if job is None:
        return h.fail(404, "no such job")
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream")
    h.send_header("Cache-Control", "no-store")
    h.send_header("Transfer-Encoding", "chunked")
    h.end_headers()

    def chunk(data):
        h.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
        h.wfile.flush()

    i = 0
    while True:
        evs, done = job.wait(i)
        for ev in evs:
            chunk(b"data: " + json.dumps(ev).encode() + b"\n\n")
        i += len(evs)
        if done and not evs:
            h.wfile.write(b"0\r\n\r\n")
            h.wfile.flush()
            return None
        if not evs and not done:
            chunk(b": keep-alive\n\n")


def api_preset_save(h, q, g):
    req = h.json_body()
    draft, errs = mgstate.check_draft(req.get("draft", {}))
    if errs:
        return h.fail(400, "; ".join(errs))
    data = mgpresets.make(req.get("name", ""), draft["conf"], draft["overrides"], h.app.staging)
    mgpresets.save(data["name"], cfg_dir() / "overrides.json", data=data)
    return h.send(200, {"name": data["name"]})


def api_preset_load(h, q, g):
    name = urllib.parse.unquote(g[0])
    try:
        data = mgpresets.load(name, cfg_dir() / "overrides.json")
    except (OSError, ValueError):
        return h.fail(404, "no such preset")
    return preset_to_draft(h, data)


def preset_to_draft(h, data):
    clean, errs = mgpresets.validate(data)
    if clean is None:
        return h.fail(400, "; ".join(errs))
    for n, raw in clean["icons"].items():
        (h.app.staging / n).write_bytes(raw)
    return h.send(200, {"name": clean["name"], "draft": {"conf": clean["conf"], "overrides": clean["overrides"]}})


def api_preset_import(h, q, g):
    return preset_to_draft(h, h.json_body())


def api_preset_export(h, q, g):
    name = urllib.parse.unquote(g[0])
    try:
        data = mgpresets.load(name, cfg_dir() / "overrides.json")
    except (OSError, ValueError):
        return h.fail(404, "no such preset")
    return h.send(200, data, headers={"Content-Disposition": f'attachment; filename="{name}.json"'})


def api_preset_delete(h, q, g):
    try:
        mgpresets.delete(urllib.parse.unquote(g[0]), cfg_dir() / "overrides.json")
    except (OSError, ValueError):
        return h.fail(404, "no such preset")
    return h.send(200, {"ok": True})


ROUTES = {
    ("GET", "/api/state"): api_state,
    ("GET", "/api/status"): api_status,
    ("GET", "/api/ping"): api_ping,
    ("GET", "/api/palette"): api_palette,
    ("GET", "/api/ventoy/sticks"): api_ventoy_sticks,
    ("GET", "/api/ventoy/state"): api_ventoy_state,
    ("POST", "/api/ventoy/icon"): api_ventoy_icon,
    ("POST", "/api/ventoy/logo"): api_ventoy_logo,
    ("GET", "/api/ventoy/logo"): api_ventoy_logo_get,
    ("POST", "/api/ventoy/preview"): api_ventoy_preview,
    ("GET", "/api/ventoy/icon"): api_ventoy_icon_get,
    ("POST", "/api/ventoy/apply"): api_ventoy_apply,
    ("POST", "/api/preview"): api_preview,
    ("POST", "/api/plymouth/preview"): api_plymouth_preview,
    ("POST", "/api/plymouth/run"): api_plymouth_run,
    ("POST", "/api/icon"): api_icon_upload,
    ("POST", "/api/logo"): api_logo_upload,
    ("GET", "/api/logo"): api_logo_get,
    ("POST", "/api/apply"): api_apply,
    ("POST", "/api/update/check"): api_update_check,
    ("POST", "/api/update/run"): api_update_run,
    ("POST", "/api/presets/save"): api_preset_save,
    ("POST", "/api/presets/import"): api_preset_import,
}
PATTERNS = [
    (("GET", r"/api/icon/([^/]+)"), api_icon_get),
    (("GET", r"/api/glyph/([^/]+)"), api_glyph),
    (("GET", r"/api/jobs/([0-9a-f]{12})/events"), api_job_events),
    (("POST", r"/api/presets/load/([^/]+)"), api_preset_load),
    (("GET", r"/api/presets/export/([^/]+)"), api_preset_export),
    (("DELETE", r"/api/presets/([^/]+)"), api_preset_delete),
]


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def make_server(port=0, idle=0):
    token = secrets.token_urlsafe(24)
    srv = Server(("127.0.0.1", port), Handler)
    srv.app = Handler.app = App(token, srv.server_address[1], idle)
    return srv


def serve(port=0, idle=120, open_browser=True):
    srv = make_server(port, idle)
    app = srv.app
    url = f"http://127.0.0.1:{app.port}/?t={app.token}"
    print(f"Material Boot editor: {url}")
    print("Leave this terminal open; close the browser tab (or press Ctrl+C here) to stop.", flush=True)
    if open_browser:
        try:
            import webbrowser

            webbrowser.open(url)
        except Exception:
            pass
    if idle:

        def watchdog():
            while True:
                time.sleep(5)
                if time.time() - app.last_ping > idle and not app.job_busy:
                    print("no browser connected for a while: stopping", flush=True)
                    os._exit(0)

        threading.Thread(target=watchdog, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
    return 0
