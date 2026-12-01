"""The editor draws the splash's loading indicator in the browser (web/indicator.js) from the numbers of the Plymouth part. This checks that the JavaScript port gives
the same dots as the part's Python (theme.indicator_dots), on the part's own numbers. Needs node and the part's checkout; skipped without them."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "material_boot/ui/web/indicator.js"
PLY = Path(os.environ.get("MATERIAL_PLYMOUTH_SRC", ROOT.parent / "material-plymouth"))
NODE = shutil.which("node")
DATA = Path(os.environ.get("MATERIAL_DATA", "/tmp/mbdata"))


def part_numbers():
    """(spec, python dots for a few cases) from the part, in a child process so its imports do not touch this one."""
    code = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from material_plymouth import adapter, theme
sys.path.insert(0, sys.argv[2]); import support
c = support.core()
out = []
for style, ind, mode in (("split", "ring", "progress"), ("rail", "ring", "indeterminate"), ("split", "bar", "progress"), ("list", "ring", "progress")):
    conf = dict(c.mgrub.CONF_DEFAULTS, STYLE=style)
    look = adapter.look(conf, dict(c.mgoverrides.DEFAULTS), adapter.parse_os_release(support.FEDORA), height=1080)
    pl = theme.plan(look, 1920, 1080, "full", mode, ind)
    spec = theme.indicator_spec(look, pl)
    g = theme.geometry(look, pl)
    cases = []
    for frac, scale, phase in ((0.0, 0.0, 0.0), (0.3, 1.0, 0.7), (0.97, 0.4, 1.9), (1.0, 0.0, 0.2)):
        s0 = 0.4 * g["L"] if ind == "ring" and frac == 0.97 else 0
        w, t, s = theme.indicator_dots(g, s0, frac * g["L"], scale, phase)
        cases.append({"s0": s0, "len": frac * g["L"], "scale": scale, "phase": phase, "wave": w, "track": t, "stop": s})
    out.append({"spec": json.loads(json.dumps(spec)), "cases": cases, "name": f"{style}/{ind}"})
print(json.dumps(out))
"""
    env = dict(os.environ, MATERIAL_DATA=str(DATA))
    r = subprocess.run(
        [sys.executable, "-c", code, str(PLY), str(PLY / "tests")], capture_output=True, text=True, env=env, timeout=240
    )
    if r.returncode:
        raise RuntimeError(r.stderr[-800:])
    return json.loads(r.stdout)


@unittest.skipUnless(
    NODE and (PLY / "material_plymouth").is_dir() and DATA.is_dir(),
    "needs node, the Plymouth checkout and the shared data",
)
class IndicatorPort(unittest.TestCase):
    def test_the_javascript_gives_the_dots_of_the_python(self):
        data = part_numbers()
        with tempfile.TemporaryDirectory() as td:
            shutil.copy(JS, Path(td) / "indicator.mjs")
            Path(td, "in.json").write_text(json.dumps(data))
            Path(td, "run.mjs").write_text(
                "import {dots} from './indicator.mjs'; import fs from 'fs';\n"
                "const d = JSON.parse(fs.readFileSync(process.argv[2]));\n"
                "console.log(JSON.stringify(d.map(x => x.cases.map(c => dots(x.spec, c.s0, c.len, c.scale, c.phase)))));\n"
            )
            r = subprocess.run(
                [NODE, str(Path(td) / "run.mjs"), str(Path(td) / "in.json")], capture_output=True, text=True, timeout=60
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            js = json.loads(r.stdout)
        for x, got in zip(data, js):
            for c, j in zip(x["cases"], got):
                name = f"{x['name']} len={c['len']:.0f}"
                for part in ("wave", "track"):
                    self.assertEqual(len(c[part]), len(j[part]), f"{name}: number of {part} dots")
                    for a, b in zip(c[part], j[part]):
                        self.assertAlmostEqual(a[0], b[0], delta=0.01, msg=name)
                        self.assertAlmostEqual(a[1], b[1], delta=0.01, msg=name)
                self.assertEqual(c["stop"] is None, j["stop"] is None, f"{name}: the stop dot")
                if c["stop"]:
                    self.assertAlmostEqual(c["stop"][0], j["stop"][0], delta=0.01)
        # the cases are not all empty
        self.assertTrue(any(c["wave"] for x in data for c in x["cases"]))


if __name__ == "__main__":
    unittest.main()
