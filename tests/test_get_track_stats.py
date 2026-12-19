"""Tests for get_track_stats: the playing track's own figures, with and without
the Alternative Play Count plugin."""
# The temp-db + Flask-app scaffolding is intentionally the same as in the
# other database tests; that repetition is what keeps each file standalone.
# pylint: disable=duplicate-code

import os
import sqlite3
import tempfile
import unittest

os.environ.setdefault("LYRION_HOST", "http://localhost:9000")
os.environ.setdefault("DB_DIR", tempfile.mkdtemp())
os.environ.setdefault("DB_PERSIST_DIR", tempfile.mkdtemp())

# The config env vars above must be set before anything imports config.py.
# pylint: disable=wrong-import-position
from flask import Flask

from services.database import get_track_stats


LIBRARY_SCHEMA = """
    CREATE TABLE tracks (id INTEGER, url TEXT, urlmd5 TEXT, audio INTEGER,
                         album INTEGER, lyrics TEXT, added_time INTEGER);
"""
PERSIST_SCHEMA = """
    CREATE TABLE tracks_persistent (url TEXT, urlmd5 TEXT, playcount INTEGER,
                                    lastplayed INTEGER, rating INTEGER, added INTEGER);
"""
APC_SCHEMA = """
    CREATE TABLE alternativeplaycount (urlmd5 TEXT, playCount INTEGER, lastPlayed INTEGER,
                                       skipCount INTEGER, lastSkipped INTEGER);
"""

TRACKS = [
    (1, "file:///music/a.flac", "m1", 1, 1, None, 1000),
    (2, "file:///music/b.flac", "m2", 1, 1, None, 2000),
    (3, "file:///music/c.flac", "m3", 1, 1, None, 3000),
    (4, "spotify://track:x", "m4", 1, 1, None, 4000),
    (5, "file:///music/cover.jpg", "m5", 0, 1, None, 5000),
]
# Track 2 was only skipped: Lyrion bumps its lastplayed, the plugin does not.
# Track 3 lost its persistent row's date, so the library's own one stands in.
PERSISTENT = [
    ("u1", "m1", 7, 900, 0, 100),
    ("u2", "m2", 0, 950, 0, 200),
    ("u3", "m3", 0, None, 0, None),
]
APC_ROWS = [
    ("m1", 6, 800, 2, 850),
    ("m2", 0, None, 1, 950),
]


class TrackStatsTest(unittest.TestCase):
    def setUp(self):
        self.library = self._make_db(LIBRARY_SCHEMA)
        self.persist = self._make_db(PERSIST_SCHEMA)
        self._fill(self.library, "INSERT INTO tracks VALUES (?, ?, ?, ?, ?, ?, ?)", TRACKS)
        self._fill(self.persist, "INSERT INTO tracks_persistent VALUES (?, ?, ?, ?, ?, ?)", PERSISTENT)
        self.app = Flask(__name__)
        self.app.config["DB_PATH"] = self.library
        self.app.config["DB_PERSIST_PATH"] = self.persist

    def tearDown(self):
        os.unlink(self.library)
        os.unlink(self.persist)

    @staticmethod
    def _make_db(schema):
        # Only borrows a unique path from NamedTemporaryFile: the handle is
        # closed right away and the file removed in tearDown (delete=False).
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)  # pylint: disable=consider-using-with
        tmp.close()
        conn = sqlite3.connect(tmp.name)
        conn.executescript(schema)
        conn.commit()
        conn.close()
        return tmp.name

    @staticmethod
    def _fill(path, sql, rows):
        conn = sqlite3.connect(path)
        conn.executemany(sql, rows)
        conn.commit()
        conn.close()

    def _install_apc(self):
        conn = sqlite3.connect(self.persist)
        conn.executescript(APC_SCHEMA)
        conn.executemany("INSERT INTO alternativeplaycount VALUES (?, ?, ?, ?, ?)", APC_ROWS)
        conn.commit()
        conn.close()

    def _stats(self, track_id):
        with self.app.app_context():
            return get_track_stats(track_id)

    def test_reads_the_plugin_counts_and_the_persistent_date_added(self):
        self._install_apc()
        stats = self._stats(1)
        self.assertEqual(stats["track_id"], 1)
        self.assertEqual((stats["playcount"], stats["skipcount"], stats["lastplayed"]), (6, 2, 800))
        self.assertEqual(stats["added"], 100)
        self.assertIsInstance(stats["now"], int)

    def test_a_track_only_skipped_has_no_last_play(self):
        self._install_apc()
        stats = self._stats(2)
        self.assertEqual((stats["playcount"], stats["skipcount"]), (0, 1))
        self.assertIsNone(stats["lastplayed"])

    def test_without_the_plugin_lyrion_counts_and_no_skips(self):
        stats = self._stats(1)
        self.assertEqual((stats["playcount"], stats["skipcount"], stats["lastplayed"]), (7, 0, 900))

    def test_lyrion_bumps_lastplayed_on_a_skip_but_an_unplayed_track_shows_none(self):
        self.assertIsNone(self._stats(2)["lastplayed"])

    def test_falls_back_to_the_library_date_added(self):
        self.assertEqual(self._stats(3)["added"], 3000)

    def test_a_track_without_any_row_counts_zero(self):
        self._fill(self.library, "INSERT INTO tracks VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [(6, "file:///music/new.flac", "m6", 1, 1, None, None)])
        stats = self._stats(6)
        self.assertEqual((stats["playcount"], stats["skipcount"]), (0, 0))
        self.assertIsNone(stats["lastplayed"])
        self.assertIsNone(stats["added"])

    def test_unknown_remote_and_non_audio_tracks_have_no_stats(self):
        self.assertIsNone(self._stats(99))
        self.assertIsNone(self._stats(4))
        self.assertIsNone(self._stats(5))


if __name__ == "__main__":
    unittest.main()
