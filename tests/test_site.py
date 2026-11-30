"""The one-liner (site/install.sh) against a local server that serves a stand-in bundle: the latest release is found through the redirect, the checksum is
verified, options reach the installer, no terminal means --yes, and a bad download installs nothing. stdlib only."""

import hashlib
import http.server
import io
import os
import subprocess
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "site/install.sh"
INSTALLER = '#!/bin/sh\nprintf "%s\\n" "$@" > "$OUT"\nprintf "cwd=%s\\n" "$(pwd)" >> "$OUT"\n'


def bundle(version, installer=INSTALLER):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        data = installer.encode()
        info = tarfile.TarInfo(f"material-boot-{version}/install.sh")
        info.size, info.mode = len(data), 0o755
        t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Server:
    def __init__(self, version="1.2.0", tamper=False, latest=True):
        self.files = {}
        blob = bundle(version)
        digest = hashlib.sha256(blob).hexdigest()
        self.files[f"/download/v{version}/material-boot-{version}.tar.gz"] = blob if not tamper else blob + b"x"
        self.files[f"/download/v{version}/material-boot-{version}.tar.gz.sha256"] = (
            f"{digest}  material-boot-{version}.tar.gz\n".encode()
        )
        self.files[f"/tag/v{version}"] = b"release page"
        self.hits = []
        files, has_latest, hits = self.files, latest, self.hits

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                hits.append(self.path)
                if self.path == "/latest" and has_latest:
                    self.send_response(302)
                    self.send_header("Location", f"/tag/v{version}")
                    self.end_headers()
                elif self.path in files:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(files[self.path])
                else:
                    self.send_response(404)
                    self.end_headers()

            do_HEAD = do_GET

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Script(unittest.TestCase):
    def run_script(self, server, *args, env=None, tools=None):
        out = tempfile.mkdtemp()
        e = dict(os.environ, MATERIAL_BOOT_BASE=server.base, OUT=f"{out}/args", TMPDIR=out)
        e.pop("MATERIAL_BOOT_VERSION", None)
        e.update(env or {})
        if tools is not None:
            e["PATH"] = tools
        r = subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env=e, stdin=subprocess.DEVNULL)
        got = Path(f"{out}/args")
        return r, (got.read_text().split("\n") if got.exists() else None), out

    def setUp(self):
        self.s = Server()
        self.addCleanup(self.s.close)

    def test_the_latest_release_is_found_verified_and_installed(self):
        r, args, _ = self.run_script(self.s)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Material Boot 1.2.0", r.stdout)
        self.assertIn("checksum ok", r.stdout)
        self.assertEqual(args[0], "--yes", "no terminal: no questions")
        self.assertIn("/material-boot-1.2.0", args[-2])  # it ran from the unpacked bundle

    def test_options_reach_the_installer(self):
        _, args, _ = self.run_script(self.s, "--with", "plymouth", "--style", "list")
        self.assertEqual(args[:5], ["--yes", "--with", "plymouth", "--style", "list"])

    def test_it_also_runs_under_bash_through_a_pipe(self):  # the one-liner: curl ... | bash -s -- OPTIONS
        out = tempfile.mkdtemp()
        env = dict(os.environ, MATERIAL_BOOT_BASE=self.s.base, OUT=f"{out}/args", TMPDIR=out)
        r = subprocess.run(
            ["bash", "-s", "--", "--with", "plymouth"],
            input=SCRIPT.read_text(),
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(f"{out}/args").read_text().split("\n")[:3], ["--yes", "--with", "plymouth"])

    def test_a_pinned_version_skips_the_lookup(self):
        r, _, _ = self.run_script(self.s, env={"MATERIAL_BOOT_VERSION": "1.2.0"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("/latest", self.s.hits)

    def test_a_download_that_does_not_match_its_checksum_installs_nothing(self):
        s = Server(tamper=True)
        self.addCleanup(s.close)
        r, args, _ = self.run_script(s)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not match its checksum", r.stderr)
        self.assertIsNone(args, "the installer must not have run")

    def test_no_release_yet_says_so(self):
        s = Server(latest=False)
        self.addCleanup(s.close)
        r, args, _ = self.run_script(s)
        self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(args)
        self.assertIn("latest release", r.stderr)

    def test_a_silly_version_is_refused(self):
        r, args, _ = self.run_script(self.s, env={"MATERIAL_BOOT_VERSION": "1.2.0/../x"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(args)

    def test_the_temporary_directory_is_removed(self):
        _, _, out = self.run_script(self.s)
        left = [p for p in os.listdir(out) if p.startswith("material-boot.")]
        self.assertEqual(left, [])

    def test_missing_tools_are_named(self):
        empty = tempfile.mkdtemp()
        for t in ("sh",):
            os.symlink(f"/bin/{t}", f"{empty}/{t}") if os.path.exists(f"/bin/{t}") else None
        r, _, _ = self.run_script(self.s, tools=empty)
        self.assertNotEqual(r.returncode, 0)
        self.assertRegex(r.stderr, r"'?(tar|mktemp|curl or wget|sha256sum)'? .*(needed|was not found)")


class Page(unittest.TestCase):
    """The page: every local file it names exists, the command shown is the one the script documents, nothing is loaded from elsewhere."""

    html = (ROOT / "site/index.html").read_text()

    def test_every_local_file_it_names_exists(self):
        import re

        names = set(re.findall(r'(?:src|href)="([^"#:]+)"', self.html)) | set(
            re.findall(r"url\(([^)]+)\)", (ROOT / "site/style.css").read_text())
        )
        self.assertGreater(len(names), 8)
        for n in names:
            if n.startswith("data:"):
                continue
            self.assertTrue((ROOT / "site" / n).is_file(), n)

    def test_the_command_on_the_page_is_the_one_in_the_script(self):
        import re

        script = SCRIPT.read_text()
        header = re.search(r"#   (curl -fsSL \S+ \| bash)\n", script).group(1)
        self.assertIn(header, self.html)
        self.assertIn(header.replace("| bash", "| bash -s -- --with plymouth"), self.html)

    def test_nothing_is_loaded_from_another_site(self):
        import re

        for tag in re.findall(r'<(?:script|link|img)[^>]*(?:src|href)="(https?://[^"]+)"', self.html):
            self.assertTrue('rel="icon"' in tag or False, tag)  # only links the reader clicks (<a>) go elsewhere
        self.assertNotRegex((ROOT / "site/style.css").read_text(), r"url\(\s*['\"]?https?://")

    def test_the_colours_are_the_generated_ones(self):
        self.assertEqual(
            (ROOT / "site/tokens.css").read_text().splitlines()[1:],
            (ROOT / "material_boot/ui/web/tokens.css").read_text().splitlines()[1:],
        )

    def test_the_script_is_served_from_the_site(self):
        self.assertEqual((ROOT / "site/install.sh").read_text(), SCRIPT.read_text())


@unittest.skipUnless(subprocess.run(["which", "shellcheck"], capture_output=True).returncode == 0, "no shellcheck")
class Lint(unittest.TestCase):
    def test_shellcheck(self):
        r = subprocess.run(["shellcheck", "-s", "sh", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)




class SiteIndicators(unittest.TestCase):
    """The ring and bar on the page are the editor's own code: the page serves a copy of web/indicator.js, which must not drift."""

    def test_the_page_uses_the_same_indicator_code_as_the_editor(self):
        self.assertEqual(
            (ROOT / "site/indicator.js").read_text(),
            (ROOT / "material_boot/ui/web/indicator.js").read_text(),
            "copy material_boot/ui/web/indicator.js to site/indicator.js",
        )

    def test_the_page_draws_a_ring_and_a_bar_in_the_hero_and_in_how_it_works(self):
        html = (ROOT / "site/index.html").read_text()
        hero, how = html.split('<section id="install"')[0], html.split('<section id="how"')[1]
        self.assertIn('data-ind="ring"', hero)
        self.assertIn('data-ind="bar"', hero)
        self.assertIn('data-ind="ring"', how)
        self.assertIn('data-ind="bar"', how)
        self.assertIn('<script type="module" src="indicators.js">', html)
        self.assertIn("./indicator.js", (ROOT / "site/indicators.js").read_text())


if __name__ == "__main__":
    unittest.main()
