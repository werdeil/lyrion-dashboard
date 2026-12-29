"""The plugin's page and language choice against the Flask app's, for the same statistics.

Run with `LYRION_SOURCE={Lyrion source tree} python plugin/t/page_test.py`: perl loads
Template Toolkit and JSON::XS from there."""

import importlib.util
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
os.environ["LYRION_HOST"] = "http://lyrion.test:9000"
os.environ.setdefault("LOG_LEVEL", "CRITICAL")

# pylint: disable=wrong-import-position,import-error
from werkzeug.datastructures import LanguageAccept
from werkzeug.http import parse_accept_header

from app import create_app
from i18n import pick_lang

STATS = {
    "apc_available": True,
    "listening_calendar": {"today": "2026-01-02", "start": "2025-12-30", "days": {"2025-12-31": 3, "2026-01-02": 12}},
    "velocity_today": 3, "velocity_today_partial": False, "velocity_30d": 41, "velocity_30d_partial": False,
    "velocity_1year": 1234, "velocity_1year_partial": False,
    "songs_total_plays_apc": 5678, "songs_total_skips_apc": 90,
    "songs_total": 321, "albums_total": 45, "artists_total": 0, "track_artists_total": 60,
    "genres": 7, "rated_songs": 0, "rated_songs_pct": 0, "songs_with_lyrics": 160, "songs_with_lyrics_pct": 49.8,
}
STATS.update({f"songs_{key}": 10 + n for n, key in enumerate(
    ("played_5_plus", "played_2_4", "played_once", "unplayed_apc"))})
STATS.update({f"{who}_{key}": 5 + n for who in ("albums", "artists", "track_artists")
              for n, key in enumerate(("played", "not_fully", "never", "partial", "unplayed",
                                       "fully_played", "partially_played"))})
STATS.update({f"{key}_pct": value + 0.5 for key, value in list(STATS.items())
              if re.match(r"(songs_(played|unplayed)|(albums|artists|track_artists)_(?!total))", key)})
STATS["albums_played_pct"] = 12.0

VARIANTS = {
    "alternative play count": {},
    "lyrion counters": {"apc_available": False, "listening_calendar": None, "songs_total_skips_apc": 0},
    "one partial velocity": {"velocity_1year_partial": True},
    "every velocity partial": {"velocity_1year_partial": True, "velocity_30d_partial": True, "velocity_today_partial": True},
    "markup in a value": {"genres": "<b>\"7'&"},
}

LANGUAGE_TAGS = ("fr", "en", "fr-CA", "en_US", "de", "*", "FR", "french")
WEIGHTS = ("", ";q=1", ";q=0.8", "; q=0.8", ";q=0", ";q=2", ";q=x", ";q=-1", ";Q=0.3", ";q=1.000", ";q=.5", ";q=")


class _Dom(HTMLParser):
    """Flattens a page to comparable events, embedded JSON decoded and whitespace collapsed."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.events = []
        self._json = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self._json = ("type", "application/json") in attrs
        self.events.append((tag, sorted((name, _attribute(name, value)) for name, value in attrs)))

    def handle_endtag(self, tag):
        self._json = False
        self.events.append(("/" + tag,))

    def handle_data(self, data):
        if self._json:
            self.events.append(json.loads(data))
        elif data.strip():
            self.events.append(_number(" ".join(data.split())))


# Python prints a whole percentage as 12.0, Perl and the page's own refresh as 12.
def _number(text):
    return re.sub(r"\b(\d+)\.0\b", r"\1", text)


def _attribute(name, value):
    if name in ("href", "src", "data-fallback"):
        value = re.sub(r"^/static/", "static/", value)
        return re.sub(r"^http://lyrion\.test:9000/material/$", "../material/", value)
    if name == "data-lyrion-host":
        return ""
    return _number(value or "")


def _load_build():
    spec = importlib.util.spec_from_file_location("plugin_build", REPO / "plugin" / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DevBuildTest(unittest.TestCase):
    def test_shares_no_name_with_the_released_plugin(self):
        with tempfile.TemporaryDirectory() as directory:
            target = _load_build().build(Path(directory) / "LyrionDashboardDev", dev=True)
            texts = {path.relative_to(target): path.read_text(encoding="utf-8")
                     for path in target.rglob("*") if path.suffix in (".pm", ".html", ".xml", ".txt")}
            for path, text in texts.items():
                self.assertNotRegex(text, r"(?i)lyriondashboard(?!dev)|(?<!lyrion)/dashboard(?!-dev)", path)
            self.assertIn("\tEN\tLyrion Dashboard (dev)\n", texts[Path("strings.txt")])
            self.assertTrue((target / "HTML/EN/plugins/LyrionDashboardDev/settings/basic.html").is_file())


@unittest.skipUnless(os.environ.get("LYRION_SOURCE"), "LYRION_SOURCE names no Lyrion source tree")
class PageTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        cls.addClassCleanup(directory.cleanup)
        cls.lib = directory.name
        _load_build().build(Path(cls.lib) / "Plugins" / "LyrionDashboard")
        cls.flask = create_app().test_client()

    def _plugin(self, jobs):
        run = subprocess.run(["perl", str(Path(__file__).with_name("page_render.pl")), self.lib],
                             input=json.dumps(jobs), capture_output=True, text=True, check=False)
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        return json.loads(run.stdout)

    def _flask(self, language, stats):
        with patch("routes.nowplaying.get_stats", return_value=stats):
            return self.flask.get("/", headers={"Accept-Language": language}).get_data(as_text=True)

    def test_same_dom(self):
        cases = list(itertools.product(("fr", "en"), VARIANTS))
        pages = self._plugin([{"language": lang, "stats": STATS | VARIANTS[name], "material": 1} for lang, name in cases])
        for (lang, name), page in zip(cases, pages):
            with self.subTest(lang=lang, stats=name):
                self.assertEqual(_Dom(page).events, _Dom(self._flask(lang, STATS | VARIANTS[name])).events)

    def test_every_statistic_of_the_page_is_exercised(self):
        used = set(re.findall(r"\bstats\.(?!json\b)(\w+)", (REPO / "templates" / "nowplaying.html").read_text(encoding="utf-8")))
        self.assertLessEqual(used, set(STATS))

    def test_unavailable_library_renders_dashes(self):
        page, = self._plugin([{"language": "en", "stats": None}])
        self.assertIn('<span data-stat="genres">—</span>', page)
        self.assertIn('<script id="calendar-data" type="application/json">null</script>', page)

    def test_embedded_json_cannot_close_its_script(self):
        stats = STATS | {"listening_calendar": {"today": "</script><!--&'"}}
        page, = self._plugin([{"language": "en", "stats": stats}])
        self.assertNotIn("</script><!--", page)
        self.assertIn(r"\u003c/script\u003e\u003c!--\u0026\u0027", page)

    def test_without_material_links_to_the_server_root(self):
        page, = self._plugin([{"language": "en", "stats": STATS, "material": 0}])
        self.assertNotIn("material/", page)
        self.assertEqual(page.count('href="../"'), 3)

    def test_language_matches_werkzeug(self):
        weighted = [tag + weight for tag in LANGUAGE_TAGS for weight in WEIGHTS]
        headers = ["", ",", " , fr", "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7", "fr;level=1", "fr-CA;level=1;q=0.5, en;q=0.4"]
        headers += weighted + [", ".join(pair) for pair in itertools.product(weighted, repeat=2)]
        headers += [",".join(triple) for triple in itertools.product(
            [tag + weight for tag in LANGUAGE_TAGS for weight in ("", ";q=0.8", ";q=0")], repeat=3)]
        picked = self._plugin([{"pick": header} for header in headers])
        expected = [pick_lang(parse_accept_header(header, LanguageAccept)) for header in headers]
        self.assertEqual([case for case in zip(headers, picked, expected) if case[1] != case[2]], [])


if __name__ == "__main__":
    unittest.main()
