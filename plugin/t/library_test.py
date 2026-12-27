"""The plugin's library figures against services/database.py, on generated Lyrion databases.

Run with `LYRION_SOURCE={Lyrion source tree} python plugin/t/library_test.py`: perl loads DBD::SQLite and
JSON::XS from there, and the databases are created from its schema files. `BENCH=100000` adds a timing run
on a library of that many tracks."""

import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess  # nosec B404 - runs the harness of this directory
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
os.environ["LYRION_HOST"] = "http://lyrion.test:9000"
os.environ.setdefault("LOG_LEVEL", "CRITICAL")

# pylint: disable=wrong-import-position,import-error,line-too-long,too-many-locals
from app import create_app
from services import database

LYRION = os.environ.get("LYRION_SOURCE", "")
HARNESS = Path(__file__).with_name("library_harness.pl")
LIMITS = [1, 7, 24, 200]
APC_SCHEMA = """
    CREATE TABLE persistentdb.alternativeplaycount (url text NOT NULL COLLATE NOCASE, playCount int(10),
        lastPlayed int(10), skipCount int(10), lastSkipped int(10), dynPSval int(10), remote bool default '0',
        urlmd5 char(32) not null default '0', musicbrainz_id varchar(40));
    CREATE INDEX persistentdb.cpurlIndex on alternativeplaycount (url);
    CREATE INDEX persistentdb.cpurlmd5Index on alternativeplaycount (urlmd5);
"""
HISTORY_SCHEMA = """
    CREATE TABLE play_history (id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT, urlmd5 TEXT, musicbrainz_id TEXT,
        played INTEGER, rating INTEGER, remote INTEGER, client_id TEXT);
    CREATE INDEX playedIdx ON play_history (played);
"""


def _harness(mode, directory="", job=None):
    return subprocess.run(["perl", str(HARNESS), LYRION, str(REPO / "plugin" / "src"), mode, str(directory)],
                          input=json.dumps(job), capture_output=True, text=True, check=False)  # nosec B603 B607


def _answer(mode, directory="", job=None):
    run = _harness(mode, directory, job)
    if run.returncode or run.stderr:
        raise AssertionError(run.stderr)
    return json.loads(run.stdout)


def _create(directory):
    conn = sqlite3.connect(directory / "library.db")
    conn.execute("ATTACH ? AS persistentdb", (str(directory / "persist.db"),))
    scripts = sorted(Path(LYRION, "SQL", "SQLite").glob("schema_*_up.sql"), key=lambda p: int(p.name.split("_")[1]))
    for script in scripts:
        for statement in re.sub(r"--.*", "", script.read_text(encoding="utf-8")).split(";"):
            try:
                conn.execute(statement)
            except sqlite3.OperationalError as error:
                if not re.search("no such|already exists|duplicate", str(error)):
                    raise
    return conn


def _midnight(days):
    return int((datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days)).timestamp())


def _moment(rng):
    """A play date, often on an edge: ties, the first second of a window, the last one before it."""
    return rng.choice([
        int(time.time()) - rng.randint(0, 3 * 365 * 86400),
        int(time.time()) - rng.randint(0, 40 * 86400),
        _midnight(rng.choice([0, 1, 30, 364, 365, 366])) - rng.randint(0, 1),
        1700000000 + rng.randint(0, 20),
    ])


def generate(directory, tracks, seed, history=None, apc=True):
    """Write library.db, persist.db and, unless `history` is None, apc_external.db with plays of the last `history` days."""
    rng = random.Random(seed)  # nosec B311 - test data
    conn = _create(directory)
    if apc:
        conn.executescript(APC_SCHEMA)
    albums = max(tracks // 9, 1)
    contributors = max(tracks // 15, 1)
    conn.executemany("INSERT INTO albums (id, title, artwork) VALUES (?, ?, ?)", (
        (i * 3, f"album {i}", rng.choice([None, f"{i:08x}", f"{i:08x}", f"{i // 2:08x}"])) for i in range(1, albums + 3)))
    conn.executemany("INSERT INTO contributors (id, name) VALUES (?, ?)",
                     ((i, f"contributor {i}") for i in range(1, contributors + 3)))
    conn.executemany("INSERT INTO genres (name) VALUES (?)", ((f"genre {i}",) for i in range(seed % 5)))

    listened = {i: rng.random() for i in range(1, albums + 1)}
    track_id = 0
    for number in range(tracks):
        track_id += rng.choice([1, 1, 1, 1, 2, 500]) if tracks < 5000 else 1
        album = number // 9 + 1 if number // 9 < albums else albums
        scheme = rng.choice(["file"] * 9 + ["spotify"])
        url = f"{scheme}:///Music/{album}/{number} é.flac"
        md5 = hashlib.md5(url.encode(), usedforsecurity=False).hexdigest()
        conn.execute("INSERT INTO tracks (id, url, urlmd5, audio, album, title, lyrics, added_time) VALUES (?,?,?,?,?,?,?,?)", (
            track_id, url, md5, rng.choice([1] * 12 + [0, None]), rng.choice([album * 3] * 20 + [None]), f"title {number}",
            rng.choice([None, None, None, "", "[00:01.00]Première ligne\n♫ " * 40]), rng.choice([None, 0, 1600000000 + number])))
        for role in rng.sample([1, 2, 3, 4, 5, 6], rng.randint(0, 4)):
            conn.execute("INSERT INTO contributor_track (role, contributor, track) VALUES (?, ?, ?)",
                         (role, min(album // 2 + rng.randint(1, 2), contributors), track_id))
        for name, rows in (("tracks_persistent", rng.choice([0, 1, 1, 1, 1])), ("alternativeplaycount", rng.choice([0] + [1] * 15 + [2]))):
            if name == "alternativeplaycount" and not apc:
                continue
            for _ in range(rows):
                plays = rng.choice([None, 0, 1, 1, 2, 3, 4, 5, 9]) if rng.random() < listened[album] else rng.choice([None, 0])
                last = rng.choice([None] + [_moment(rng)] * 9) if plays or rng.random() < 0.2 else None
                if name == "tracks_persistent":
                    conn.execute("INSERT INTO tracks_persistent (url, urlmd5, added, rating, playCount, lastPlayed) VALUES (?,?,?,?,?,?)",
                                 (rng.choice([url, url, url.upper()]), md5, rng.choice([None, 1500000000 + number]),
                                  rng.choice([None, 0, 0, 60, 100]), plays, last))
                else:
                    conn.execute("INSERT INTO alternativeplaycount (url, urlmd5, playCount, lastPlayed, skipCount) VALUES (?,?,?,?,?)",
                                 (url, md5, plays, last, rng.choice([None, 0, 1, 4])))
    conn.execute("INSERT INTO tracks_persistent (url, urlmd5, rating, playCount, lastPlayed) VALUES ('file:///gone', 'gone', 80, 3, ?)",
                 (int(time.time()),))
    if apc:
        conn.execute("INSERT INTO alternativeplaycount (url, urlmd5, playCount, lastPlayed) VALUES ('file:///gone', 'gone', 3, ?)",
                     (int(time.time()),))
    conn.commit()
    conn.close()
    if history is not None:
        _write_history(directory, rng, tracks, history)


def _write_history(directory, rng, plays, days):
    conn = sqlite3.connect(directory / "apc_external.db")
    conn.executescript(HISTORY_SCHEMA)
    oldest = int(time.time()) - days * 86400
    if days:
        conn.executemany("INSERT INTO play_history (urlmd5, played) VALUES ('x', ?)", (
            (max(_moment(rng), oldest + rng.randint(0, days * 86400)),) for _ in range(plays)))
    conn.commit()
    conn.close()


@unittest.skipUnless(LYRION and shutil.which("perl"), "LYRION_SOURCE is not set")
class LibraryTest(unittest.TestCase):
    """Generated libraries, large enough for several slices per phase."""

    def _same(self, mine, reference, *context):
        """assertEqual without its line diff, which takes minutes on the longest lists."""
        self.assertEqual(len(mine), len(reference), context)
        for position, pair in enumerate(zip(mine, reference)):
            if pair[0] != pair[1]:
                self.fail(f"{context} item {position}: {pair[0]!r:.200} != {pair[1]!r:.200}")

    def _compare(self, directory, source="auto"):
        app = create_app()
        app.config.update(DB_PATH=str(directory / "library.db"), DB_PERSIST_PATH=str(directory / "persist.db"),
                          APC_HISTORY_PATH=str(directory / "apc_external.db"), PLAY_COUNTS_SOURCE=source)
        with sqlite3.connect(directory / "library.db") as conn:
            ids = [row[0] for row in conn.execute("SELECT id FROM tracks ORDER BY id")][:400] + [99999999]
            conn.execute("ATTACH ? AS persist", (str(directory / "persist.db"),))
            dates = dict(conn.execute("""
                SELECT artwork, MAX(lastplayed) FROM albums JOIN tracks t ON t.album = albums.id
                JOIN persist.tracks_persistent tp ON tp.urlmd5 = t.urlmd5 WHERE playcount > 0 AND audio = 1 GROUP BY artwork"""))
        conn.close()
        answer = _answer("answer", directory, {"source": source, "limits": LIMITS, "lyrics": ids, "tracks": ids})
        self.assertEqual(answer["errors"], [])

        with app.app_context(), app.test_request_context():
            # pylint: disable-next=protected-access
            stats = json.loads(app.json.dumps(database._compute_stats()))
            self.assertEqual(answer["stats"], stats)
            for key, value in stats.items():
                self.assertEqual(isinstance(answer["stats"][key], bool), isinstance(value, bool), key)
            for limit in LIMITS:
                recent = database.get_recent_album_covers(limit)
                self._same(answer["recent"][str(limit)], recent, "recent", limit)
                if not stats["apc_available"]:
                    # Covers last played in the same second may come in another order, and the scan is bounded.
                    cold = [dates[cover] for cover in answer["cold"][str(limit)]]
                    self.assertGreaterEqual(len(cold), min(len(recent), 24))
                    self._same(cold, [dates[cover] for cover in recent[:len(cold)]], "cold", limit)
                self.assertEqual(len(answer["random"][str(limit)]), len(database.get_random_cover_ids(limit)))
                self.assertEqual(len(set(answer["random"][str(limit)])), len(answer["random"][str(limit)]))
            self._same(answer["lyrics"], [database.get_track_lyrics(i) for i in ids], "lyrics")
            for mine, reference in zip(answer["tracks"], map(database.get_track_stats, ids)):
                if reference:
                    self.assertAlmostEqual(mine.pop("now"), reference.pop("now"), delta=60)
                self.assertEqual(mine, reference)
        return stats

    def test_figures(self):
        """Without the play history, with one covering the windows, younger than them, or empty."""
        for seed, (tracks, history, apc) in enumerate([
            (1, None, True), (40, None, False), (600, None, True), (600, 900, True), (600, 100, True), (600, 12, True),
            (600, 0, True), (600, 900, False), (4000, 100, True), (4000, None, False),
        ]):
            with self.subTest(tracks=tracks, history=history, apc=apc), tempfile.TemporaryDirectory() as name:
                generate(Path(name), tracks, seed, history, apc)
                stats = self._compare(Path(name))
                self.assertEqual(stats["apc_available"], apc)
                self.assertEqual(stats["listening_calendar"] is not None, apc and history is not None)
                self._compare(Path(name), "lyrion")

    def test_other_time_zone(self):
        """The windows and the calendar follow the local time, daylight saving included."""
        self.addCleanup(time.tzset)
        zone = patch.dict(os.environ)
        zone.start()
        self.addCleanup(zone.stop)
        for name in ("America/New_York", "Australia/Lord_Howe", "Asia/Kathmandu"):
            os.environ["TZ"] = name
            time.tzset()
            with self.subTest(zone=name), tempfile.TemporaryDirectory() as directory:
                generate(Path(directory), 500, 50, 900)
                self._compare(Path(directory))

    def test_empty_library_and_broken_history(self):
        """No track at all, then a history file that is not a database."""
        with tempfile.TemporaryDirectory() as name:
            generate(Path(name), 0, 1)
            self._compare(Path(name))
        with tempfile.TemporaryDirectory() as name:
            generate(Path(name), 100, 2)
            Path(name, "apc_external.db").write_bytes(b"not a database" * 200)
            self.assertIsNone(self._compare(Path(name))["listening_calendar"])

    def test_percentages(self):
        """Rounding, exact halves included, as Python does it."""
        self._same(_answer("percent"), [
            [round(part * 100 / total, 1) if total else 0 for part in range(total + 1)] for total in range(401)])

    def test_cache_and_scans(self):
        """The assertions of the harness on its stubs."""
        with tempfile.TemporaryDirectory() as name:
            generate(Path(name), 300, 3, 100)
            run = _harness("self", name)
        self.assertEqual((run.returncode, re.findall(r"^not ok.*", run.stdout, re.M)), (0, []), run.stdout + run.stderr)

    @unittest.skipUnless(os.environ.get("BENCH"), "BENCH is not set")
    def test_timing(self):
        """Slices stay short however large the library."""
        with tempfile.TemporaryDirectory() as name:
            generate(Path(name), int(os.environ["BENCH"]), 4, 900)
            timing = _answer("time", name)
        print(timing)
        self.assertLess(timing["longest"], 40)


if __name__ == "__main__":
    unittest.main()
