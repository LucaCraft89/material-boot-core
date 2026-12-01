"""material-boot-ui-helper: the only thing the GUI runs as root (through pkexec, see org.material-boot.ui.policy).

It reads ONE JSON request on stdin and prints one JSON event per line on stdout (the same events as `install.sh --progress json`:
step, info, ok, warn, error, log, done). It takes no arguments and no environment: what it may do is the fixed list of verbs below, and every
value is validated again here, because the caller is an unprivileged program.

  apply   {"verb": "apply", "conf": {...}, "overrides": {...}, "icons": {"name.png": "<base64>"}, "logo": "<base64 PNG>"}
          backs up the current files, writes icons, the logo of your own (decoded and encoded again here: never stored as sent), overrides.json and the runtime options, runs `material-boot grub apply`, restores the backup if that fails.
  plymouth {"verb": "plymouth", "action": "apply"|"remove", "cmdline": true|false}
          runs `material-boot plymouth apply|remove` (the optional Plymouth part, when it is installed). Only with "cmdline": true may it edit the kernel command line
          or the mkinitcpio hooks; without it apply passes --no-cmdline.
  update  {"verb": "update"}  updates Material GRUB through the system's package manager (package installs) or reruns the installer (source installs)

Only when NOT running as root (the tests) may MG_HELPER_ROOT point all paths into a scratch directory; as root the environment is ignored.
"""

import base64
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .. import conf as mgrub  # noqa: E402
from .. import logo as mglogo  # noqa: E402
from .. import overrides as mgoverrides  # noqa: E402
from .. import plugins as mgplugins  # noqa: E402


def find_cli():
    """The `material-boot` command the helper runs as root: an absolute path (pkexec's PATH is not the user's)."""
    for c in ("/usr/bin/material-boot", "/usr/local/bin/material-boot"):
        if os.access(c, os.X_OK):
            return c
    return None


TEST = os.geteuid() != 0 and os.environ.get("MG_HELPER_ROOT")
ROOT = Path(os.environ["MG_HELPER_ROOT"]) if TEST else Path("/")
MAX_ICON = 4 * 1024 * 1024
MAX_REQUEST = 64 * 1024 * 1024
CONF_KEYS = (
    "STYLE",
    "COOKIE",
    "LOGO",
    "LOGO_FILE",
    "LOGO_STYLE",
    "HINTS",
    "RAW_NAME",
    "COUNTDOWN",
    "TIMEOUT",
    "PLYMOUTH",
    "PLYMOUTH_BAR",
    "PLYMOUTH_INDICATOR",
    "PLYMOUTH_MOTION",
)
t0 = time.time()


def p(path):
    return ROOT / str(path).lstrip("/")


CONF = p("/etc/material-grub.conf")
OVERRIDES = p("/etc/material-grub/overrides.json")
ICONS = OVERRIDES.parent / "icons"
BACKUPS = p("/var/backups/material-grub")
LOGO = p(mgrub.LOGO_PATH)
APPLY = os.environ.get("MG_HELPER_APPLY") if TEST else find_cli()


def emit(event, **kw):
    print(json.dumps({"event": event, "t": round(time.time() - t0, 1), **kw}), flush=True)


def die(msg, code=1):
    emit("error", msg=msg, code=code)
    emit("done", rc=code, ok=False)
    sys.exit(code)


def run(cmd, label):
    """Run a command, turning its output into log events. Returns its exit status."""
    emit("info", msg=label)
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"
    )
    with proc.stdout:
        for line in proc.stdout:
            if line.strip():
                emit("log", text=line.rstrip(), level="info")
    return proc.wait()


def check_icon(name, raw):
    if not mgoverrides._icon_ok("file:" + name):
        raise ValueError(f"bad icon name {name!r}")
    if len(raw) > MAX_ICON:
        raise ValueError(f"{name} is larger than {MAX_ICON // 1024 // 1024} MB")
    if name.lower().endswith(".svg"):
        head = raw[:4096].lstrip().lower()
        if b"<svg" not in raw[:65536].lower() and not head.startswith(b"<?xml"):
            raise ValueError(f"{name} is not an SVG file")
        return
    try:
        import io

        from PIL import Image

        im = Image.open(io.BytesIO(raw))
        im.verify()
        if im.width * im.height > 50_000_000:
            raise ValueError("picture is too large")
    except ImportError:
        pass  # Pillow is a dependency of the theme tools; without it the picture is checked when it is used
    except Exception as e:
        raise ValueError(f"{name} is not a readable picture ({e})") from None


def backup():
    base = "gui-" + time.strftime("%Y%m%d-%H%M%S")
    BACKUPS.mkdir(parents=True, exist_ok=True)
    for n in range(
        100
    ):  # two applies in the same second must not share a folder: the second would restore the first one's files
        d = BACKUPS / (base if n == 0 else f"{base}-{n}")
        try:
            d.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise OSError("could not make a backup folder")
    for f in (CONF, OVERRIDES):
        if f.is_file():
            shutil.copy2(f, d / f.name)
    if ICONS.is_dir():
        shutil.copytree(ICONS, d / "icons", dirs_exist_ok=True)
    if LOGO.is_file():
        shutil.copy2(LOGO, d / "logo.png")
    return d


def restore(d):
    for f in (CONF, OVERRIDES):
        if (d / f.name).is_file():
            shutil.copy2(d / f.name, f)
        elif f.exists():
            f.unlink()
    if (d / "icons").is_dir():
        shutil.rmtree(ICONS, ignore_errors=True)
        shutil.copytree(d / "icons", ICONS)
    if (d / "logo.png").is_file():
        LOGO.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(d / "logo.png", LOGO)
    elif LOGO.exists():
        LOGO.unlink()


def plymouth_usable():
    """True when the optional Plymouth part is installed and its manifest is valid for this material-grub."""
    try:
        rec = mgplugins.find("plymouth")
    except Exception:
        return False
    return rec is not None and rec.problem is None


def grub_usable():
    """True when the GRUB part is installed and its manifest is valid (a machine with only the splash has no menu to rebuild)."""
    try:
        rec = mgplugins.find("grub")
    except Exception:
        return False
    return rec is not None and rec.problem is None


def plymouth_args(action, cmdline):
    """The `material-boot plymouth ...` words: never --yes unless the person ticked the box that allows editing the kernel command line."""
    if action == "remove":
        return ["plymouth", "remove", "--yes"]
    return ["plymouth", "apply", "--if-changed", "--yes" if cmdline else "--no-cmdline"]


def verb_apply(req):
    conf = req.get("conf", {})
    if not isinstance(conf, dict) or any(k not in CONF_KEYS or not mgrub._conf_ok(k, str(v)) for k, v in conf.items()):
        die("the request has an option that is not allowed")
    ov, errs, _ = mgoverrides.validate(req.get("overrides", {}))
    if errs:
        die("the overrides are not valid: " + "; ".join(errs))
    icons = {}
    for name, b in (req.get("icons") or {}).items():
        try:
            raw = base64.b64decode(b, validate=True)
            check_icon(name, raw)
        except (ValueError, TypeError) as e:
            die(str(e))
        icons[name] = raw
    logo = None
    if req.get("logo"):
        try:
            logo = mglogo.sanitize(base64.b64decode(req["logo"], validate=True))
        except (ValueError, TypeError) as e:  # LogoError is a ValueError
            die("the logo: " + str(e))
    if conf.get("LOGO_FILE") == mgrub.LOGO_PATH and logo is None and not LOGO.is_file():
        die("the settings name a logo of your own, but none was sent and none is installed")
    for r in ov["entries"]:  # every picture a rule points to must exist after this write
        ic = r.get("icon", "")
        if ic.startswith("file:") and ic[5:] not in icons and not (ICONS / ic[5:]).is_file():
            die(f"the picture {ic[5:]} was not sent and is not installed")
    with_ply = plymouth_usable()
    with_grub = grub_usable()
    total = 3 + with_grub + with_ply
    cmdline = req.get("plymouth_cmdline") is True
    emit("step", n=1, total=total, msg="Saving a backup of the current settings")
    b = backup()
    emit("ok", msg=f"backup in {b}")
    emit("step", n=2, total=total, msg="Writing your customisations")
    try:
        if icons:
            ICONS.mkdir(parents=True, exist_ok=True)
            for name, raw in icons.items():
                (ICONS / name).write_bytes(raw)
        if logo is not None:
            LOGO.parent.mkdir(parents=True, exist_ok=True)
            LOGO.write_bytes(logo)
            LOGO.chmod(0o644)
        elif (
            conf.get("LOGO_FILE") == "" and LOGO.exists()
        ):  # the logo of your own was taken out: the picture goes with it
            LOGO.unlink()
        mgoverrides.save(ov, OVERRIDES)
        if conf:
            mgrub.write_conf(CONF, {k: str(v) for k, v in conf.items()})
    except (OSError, ValueError) as e:
        restore(b)
        die(f"could not write the settings ({e}); the previous ones are back")
    emit("ok", msg="settings written")
    n = 3
    if with_grub:
        emit("step", n=n, total=total, msg="Applying to GRUB (rebuilding grub.cfg and the scenes)")
        n += 1
        rc = run([APPLY, "grub", "apply"], "material-boot grub apply") if APPLY else 1
        if rc != 0:
            emit("step", n=total, total=total, msg="Going back to the previous settings")
            restore(b)
            if APPLY:
                run([APPLY, "grub", "apply"], "re-applying the previous settings")
            die("applying failed; your previous settings are back (see the log above)", rc or 1)
    note = ""
    if with_ply:
        # GRUB first, then the boot splash: a Plymouth problem puts Plymouth back by itself and must not undo the menu that was just applied
        emit("step", n=n, total=total, msg="Applying to the Plymouth boot splash (rebuilding the initramfs)")
        rc = run([APPLY, *plymouth_args("apply", cmdline)], "material-boot plymouth apply") if APPLY else 1
        if rc != 0:
            emit(
                "warn",
                msg="The boot menu was updated, but the Plymouth boot splash could not be applied. Plymouth put everything back as it was (see the log above).",
            )
            note = " The boot splash was NOT changed."
        elif not cmdline:
            emit(
                "warn",
                msg="The kernel command line was not edited (you did not allow it), so Plymouth shows only if 'splash' is already on it.",
            )
    emit("step", n=total, total=total, msg="Done")
    emit("ok", msg="Your changes are applied. The new look shows on the next boot." + note)
    emit("done", rc=0, ok=True, elapsed=f"{int(time.time() - t0)}s")


def verb_update(req):
    emit("step", n=1, total=2, msg="Looking for how Material GRUB was installed")
    pkg_mgr = None
    for tool, cmd in (
        ("dnf", ["dnf", "-y", "upgrade", "--refresh", "material-boot-core"]),
        (
            "apt-get",
            ["sh", "-c", "apt-get update && apt-get install -y --only-upgrade material-boot-core"],
        ),
        ("pacman", ["pacman", "-Syu", "--noconfirm", "--needed", "material-boot-core"]),
    ):
        if shutil.which(tool) and installed_by(tool):
            pkg_mgr = (tool, cmd)
            break
    if pkg_mgr is None:
        die("Material GRUB was not installed from a package: update it with git pull and ./install.sh in its folder")
    emit("ok", msg=f"installed with {pkg_mgr[0]}")
    emit("step", n=2, total=2, msg=f"Updating with {pkg_mgr[0]}")
    rc = run(pkg_mgr[1], " ".join(pkg_mgr[1]))
    if rc != 0:
        die("the package manager reported a problem (see the log above); the menu was left as it was", rc)
    emit("ok", msg="updated; the package re-applied the theme")
    emit("done", rc=0, ok=True, elapsed=f"{int(time.time() - t0)}s")


def installed_by(tool):
    q = {
        "dnf": ["rpm", "-q", "material-boot-core"],
        "apt-get": ["dpkg", "-s", "material-boot-core"],
        "pacman": ["pacman", "-Q", "material-boot-core"],
    }[tool]
    return shutil.which(q[0]) is not None and subprocess.run(q, capture_output=True).returncode == 0


def verb_plymouth(req):
    action = req.get("action")
    if action not in ("apply", "remove"):
        die("the Plymouth request must be apply or remove")
    if not plymouth_usable():
        die("the Plymouth part of Material GRUB is not installed")
    emit("step", n=1, total=2, msg="Rebuilding the initramfs" if action == "apply" else "Taking the boot splash out")
    rc = (
        run([APPLY, *plymouth_args(action, req.get("cmdline") is True)], f"material-boot plymouth {action}")
        if APPLY
        else 1
    )
    if rc != 0:
        die("Plymouth reported a problem and put everything back as it was (see the log above)", rc or 1)
    emit("step", n=2, total=2, msg="Done")
    emit("ok", msg="the boot splash is " + ("applied" if action == "apply" else "removed"))
    emit("done", rc=0, ok=True, elapsed=f"{int(time.time() - t0)}s")


VERBS = {"apply": verb_apply, "update": verb_update, "plymouth": verb_plymouth}


def main():
    raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
    if len(raw) > MAX_REQUEST:
        die("the request is too large")
    try:
        req = json.loads(raw)
    except ValueError:
        die("the request is not JSON")
    verb = req.get("verb") if isinstance(req, dict) else None
    if verb not in VERBS:
        die(f"unknown request {verb!r}")
    VERBS[verb](req)
    return 0


if __name__ == "__main__":
    sys.exit(main())
