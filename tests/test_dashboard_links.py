import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from bucketer.dashboard import analyze, render
from bucketer.dashboard.analysis import lastfm_names
from bucketer.dashboard.render import STATIC
from tests.test_dashboard_data import pair


def run_app_js(names: dict, expression: str):
    """Evaluate `expression` after app.js with `D.lastfm_names = names`; DOM-free helpers only."""
    app = (STATIC / "app.js").read_text().replace("/*DATA*/null", json.dumps({"lastfm_names": names}))
    script = "const tv=()=>false,document={};" + app + ";console.log(JSON.stringify(" + expression + "))"
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)


NO_NAMES = {"artist": {}, "album": {}}


class LastfmNamesTest(unittest.TestCase):
    def test_maps_only_names_that_differ_from_the_lookup(self):
        albums = [
            {"artist": "Kyuss", "album": "Welcome to Sky Valley"},
            {"artist": "Daft Punk feat. Pharrell Williams", "album": "Random Access Memories (Deluxe Edition)"},
            {"artist": "Someone", "album": "Unknown Album"},
        ]
        songs = [{"artist": "Sleep; Matt Pike"}, {"artist": "Kyuss"}]
        self.assertEqual(
            lastfm_names(albums, songs),
            {
                "artist": {"Daft Punk feat. Pharrell Williams": "Daft Punk", "Sleep; Matt Pike": "Sleep"},
                "album": {"Random Access Memories (Deluxe Edition)": "Random Access Memories", "Unknown Album": ""},
            },
        )

    def test_analysis_carries_the_names(self):
        a = analyze([pair("A & B", "X [Remastered]", album_tags=[("t", 100)])])
        self.assertEqual(a["lastfm_names"], {"artist": {"A & B": "A"}, "album": {"X [Remastered]": "X"}})
        self.assertEqual(analyze([])["lastfm_names"], NO_NAMES)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class CatalogueUrlTest(unittest.TestCase):
    def test_encodes_like_lastfm_canonical_urls(self):
        # canonical URLs as served by last.fm (checked 2026-12-21)
        cases = {
            "Guns N' Roses": "Guns+N%27+Roses",
            "AC/DC": "AC%2FDC",
            "+44": "%252B44",
            "Simon & Garfunkel": "Simon+%26+Garfunkel",
            "Sigur Rós": "Sigur+R%C3%B3s",
            "Earth, Wind & Fire": "Earth%2C+Wind+%26+Fire",
            "Sunn O)))": "Sunn+O%29%29%29",
            "!!!": "%21%21%21",
            "100% Fun": "100%25+Fun",
        }
        out = run_app_js(NO_NAMES, "Object.keys(" + json.dumps(cases) + ").map(n=>lfmUrl(n))")
        self.assertEqual(out, ["https://www.last.fm/music/" + v for v in cases.values()])

    def test_album_urls_use_lookup_names_and_skip_unknown_albums(self):
        names = {"artist": {"Daft Punk feat. X": "Daft Punk"}, "album": {"RAM (Deluxe Edition)": "RAM", "Unknown Album": ""}}
        out = run_app_js(
            names,
            '[lfmUrl("Daft Punk feat. X"),lfmUrl("Daft Punk feat. X","RAM (Deluxe Edition)"),lfmUrl("AC/DC","Back in Black"),'
            'lfmUrl("Sigur Rós","( )"),lfmUrl("A","Unknown Album"),lfmUrl("","x")]',
        )
        self.assertEqual(
            out,
            [
                "https://www.last.fm/music/Daft+Punk",
                "https://www.last.fm/music/Daft+Punk/RAM",
                "https://www.last.fm/music/AC%2FDC/Back+in+Black",
                "https://www.last.fm/music/Sigur+R%C3%B3s/%28+%29",
                None,
                None,
            ],
        )

    def test_names_that_shadow_object_properties_are_plain_names(self):
        self.assertEqual(
            run_app_js(NO_NAMES, '[lfmUrl("constructor"),lfmUrl("toString","__proto__")]'),
            [
                "https://www.last.fm/music/constructor",
                "https://www.last.fm/music/toString/__proto__",
            ],
        )


class SectionLinksTest(unittest.TestCase):
    def test_names_in_tables_are_links_not_plain_text(self):
        for path in Path(STATIC, "sections").glob("*.js"):
            self.assertNotRegex(path.read_text(), r"textContent:\w+\.(artist|album|ar)\b", path.name)

    def test_link_style_is_shared_and_monokai_css_untouched(self):
        html = render(analyze([]), {})
        shared = re.search(r"<style>/\* shared by every theme.*?</style>", html, re.DOTALL).group(0)
        self.assertIn("a.lfm{color:inherit", shared)
        self.assertNotIn("lfm", (STATIC / "monokai.css").read_text())


if __name__ == "__main__":
    unittest.main()
