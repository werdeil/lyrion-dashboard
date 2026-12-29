import logging
import os
import time
import sqlite3
import threading
from contextlib import contextmanager

from flask import current_app

log = logging.getLogger(__name__)


@contextmanager
def get_db_conn():
    db = current_app.config["DB_PATH"]
    persist = current_app.config["DB_PERSIST_PATH"]
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        log.error("cannot open %s read-only: %s", db, exc)
        raise
    conn.isolation_level = None
    try:
        conn.execute(f"ATTACH DATABASE 'file:{persist}?mode=ro' AS persist")
    except sqlite3.Error as exc:
        conn.close()
        log.error("cannot attach %s read-only: %s", persist, exc)
        raise
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA mmap_size = 268435456")
    conn.execute("PRAGMA cache_size = -32000")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("BEGIN DEFERRED")
    _define_play_counts(conn)
    try:
        yield conn
    finally:
        conn.execute("COMMIT")
        conn.close()


def get_track_lyrics(track_id):
    """Return the stored lyrics text for a Lyrion track id, or None if absent."""
    if not track_id:
        return None

    with get_db_conn() as conn:
        row = conn.execute(
            "SELECT lyrics FROM tracks WHERE id = ?",
            (track_id,),
        ).fetchone()

    if row and row["lyrics"]:
        log.debug("track %s: %d chars of lyrics in the library", track_id, len(row["lyrics"]))
        return row["lyrics"]
    log.info("track %s: no lyrics in the library%s", track_id, "" if row else " (unknown track id)")
    return None


def get_track_stats(track_id):
    """Play figures of one library track, or None when it is not a local file in the library.

    Returns {track_id, playcount, skipcount, lastplayed, added, now}: counts from
    `play_counts` (skipcount 0 without the plugin), unix seconds or None for the
    dates, and `now` from the server's clock so the page ages them consistently.
    """
    with get_db_conn() as conn:
        row = conn.execute(
            """
            SELECT COALESCE(apc.playcount, 0) AS playcount,
                   COALESCE(apc.skipcount, 0) AS skipcount,
                   apc.lastplayed,
                   COALESCE(tp.added, t.added_time) AS added
            FROM tracks t
            LEFT JOIN play_counts apc ON apc.urlmd5 = t.urlmd5
            LEFT JOIN persist.tracks_persistent tp ON tp.urlmd5 = t.urlmd5
            WHERE t.id = ? AND t.audio = 1 AND t.url LIKE 'file:%'
            """,
            (track_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "track_id": track_id,
        "playcount": row["playcount"],
        "skipcount": row["skipcount"],
        "lastplayed": row["lastplayed"] if row["playcount"] else None,
        "added": row["added"] or None,
        "now": int(time.time()),
    }


def get_random_cover_ids(limit=24):
    """Cover ids of random albums that have artwork, for the empty-state mosaic.

    `albums.artwork` holds the coverid of the album's artwork track — the same
    id the /cover/<coverid>.jpg route serves.
    """
    with get_db_conn() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT artwork FROM albums
            WHERE artwork IS NOT NULL
            ORDER BY RANDOM() LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [row["artwork"] for row in rows]


# The plugin's table is the only source that keeps skips apart from plays: in
# Lyrion's own counters skipcount does not exist and lastplayed moves on a skip.
_PLAY_COUNTS_APC = """
    CREATE TEMP VIEW play_counts AS
    SELECT urlmd5, playcount, skipcount, lastplayed FROM alternativeplaycount
"""
_PLAY_COUNTS_PERSIST = """
    CREATE TEMP VIEW play_counts AS
    SELECT urlmd5, playcount, 0 AS skipcount, lastplayed FROM persist.tracks_persistent
"""

_apc_state = {"value": None}


def _use_apc(conn):
    """Whether the play counts come from the Alternative Play Count table,
    logged whenever the answer changes."""
    if current_app.config.get("PLAY_COUNTS_SOURCE") == "lyrion":
        state = "disabled by PLAY_COUNTS_SOURCE"
    # The view's unqualified name resolves to whichever schema holds the table.
    elif conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alternativeplaycount' "
        "UNION ALL "
        "SELECT 1 FROM persist.sqlite_master WHERE type = 'table' AND name = 'alternativeplaycount'"
    ).fetchone():
        state = "installed"
    else:
        state = "not installed"
    if state != _apc_state["value"]:
        _apc_state["value"] = state
        log.info("Alternative Play Count %s: play counts read from %s", state,
                 "alternativeplaycount" if state == "installed" else "tracks_persistent, skips unavailable")
    return state == "installed"


# A TEMP view is writable on a read-only connection: it lives in the
# connection's temp schema, never in Lyrion's files.
def _define_play_counts(conn):
    conn.execute(_PLAY_COUNTS_APC if _use_apc(conn) else _PLAY_COUNTS_PERSIST)


def get_recent_album_covers(limit=24):
    """Cover ids of the most recently played albums, newest first, for the
    empty-state mosaic and the recent-plays pile under the now-playing cover.

    Only tracks with an actual play (playcount > 0) count, ordered by their
    last-play time. Grouping by the album's artwork gives one cover per album,
    so callers never see the same cover twice. Without the Alternative Play
    Count plugin lastplayed moves on a skip too, so an album that was only
    skipped past can surface.
    """
    with get_db_conn() as conn:
        rows = conn.execute(
            """
            SELECT al.artwork AS artwork
            FROM tracks t
            JOIN play_counts apc ON apc.urlmd5 = t.urlmd5
            JOIN albums al ON al.id = t.album
            WHERE t.audio = 1
              AND al.artwork IS NOT NULL
              AND apc.playcount > 0
              AND apc.lastplayed IS NOT NULL
            GROUP BY al.artwork
            ORDER BY MAX(apc.lastplayed) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [row["artwork"] for row in rows]


# Four full-library aggregations, run at most once per STATS_TTL however many
# clients poll.
STATS_TTL = 60

_stats_cache = {"value": None, "expires_at": 0}
_stats_lock = threading.Lock()


# Windows start at local midnight: SQLite's 'now' is UTC, so the localtime/utc
# pair round-trips the boundary through the TZ environment.
_WINDOWS = ("+0 days", "-30 days", "-1 year")
_VELOCITY_KEYS = ("velocity_today", "velocity_30d", "velocity_1year")

_history_state = {"value": None}

CALENDAR_DAYS = 365


def _play_history():
    path = current_app.config.get("APC_HISTORY_PATH")
    result, state = None, "not found"
    if path and os.path.isfile(path):
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                result = _read_play_history(conn)
            finally:
                conn.close()
            state = "read"
        except sqlite3.Error as exc:
            state = f"unreadable ({exc})"
    if state != _history_state["value"]:
        _history_state["value"] = state
        log.info("Alternative Play Count play history %s: velocity counts %s", state,
                 "plays" if result else "tracks by their last play")
    return result


def _read_play_history(conn):
    row = conn.execute("""
        SELECT
            (SELECT COUNT(*) FROM play_history
             WHERE played >= strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc')),
            (SELECT COUNT(*) FROM play_history
             WHERE played >= strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc')),
            (SELECT COUNT(*) FROM play_history
             WHERE played >= strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc')),
            date('now', 'localtime'),
            date(MIN(played), 'unixepoch', 'localtime'),
            MIN(played)
        FROM play_history
    """, _WINDOWS).fetchone()
    days = conn.execute("""
        SELECT date(played, 'unixepoch', 'localtime') AS day, COUNT(*) AS plays
        FROM play_history
        WHERE played >= strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc')
        GROUP BY day
    """, (f"-{CALENDAR_DAYS - 1} days",)).fetchall()
    return {
        "velocity_today": row[0] or 0,
        "velocity_30d": row[1] or 0,
        "velocity_1year": row[2] or 0,
        "listening_calendar": {"today": row[3], "start": row[4], "days": dict(days)},
        "first_play": row[5],
    }


def _add_plays_before_history(cur, stats, first_play):
    windows = cur.execute("""
        SELECT CAST(strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc') AS INTEGER),
               CAST(strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc') AS INTEGER),
               CAST(strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc') AS INTEGER)
    """, _WINDOWS).fetchone()
    for key, window_start in zip(_VELOCITY_KEYS, windows):
        if first_play is not None and first_play <= window_start:
            continue
        # A track last played before the history began was played at least once: a floor, not a count.
        stats[key] += cur.execute("""
            SELECT COUNT(*) FROM tracks t JOIN play_counts apc ON t.urlmd5 = apc.urlmd5
            WHERE t.audio = 1 AND apc.playcount > 0 AND apc.lastplayed >= ?
              AND (? IS NULL OR apc.lastplayed < ?)
        """, (window_start, first_play, first_play)).fetchone()[0]
        stats[key + "_partial"] = True


def get_stats():
    """Library statistics, cached for STATS_TTL seconds.

    Single-flight: concurrent callers on an expired cache wait for one
    recompute. Returns a copy, so callers can't mutate the cached dict.
    """
    with _stats_lock:
        if _stats_cache["value"] is None or _stats_cache["expires_at"] <= time.time():
            started = time.monotonic()
            _stats_cache["value"] = _compute_stats()
            _stats_cache["expires_at"] = time.time() + STATS_TTL
            log.info("library stats recomputed in %d ms", int((time.monotonic() - started) * 1000))
        return dict(_stats_cache["value"])


def _compute_stats():
    with get_db_conn() as conn:
        cur = conn.cursor()
        apc_available = _use_apc(conn)

        def pct(part, total):
            if total == 0:
                return 0
            return round(part * 100 / total, 1)

        row = cur.execute("""
            WITH track_play AS (
                SELECT
                    t.id,
                    t.album,
                    COALESCE(apc.playcount, 0) > 0 AS is_played,
                    COALESCE(apc.playcount, 0)      AS playcount,
                    COALESCE(apc.skipcount, 0)      AS skipcount
                FROM tracks t
                LEFT JOIN play_counts apc ON t.urlmd5 = apc.urlmd5
                WHERE t.audio = 1
            ),
            album_agg AS (
                SELECT album, COUNT(*) AS total, SUM(is_played) AS played
                FROM track_play
                GROUP BY album
            )
            SELECT
                (SELECT COUNT(DISTINCT id) FROM albums)                          AS albums_total,
                SUM(played = total)                                              AS albums_played,
                SUM(played > 0 AND played < total)                              AS albums_not_fully,
                SUM(played = 0)                                                  AS albums_never,
                (SELECT COUNT(*) FROM track_play)                               AS songs_total,
                (SELECT SUM(is_played) FROM track_play)                        AS songs_played_apc,
                (SELECT COUNT(*) - SUM(is_played) FROM track_play)             AS songs_unplayed_apc,
                (SELECT SUM(playcount) FROM track_play WHERE playcount > 0)    AS songs_total_plays_apc,
                (SELECT SUM(skipcount) FROM track_play WHERE skipcount > 0)    AS songs_total_skips_apc,
                (SELECT SUM(playcount = 1) FROM track_play)                    AS songs_played_once,
                (SELECT SUM(playcount BETWEEN 2 AND 4) FROM track_play)        AS songs_played_2_4,
                (SELECT SUM(playcount >= 5) FROM track_play)                   AS songs_played_5_plus
            FROM album_agg
        """).fetchone()

        stats = {
            "albums_total":          row["albums_total"] or 0,
            "albums_played":         row["albums_played"] or 0,
            "albums_not_fully":      row["albums_not_fully"] or 0,
            "albums_never":          row["albums_never"] or 0,
            "albums_non_played":     (row["albums_not_fully"] or 0) + (row["albums_never"] or 0),
            "songs_total":           row["songs_total"] or 0,
            "songs_played_apc":      row["songs_played_apc"] or 0,
            "songs_unplayed_apc":    row["songs_unplayed_apc"] or 0,
            "songs_total_plays_apc": row["songs_total_plays_apc"] or 0,
            "songs_total_skips_apc": row["songs_total_skips_apc"] or 0,
            "songs_played_once":     row["songs_played_once"] or 0,
            "songs_played_2_4":      row["songs_played_2_4"] or 0,
            "songs_played_5_plus":   row["songs_played_5_plus"] or 0,
            "apc_available":         apc_available,
        }

        row = cur.execute("""
            WITH track_play AS (
                SELECT t.id, COALESCE(apc.playcount, 0) > 0 AS is_played
                FROM tracks t
                LEFT JOIN play_counts apc ON t.urlmd5 = apc.urlmd5
                WHERE t.audio = 1
            ),
            artist_agg AS (
                SELECT ct.contributor, COUNT(*) AS total, SUM(tp.is_played) AS played
                FROM contributor_track ct
                JOIN track_play tp ON ct.track = tp.id
                WHERE ct.role = 5
                GROUP BY ct.contributor
            )
            SELECT
                (SELECT COUNT(DISTINCT contributor) FROM contributor_track WHERE role = 5) AS artists_total,
                SUM(played = total)                AS artists_played,
                SUM(played = 0)                    AS artists_unplayed,
                SUM(played > 0 AND played < total) AS artists_partial
            FROM artist_agg
        """).fetchone()

        stats.update({
            "artists_total":    row["artists_total"] or 0,
            "artists_played":   row["artists_played"] or 0,
            "artists_unplayed": row["artists_unplayed"] or 0,
            "artists_partial":  row["artists_partial"] or 0,
            "artists_non_played": (row["artists_unplayed"] or 0) + (row["artists_partial"] or 0),
        })

        row = cur.execute("""
            WITH track_play AS (
                SELECT t.id, COALESCE(apc.playcount, 0) > 0 AS is_played
                FROM tracks t
                LEFT JOIN play_counts apc ON t.urlmd5 = apc.urlmd5
                WHERE t.audio = 1
            ),
            track_artist_agg AS (
                SELECT ct.contributor, COUNT(*) AS total, SUM(tp.is_played) AS played
                FROM contributor_track ct
                JOIN track_play tp ON ct.track = tp.id
                WHERE ct.role IN (1, 5)
                GROUP BY ct.contributor
            )
            SELECT
                (SELECT COUNT(DISTINCT contributor) FROM contributor_track WHERE role IN (1, 5)) AS track_artists_total,
                SUM(played = total)                AS track_artists_fully_played,
                SUM(played = 0)                    AS track_artists_unplayed,
                SUM(played > 0 AND played < total) AS track_artists_partially_played
            FROM track_artist_agg
        """).fetchone()

        stats.update({
            "track_artists_total": row["track_artists_total"] or 0,
            "track_artists_fully_played": row["track_artists_fully_played"] or 0,
            "track_artists_unplayed": row["track_artists_unplayed"] or 0,
            "track_artists_partially_played": row["track_artists_partially_played"] or 0,
            "track_artists_non_played": (row["track_artists_unplayed"] or 0) + (row["track_artists_partially_played"] or 0),
        })

        row = cur.execute("""
            SELECT
                (SELECT COUNT(*) FROM genres) AS genres,
                (SELECT COUNT(DISTINCT t.id) FROM tracks t
                 JOIN persist.tracks_persistent tp ON t.url = tp.url
                 WHERE t.audio = 1 AND tp.rating > 0)                         AS rated_songs,
                (SELECT COUNT(DISTINCT id) FROM tracks
                 WHERE audio = 1 AND lyrics IS NOT NULL)                       AS songs_with_lyrics,
                (SELECT COUNT(*) FROM tracks t JOIN play_counts apc ON t.urlmd5 = apc.urlmd5
                 WHERE t.audio = 1 AND apc.playcount > 0
                   AND apc.lastplayed >= strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc'))  AS velocity_today,
                (SELECT COUNT(*) FROM tracks t JOIN play_counts apc ON t.urlmd5 = apc.urlmd5
                 WHERE t.audio = 1 AND apc.playcount > 0
                   AND apc.lastplayed >= strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc'))  AS velocity_30d,
                (SELECT COUNT(*) FROM tracks t JOIN play_counts apc ON t.urlmd5 = apc.urlmd5
                 WHERE t.audio = 1 AND apc.playcount > 0
                   AND apc.lastplayed >= strftime('%s', 'now', 'localtime', 'start of day', ?, 'utc'))  AS velocity_1year
        """, _WINDOWS).fetchone()

        stats.update({
            "genres":            row["genres"] or 0,
            "rated_songs":       row["rated_songs"] or 0,
            "songs_with_lyrics": row["songs_with_lyrics"] or 0,
            "velocity_today":    row["velocity_today"] or 0,
            "velocity_30d":      row["velocity_30d"] or 0,
            "velocity_1year":    row["velocity_1year"] or 0,
        })
        stats["listening_calendar"] = None
        stats.update({key + "_partial": False for key in _VELOCITY_KEYS})
        history = _play_history() if apc_available else None
        if history:
            first_play = history.pop("first_play")
            stats.update(history)
            _add_plays_before_history(cur, stats, first_play)

        stats["albums_played_pct"]    = pct(stats["albums_played"],    stats["albums_total"])
        stats["albums_not_fully_pct"] = pct(stats["albums_not_fully"], stats["albums_total"])
        stats["albums_never_pct"]     = pct(stats["albums_never"],     stats["albums_total"])
        stats["albums_non_played_pct"] = pct(stats["albums_non_played"], stats["albums_total"])

        stats["artists_played_pct"]   = pct(stats["artists_played"],   stats["artists_total"])
        stats["artists_partial_pct"]  = pct(stats["artists_partial"],  stats["artists_total"])
        stats["artists_unplayed_pct"] = pct(stats["artists_unplayed"], stats["artists_total"])
        stats["artists_non_played_pct"] = pct(stats["artists_non_played"], stats["artists_total"])

        stats["track_artists_fully_played_pct"] = pct(stats["track_artists_fully_played"], stats["track_artists_total"])
        stats["track_artists_partially_played_pct"] = pct(stats["track_artists_partially_played"], stats["track_artists_total"])
        stats["track_artists_unplayed_pct"] = pct(stats["track_artists_unplayed"], stats["track_artists_total"])
        stats["track_artists_non_played_pct"] = pct(stats["track_artists_non_played"], stats["track_artists_total"])

        stats["songs_played_pct"]       = pct(stats["songs_played_apc"],  stats["songs_total"])
        stats["songs_unplayed_apc_pct"] = pct(stats["songs_unplayed_apc"], stats["songs_total"])
        stats["songs_played_once_pct"]  = pct(stats["songs_played_once"],  stats["songs_total"])
        stats["songs_played_2_4_pct"]   = pct(stats["songs_played_2_4"],   stats["songs_total"])
        stats["songs_played_5_plus_pct"] = pct(stats["songs_played_5_plus"], stats["songs_total"])

        stats["rated_songs_pct"]        = pct(stats["rated_songs"],       stats["songs_total"])
        stats["songs_with_lyrics_pct"]  = pct(stats["songs_with_lyrics"], stats["songs_total"])

        return stats
