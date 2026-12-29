"""Compare the plugin's now-playing endpoint with the Flask app's, live, in many player states.

Needs a disposable Lyrion holding the generated music library and two players, plus a Flask app reading it:

    python plugin/t/nowplaying.py --lyrion http://localhost:9010 --flask http://localhost:1911
"""
# pylint: disable=invalid-name,too-many-public-methods,unused-argument

import argparse
import io
import json
import subprocess  # nosec B404 - runs ffmpeg on fixed arguments
import sys
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FLASK_SNAPSHOT_TTL = 2.1
ARTWORK_HOLDER = {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_UNFOLLOWED = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


class _Radio(BaseHTTPRequestHandler):
    """An Icecast-like stream whose in-band metadata announce ARTWORK_HOLDER['url']."""

    interval = 8000

    def log_message(self, *args):  # pylint: disable=arguments-differ
        pass

    def do_GET(self):
        if "art" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(ARTWORK_HOLDER["png"])
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("icy-name", "Test radio")
        self.send_header("icy-br", "128")
        self.send_header("icy-metaint", str(self.interval))
        self.end_headers()
        meta = f"StreamTitle='Radio Artist - Radio Song';StreamUrl='{ARTWORK_HOLDER['url']}';".encode()
        size = (len(meta) + 15) // 16
        block, audio, sent = bytes([size]) + meta.ljust(size * 16, b"\0"), io.BytesIO(ARTWORK_HOLDER["mp3"]), 0
        try:
            while True:
                chunk = audio.read(self.interval)
                if len(chunk) < self.interval:
                    audio.seek(0)
                    continue
                self.wfile.write(chunk + block)
                sent += 1
                if sent > 20:
                    time.sleep(self.interval / 16000)
        except OSError:
            pass


def _ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-v", "error", *args, "-"], check=True, capture_output=True).stdout  # nosec B603 B607


class NowPlayingParity(unittest.TestCase):
    lyrion = flask = ""

    @classmethod
    def setUpClass(cls):
        cls.p1, cls.p2 = sorted(p["playerid"] for p in cls.rpc("", "players", 0, 10)["players_loop"])[:2]
        cls.version = cls.rpc("", "serverstatus", 0, 1)["version"]
        cls.albums = {a["album"]: a["id"] for a in cls.rpc("", "albums", 0, 99, "tags:l")["albums_loop"]}

    @classmethod
    def rpc(cls, player, *command):
        body = json.dumps({"id": 1, "method": "slim.request", "params": [player, list(command)]}).encode()
        with _OPENER.open(cls.lyrion + "/jsonrpc.js", body, timeout=10) as answer:
            return json.load(answer).get("result", {})

    def setUp(self):
        self.pref("pauseTimeout", 300)
        for player in (self.p1, self.p2):
            self.rpc(player, "sync", "-")
            self.rpc(player, "power", 1)
            self.rpc(player, "playlist", "clear")
            self.rpc(player, "playlist", "repeat", 0)
            self.rpc(player, "mixer", "muting", 0)
            self.rpc(player, "mixer", "volume", 40)

    def pref(self, name, value):
        self.rpc("", "pref", f"plugin.lyriondashboard:{name}", value)

    def load(self, player, album, index=0):
        self.rpc(player, "playlistcontrol", "cmd:load", f"album_id:{self.albums[album]}", f"play_index:{index}")
        self.wait_playing(player)

    def wait_playing(self, player):
        for _ in range(50):
            state = self.rpc(player, "status", "-", 1)
            if state.get("mode") == "play" and state.get("time", 0) > 0.3:
                return
            time.sleep(0.1)
        self.fail(f"{player} never started")

    @staticmethod
    def get(url):
        with _OPENER.open(url, timeout=10) as answer:
            return json.load(answer)

    def plugin(self, known="|||", **params):
        params["known"] = known
        return self.get(f"{self.lyrion}/dashboard/now-playing.json?{urllib.parse.urlencode(params)}")

    def compare(self, settled=False, **params):
        """Assert both endpoints agree on every key, value and JSON type, and return the plugin's answer.

        `settled` says that no player changed since the last comparison, so Flask's snapshot is current."""
        if not settled:
            time.sleep(FLASK_SNAPSHOT_TTL)
        expected = self.get(f"{self.flask}/now-playing.json?{urllib.parse.urlencode(params)}")
        expected.pop("lyrics", None)
        key = "|".join("" if expected.get(f) is None else str(expected[f]) for f in ("track_id", "title", "artist", "album"))
        actual = self.plugin(known=key, **params)
        self.assertNotIn("lyrics", actual)

        wanted, given = dict(expected), dict(actual)
        if wanted.get("time") is not None:
            self.assertIsInstance(given["time"], type(wanted["time"]))
            self.assertAlmostEqual(given.pop("time"), wanted.pop("time"), delta=0.35)
        for answer in (wanted, given):
            if answer.get("artwork_url"):
                answer["artwork_url"] = urllib.parse.urlparse(answer["artwork_url"]).path.lstrip("/")
        self.assertEqual(json.dumps(given, sort_keys=True), json.dumps(wanted, sort_keys=True))
        return actual

    def test_nothing_playing(self):
        self.assertEqual(self.compare()["mode"], "stop")

    def test_play_pause_resume_stop(self):
        self.load(self.p1, "Album 20")
        self.assertTrue(self.compare()["playing"])
        self.rpc(self.p1, "pause", 1)
        time.sleep(0.5)
        paused = self.compare()
        self.assertTrue(paused["paused"])
        self.assertEqual(self.plugin()["time"], paused["time"])
        self.rpc(self.p1, "pause", 0)
        self.assertTrue(self.compare()["playing"])
        self.rpc(self.p1, "stop")
        self.assertEqual(self.compare()["mode"], "stop")

    def test_tracks_of_every_shape(self):
        for album, index in (("Album 20", 2), ("Album 21", 1), ("Album 00", 0), ("Album 42", 2)):
            with self.subTest(album=album, index=index):
                self.load(self.p1, album, index)
                answer = self.compare()
                if album == "Album 00":
                    self.assertIsNone(answer["year"])
                # Lyrion 8.5 has no disc subtitle.
                if album == "Album 21" and not self.version.startswith("8."):
                    self.assertEqual(answer["disc_title"], "Bonus disc")

    def test_disc_position(self):
        if "Album 60" not in self.albums:
            self.skipTest("the library has no album of two discs, with two tracks each")
        for index, disc in ((0, 1), (3, 2)):
            self.load(self.p1, "Album 60", index)
            answer = self.compare()
            self.assertEqual((answer["disc"], answer["disc_count"]), (disc, 2))
        self.load(self.p1, "Album 20")
        self.assertIsNone(self.compare()["disc"])

    def test_volume_and_mute(self):
        self.load(self.p1, "Album 20")
        self.rpc(self.p1, "mixer", "volume", 73)
        self.assertEqual(self.compare()["volume"], 73)
        self.rpc(self.p1, "mixer", "muting", 1)
        time.sleep(1)
        muted = self.compare()
        self.assertEqual((muted["volume"], muted["muted"]), (73, True))
        self.rpc(self.p1, "mixer", "muting", 0)
        self.rpc(self.p1, "mixer", "volume", 0)
        self.compare()

    def test_two_players_pin_and_stickiness(self):
        self.load(self.p1, "Album 20", 3)
        self.assertEqual(self.compare()["player_id"], self.p1)
        self.load(self.p2, "Album 21", 3)
        both = self.compare()
        self.assertEqual((both["player_id"], len(both["players"])), (self.p1, 2))
        pinned = self.compare(settled=True, player=self.p2)
        self.assertEqual((pinned["player_id"], pinned["selection_active"]), (self.p2, True))
        self.assertEqual(self.compare(settled=True)["player_id"], self.p1)
        self.assertFalse(self.compare(settled=True, player="02:00:00:00:00:99")["selection_active"])
        self.assertFalse(self.compare(settled=True, player="<junk>")["selection_active"])
        self.rpc(self.p1, "pause", 1)
        time.sleep(0.5)
        self.assertEqual(self.compare()["player_id"], self.p2)
        self.assertTrue(self.compare(settled=True, player=self.p1)["paused"])
        self.rpc(self.p2, "pause", 1)
        time.sleep(0.5)
        self.assertEqual(self.compare()["player_id"], self.p2)

    def test_power_off(self):
        self.load(self.p1, "Album 20", 3)
        self.rpc(self.p1, "power", 0)
        self.assertEqual(self.compare()["players"], [])
        self.rpc(self.p1, "power", 1)
        self.compare()

    def test_sync_group(self):
        self.load(self.p1, "Album 20", 3)
        self.rpc(self.p1, "sync", self.p2)
        time.sleep(2)
        self.assertEqual(len(self.compare()["players"]), 2)
        self.compare(settled=True, player=self.p2)
        self.rpc(self.p2, "pause", 1)
        time.sleep(0.5)
        self.assertEqual([p["paused"] for p in self.compare()["players"]], [True, True])

    def test_pause_expires_without_anyone_polling(self):
        self.load(self.p1, "Album 20", 3)
        self.pref("pauseTimeout", 4)
        self.rpc(self.p1, "pause", 1)
        time.sleep(1)
        self.assertTrue(self.plugin()["paused"])
        time.sleep(3.5)
        self.assertEqual(self.plugin()["players"], [])
        self.rpc(self.p1, "pause", 0)
        time.sleep(0.5)
        self.assertTrue(self.plugin()["playing"])
        self.rpc(self.p1, "pause", 1)
        time.sleep(4.5)
        self.assertEqual(self.plugin()["mode"], "stop")
        self.pref("pauseTimeout", 0)
        self.rpc(self.p1, "pause", 0)
        self.rpc(self.p1, "pause", 1)
        time.sleep(0.3)
        self.assertEqual(self.plugin()["mode"], "stop")

    def test_track_change_shows_at_once(self):
        self.load(self.p1, "Album 20", 0)
        first = self.plugin()["track_id"]
        self.rpc(self.p1, "playlist", "index", "+1")
        self.assertNotEqual(self.plugin()["track_id"], first)

    def test_position_is_live_for_both_players(self):
        self.load(self.p1, "Album 20", 3)
        self.load(self.p2, "Album 21", 3)
        for player in (self.p1, self.p2) * 3:
            shown = self.plugin(player=player)["time"]
            self.assertAlmostEqual(shown, self.rpc(player, "status", "-", 1)["time"], delta=0.05)
            time.sleep(0.4)

    def cover_location(self, player=""):
        try:
            _UNFOLLOWED.open(f"{self.lyrion}/dashboard/cover/remote.jpg?player={player}", timeout=10)
        except urllib.error.HTTPError as error:
            return error.headers.get("Location")
        return None

    def test_remote_stream_and_its_artwork(self):
        ARTWORK_HOLDER["mp3"] = _ffmpeg("-f", "lavfi", "-i", "sine=duration=20", "-b:a", "128k", "-f", "mp3")
        ARTWORK_HOLDER["png"] = _ffmpeg("-f", "lavfi", "-i", "color=red:s=700x700", "-frames:v", "1",
                                        "-f", "image2pipe", "-c:v", "png")
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Radio)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        self.load(self.p2, "Album 20", 3)
        self.assertIsNone(self.cover_location())
        self.rpc(self.p2, "playlist", "clear")

        for name in ("art?b=é 2%2F&a=1.png", "art%20x.jpg", "art"):
            with self.subTest(artwork=name):
                ARTWORK_HOLDER["url"] = f"{base}/{name}"
                self.rpc(self.p1, "playlist", "play", f"{base}/{time.time()}.mp3")
                self.wait_playing(self.p1)
                time.sleep(1)
                answer = self.compare()
                self.assertLess(int(answer["track_id"]), 0)
                self.assertEqual((answer["artist"], answer["title"]), ("Radio Artist", "Radio Song"))
                location = self.cover_location()
                self.assertTrue(location.startswith("../../"), location)
                url = urllib.parse.urljoin(f"{self.lyrion}/dashboard/cover/remote.jpg", location)
                with _UNFOLLOWED.open(url, timeout=10) as image:
                    self.assertTrue(image.headers["Content-Type"].startswith("image/"))

        self.assertEqual(self.cover_location(self.p1), self.cover_location())
        self.assertIsNone(self.cover_location(self.p2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lyrion", default="http://localhost:9010")
    parser.add_argument("--flask", default="http://localhost:1911")
    options, rest = parser.parse_known_args()
    NowPlayingParity.lyrion, NowPlayingParity.flask = options.lyrion, options.flask
    unittest.main(argv=[sys.argv[0], *rest])
