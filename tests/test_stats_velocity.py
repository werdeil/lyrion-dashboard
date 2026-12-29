"""Tests for the listening velocity (today, the last 30 days and 12 months): plays
from the Alternative Play Count history when it exists, otherwise tracks by
their last genuine play."""
# The temp-db + Flask-app scaffolding is intentionally the same as in the
# other database tests; that repetition is what keeps each file standalone.
# pylint: disable=duplicate-code

import os
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime

os.environ.setdefault("LYRION_HOST", "http://localhost:9000")
os.environ.setdefault("DB_DIR", tempfile.mkdtemp())
os.environ.setdefault("DB_PERSIST_DIR", tempfile.mkdtemp())

# The config env vars above must be set before anything imports config.py.
# pylint: disable=wrong-import-position
from flask import Flask

from services.database import _compute_stats  # pylint: disable=protected-access


LIBRARY_SCHEMA = """
    CREATE TABLE tracks (id INTEGER, url TEXT, urlmd5 TEXT, audio INTEGER,
                         album INTEGER, lyrics TEXT);
    CREATE TABLE albums (id INTEGER, artwork TEXT);
    CREATE TABLE contributor_track (contributor INTEGER, track INTEGER, role INTEGER);
    CREATE TABLE genres (id INTEGER);
"""
PERSIST_SCHEMA = """
    CREATE TABLE tracks_persistent (url TEXT, urlmd5 TEXT, playcount INTEGER,
                                    lastplayed INTEGER, rating INTEGER);
    CREATE TABLE alternativeplaycount (urlmd5 TEXT, playCount INTEGER, lastPlayed INTEGER,
                                       skipCount INTEGER, lastSkipped INTEGER);
"""
HISTORY_SCHEMA = """
    CREATE TABLE play_history (id INTEGER PRIMARY KEY, url TEXT, urlmd5 TEXT,
                               played INTEGER, client_id TEXT);
"""

DAY = 86400
NOW = int(time.time())
RECENT, MONTHS_AGO, LONG_AGO = NOW - 2 * DAY, NOW - 100 * DAY, NOW - 400 * DAY

TRACKS = [(i, f"u{i}", f"m{i}", 1, 1, None) for i in (1, 2, 3)]
# Track 2 was only skipped: Lyrion bumps its lastplayed, the plugin does not.
PERSISTENT = [
    ("u1", "m1", 2, RECENT, 0),
    ("u2", "m2", 0, RECENT, 0),
    ("u3", "m3", 1, MONTHS_AGO, 0),
]
APC_ROWS = [
    ("m1", 2, RECENT, 0, None),
    ("m2", 0, None, 1, RECENT),
    ("m3", 1, MONTHS_AGO, 0, None),
    ("removed-from-library", 4, RECENT, 0, None),
]
HISTORY = [
    ("m1", RECENT),
    ("m1", RECENT - 3600),
    ("m1", RECENT - 7200),
    ("stream-not-in-library", RECENT),
    ("m1", MONTHS_AGO),
    ("m1", LONG_AGO),
]


class VelocityTest(unittest.TestCase):
    def setUp(self):
        self.library = self._make_db(LIBRARY_SCHEMA)
        self.persist = self._make_db(PERSIST_SCHEMA)
        self.history = self._make_db(HISTORY_SCHEMA)
        conn = sqlite3.connect(self.library)
        conn.executemany("INSERT INTO tracks VALUES (?, ?, ?, ?, ?, ?)", TRACKS)
        conn.execute("INSERT INTO albums VALUES (1, 'ca')")
        conn.commit()
        conn.close()
        conn = sqlite3.connect(self.persist)
        conn.executemany("INSERT INTO tracks_persistent VALUES (?, ?, ?, ?, ?)", PERSISTENT)
        conn.executemany("INSERT INTO alternativeplaycount VALUES (?, ?, ?, ?, ?)", APC_ROWS)
        conn.commit()
        conn.close()
        conn = sqlite3.connect(self.history)
        conn.executemany("INSERT INTO play_history (urlmd5, played) VALUES (?, ?)", HISTORY)
        conn.commit()
        conn.close()

        self.app = Flask(__name__)
        self.app.config["DB_PATH"] = self.library
        self.app.config["DB_PERSIST_PATH"] = self.persist
        self.app.config["APC_HISTORY_PATH"] = self.history

    def tearDown(self):
        for path in (self.library, self.persist, self.history):
            if os.path.exists(path):
                os.unlink(path)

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

    def _velocity(self):
        with self.app.app_context():
            stats = _compute_stats()
        return stats["velocity_30d"], stats["velocity_1year"]

    def _partial(self):
        with self.app.app_context():
            stats = _compute_stats()
        return stats["velocity_30d_partial"], stats["velocity_1year_partial"]

    def _today(self):
        with self.app.app_context():
            stats = _compute_stats()
        return stats["velocity_today"], stats["velocity_today_partial"]

    def _edit_history(self, sql, *params):
        conn = sqlite3.connect(self.history)
        conn.execute(sql, params)
        conn.commit()
        conn.close()

    def test_counts_plays_from_the_history(self):
        self.assertEqual(self._velocity(), (4, 5))

    def test_a_history_covering_both_windows_is_exact(self):
        self.assertEqual(self._partial(), (False, False))

    def test_a_younger_history_adds_a_floor_for_the_time_before_it(self):
        self._edit_history("DELETE FROM play_history WHERE played = ?", LONG_AGO)
        conn = sqlite3.connect(self.library)
        conn.execute("INSERT INTO tracks VALUES (4, 'u4', 'm4', 1, 1, NULL)")
        conn.commit()
        conn.close()
        conn = sqlite3.connect(self.persist)
        conn.execute("INSERT INTO alternativeplaycount VALUES ('m4', 3, ?, 0, NULL)", (NOW - 200 * DAY,))
        conn.commit()
        conn.close()
        self.assertEqual(self._velocity(), (4, 6))
        self.assertEqual(self._partial(), (False, True))

    def test_an_empty_history_falls_back_to_a_floor_for_both_windows(self):
        self._edit_history("DELETE FROM play_history")
        self.assertEqual(self._velocity(), (1, 2))
        self.assertEqual(self._partial(), (True, True))

    def test_without_the_history_counts_tracks_by_their_last_genuine_play(self):
        os.unlink(self.history)
        self.assertEqual(self._velocity(), (1, 2))

    def test_a_history_without_its_table_is_ignored(self):
        conn = sqlite3.connect(self.history)
        conn.execute("DROP TABLE play_history")
        conn.commit()
        conn.close()
        self.assertEqual(self._velocity(), (1, 2))

    def test_lyrion_counters_ignore_the_history(self):
        self.app.config["PLAY_COUNTS_SOURCE"] = "lyrion"
        self.assertEqual(self._velocity(), (1, 2))

    def test_today_counts_plays_since_local_midnight(self):
        midnight = int(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        self.assertEqual(self._today(), (0, False))
        for played in (midnight - 1, midnight, midnight):
            self._edit_history("INSERT INTO play_history (urlmd5, played) VALUES ('m1', ?)", played)
        self.assertEqual(self._today(), (2, False))

    def test_today_without_the_history_counts_tracks_played_today(self):
        os.unlink(self.history)
        conn = sqlite3.connect(self.persist)
        conn.execute("UPDATE alternativeplaycount SET lastPlayed = ? WHERE urlmd5 = 'm1'", (int(time.time()),))
        conn.commit()
        conn.close()
        self.assertEqual(self._today(), (1, False))


if __name__ == "__main__":
    unittest.main()
