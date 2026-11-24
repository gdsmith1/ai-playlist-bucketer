import hashlib
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from bucketer.dashboard import analyze, render
from bucketer.dashboard.render import STATIC, THEMES

MONOKAI_SHA256 = "f32056e57355759219b6235cad361e3c9a95577183a79f99645ebfcb03f7117d"  # pre-Aero style.css; see static/THEMES.md
ORIGINAL_ORDER = ["h1", 'id="stats"', 'id="tabs"', 'id="panel-recommended"', 'id="panel-selected"', 'id="panel-playlist"']


class ThemeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = render(analyze([], None), {})

    def test_monokai_stylesheet_is_frozen(self):
        self.assertEqual(hashlib.sha256((STATIC / "monokai.css").read_bytes()).hexdigest(), MONOKAI_SHA256)

    def test_every_theme_has_a_stylesheet_and_default_is_enabled(self):
        for i, theme in enumerate(THEMES):
            tag = re.search(rf'<style id="theme-{theme["key"]}"([^>]*)>', self.html)
            self.assertIsNotNone(tag, theme["key"])
            self.assertEqual("media" not in tag.group(1), i == 0)
        self.assertIn(f'data-theme="{THEMES[0]["key"]}"', self.html)
        self.assertIn("Frutiger Aero", self.html)

    def test_dom_keeps_original_order(self):
        body = self.html[self.html.index("<main>") :]
        positions = [body.index(marker) for marker in ORIGINAL_ORDER]
        self.assertEqual(positions, sorted(positions))

    def test_theme_only_values_are_registered_themes(self):
        keys = {t["key"] for t in THEMES}
        sources = [self.html] + [p.read_text() for p in Path(STATIC, "sections").glob("*.js")]
        used = set(re.findall(r'data-theme-only="(\w+)"', sources[0])) | set(re.findall(r'themeOnly="(\w+)"', " ".join(sources)))
        self.assertTrue(used and used <= keys, used)

    def test_aero_only_chrome_is_marked(self):
        self.assertRegex(self.html, r'id="scenery" data-theme-only="aero"')
        self.assertRegex(self.html, r'id="homebtn" class="startorb" data-theme-only="aero"')
        self.assertIn('themeOnly="aero"', (STATIC / "sections" / "fx.js").read_text())

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_every_theme_defines_the_same_keys(self):
        script = (
            (STATIC / "themes.js").read_text()
            + ";console.log(JSON.stringify(Object.fromEntries(Object.entries(THEME_VALUES).map(([k, v]) => [k, Object.keys(v).sort()]))))"
        )
        prelude = "const el=()=>null,document={documentElement:{dataset:{}}};"
        out = subprocess.run(["node", "-e", prelude + script], capture_output=True, text=True, check=True).stdout
        keys = json.loads(out)
        self.assertEqual(set(keys), {t["key"] for t in THEMES})
        self.assertEqual(keys["aero"], keys["monokai"])

    def test_no_theme_branching_in_section_scripts(self):
        for path in Path(STATIC, "sections").glob("*.js"):
            if path.name != "theme.js":
                self.assertNotRegex(path.read_text(), r"dataset\.theme\b", path.name)


if __name__ == "__main__":
    unittest.main()
