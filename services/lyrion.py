import logging
import os
import threading
import time

import requests
import urllib3
from flask import abort, current_app

urllib3.disable_warnings()

log = logging.getLogger(__name__)

_session = requests.Session()

# Covers are buffered whole in memory before being re-served; cap what we accept.
COVER_MAX_BYTES = 10 * 1024 * 1024


def _read_image(r):
    """Buffer a streamed cover response, returning (content, content_type).

    Aborts with 502 on oversized or non-image payloads; the page's broken
    cover fallback takes over from there."""
    r.raise_for_status()
    content_type = (r.headers.get("Content-Type") or "image/jpeg").lower()
    if content_type.startswith("application/octet-stream"):
        # Some radio/plugin servers are sloppy about image types; the payload
        # only ever lands in an <img>, so relay it as a generic image.
        content_type = "image/jpeg"
    if not content_type.startswith("image/"):
        log.warning("cover %s served %s, not an image", r.url, content_type)
        abort(502)
    chunks, total = [], 0
    for chunk in r.iter_content(64 * 1024):
        chunks.append(chunk)
        total += len(chunk)
        if total > COVER_MAX_BYTES:
            log.warning("cover %s exceeds %d bytes, dropped", r.url, COVER_MAX_BYTES)
            abort(502)
    return b"".join(chunks), content_type


def _command(payload):
    params = payload.get("params") or []
    args = params[1] if len(params) > 1 else []
    return " ".join(str(a) for a in args) if args else "?"


def lyrion_request(payload):
    host = current_app.config["LYRION_HOST"]
    # TLS verification is off for the self-signed local Lyrion; audit S1
    # (security audit in PR #15) documents this accepted risk.
    try:
        r = _session.post(
            f"{host}/jsonrpc.js",
            json=payload,
            verify=False,
            timeout=5,
        )
    except requests.RequestException as exc:
        log.error("Lyrion unreachable at %s for [%s]: %s", host, _command(payload), exc)
        raise
    if r.status_code != 200:
        log.warning("Lyrion returned HTTP %s for [%s]", r.status_code, _command(payload))
    # Lyrion replies with an empty non-JSON body for an unknown player id, such
    # as a vanished ephemeral one still held in _last_player.
    try:
        return r.json()
    except ValueError:
        log.debug("Lyrion answered [%s] with a non-JSON body", _command(payload))
        return {}


def fetch_cover(coverid, size=None):
    """Fetch an album cover from Lyrion so the page can serve it same-origin.

    Same-origin keeps the canvas the page samples its accent from untainted.
    With `size` set, asks for Lyrion's `cover_NxN_o.jpg` thumbnail (`o` keeps the
    aspect ratio), falling back to the full artwork on servers without it.
    """
    host = current_app.config["LYRION_HOST"]
    name = f"cover_{size}x{size}_o.jpg" if size else "cover.jpg"
    # verify=False for the self-signed local Lyrion — see audit S1.
    r = _session.get(f"{host}/music/{coverid}/{name}", verify=False, timeout=5, stream=True)
    if size and r.status_code == 404:
        log.debug("cover %s has no %dx%d thumbnail, falling back to the full artwork", coverid, size, size)
        r.close()
        r = _session.get(f"{host}/music/{coverid}/cover.jpg", verify=False, timeout=5, stream=True)
    return _read_image(r)


def fetch_remote_cover(url):
    """Fetch a stream's remote artwork_url same-origin, as fetch_cover does.

    These are public CDN URLs, so certificate verification stays on."""
    r = _session.get(url, timeout=5, stream=True)
    return _read_image(r)


def get_players():
    payload = {
        "id": 1,
        "method": "slim.request",
        "params": ["", ["players", "0", "100"]],
    }
    data = lyrion_request(payload)
    return data.get("result", {}).get("players_loop", [])


def _year(value):
    # Lyrion reports an unknown year as 0 (sometimes the string "0"), never as
    # a missing tag.
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year or None


def _disc_position(track):
    try:
        disc, count = int(track.get("disc")), int(track.get("disccount"))
    except (TypeError, ValueError):
        return None, None
    return (disc, count) if disc > 0 and count > 1 else (None, None)


def _volume(value):
    # Lyrion reports a muted player's volume as its negated level.
    try:
        level = int(float(value))
    except (TypeError, ValueError):
        return None, False
    return min(abs(level), 100), level < 0


def get_now_playing(player_id):
    """Return the current track and transport state of a player.

    Tag A returns the artists joined by ", " under role keys; `trackartist` is
    preferred so a "feat." line shows everyone, as Lyrion does. Streamed tracks
    have no local coverid but may carry an `artwork_url` (tag K), sometimes
    relative to the Lyrion host. `volume` is the player's mixer level (0-100,
    None when unreported) and `muted` whether it is muted. `disc_title` is the
    disc's own subtitle (tag i), None when the disc has none. `disc` and
    `disc_count` (tags i and q) are None unless the album has several discs and
    the track's number is known. `paused` is True only
    for a powered-on player holding its track in pause, never for a stopped one.
    """
    payload = {
        "id": 1,
        "method": "slim.request",
        "params": [player_id, ["status", "-", 1, "tags:aAldiqcKy"]],
    }
    data = lyrion_request(payload)
    result = data.get("result", {})
    loop = result.get("playlist_loop") or []
    track = loop[0] if loop else None

    if not track:
        return {"playing": False, "mode": result.get("mode", "stop")}

    disc, disc_count = _disc_position(track)
    volume, muted = _volume(result.get("mixer volume"))
    artwork_url = track.get("artwork_url")
    if artwork_url and not artwork_url.startswith("http"):
        host = current_app.config["LYRION_HOST"]
        artwork_url = f"{host}/{artwork_url.lstrip('/')}"

    mode = result.get("mode", "stop")
    return {
        "playing": mode == "play",
        "paused": mode == "pause" and str(result.get("power", 1)) != "0",
        "mode": mode,
        "time": result.get("time"),
        "duration": result.get("duration") or track.get("duration"),
        "track_id": track.get("id"),
        "title": track.get("title"),
        "artist": track.get("trackartist") or track.get("artist") or track.get("albumartist"),
        "album": track.get("album"),
        "year": _year(track.get("year")),
        "disc_title": track.get("discsubtitle") or None,
        "disc": disc,
        "disc_count": disc_count,
        "coverid": track.get("coverid"),
        "artwork_url": artwork_url,
        "volume": volume,
        "muted": muted,
    }


# Snapshot of every playing or paused player, shared across clients so Lyrion
# sees one enumeration (1 + N status calls) per TTL rather than per poll per client.
NOW_PLAYING_TTL = 2
# Lyrion reports no pause start, so the hold counts from the first enumeration that sees it.
PAUSE_TIMEOUT = int(os.getenv("PAUSE_TIMEOUT", "300"))

_now_cache = {"players": [], "fetched_at": 0, "expires_at": 0}
_now_lock = threading.Lock()
# player_id -> when it was first seen paused; only touched under _now_lock.
_paused_since = {}
# Player shown last on the automatic path, so it stays put instead of flipping.
_last_player = {"id": None, "name": None}
# Player states of the last enumeration written to the log.
_logged_states = {"states": None}


def get_active_now_playing(selected_id=None):
    """Now-playing state of the player to display, cached for NOW_PLAYING_TTL.

    A paused player stays on display (`playing` False, `paused` True) for
    PAUSE_TIMEOUT seconds, then counts as stopped. When several players are
    active the page can pin one via `selected_id` (an id it kept from an earlier
    `players` list); that player wins while it is still playing or paused,
    otherwise we fall back to automatic selection and set `selection_active`
    False so the page drops its now-stale pick. The response always carries
    `players` — [{id, name, paused}] for every active player — so the page can
    offer (and populate) its switcher.

    The cached playback position of a playing player is aged by the wall time
    since the snapshot.
    """
    with _now_lock:
        now_ts = time.time()
        # expires_at starts at 0, so the first call fetches; an empty list is a
        # valid cached result kept for the TTL.
        if _now_cache["expires_at"] <= now_ts:
            _now_cache["players"] = _query_active_players()
            _now_cache["fetched_at"] = time.time()
            _now_cache["expires_at"] = _now_cache["fetched_at"] + NOW_PLAYING_TTL
        active = _now_cache["players"]
        age = time.time() - _now_cache["fetched_at"]

        players = [{"id": p["player_id"], "name": p["player_name"], "paused": p["paused"]}
                   for p in active]

        chosen = None
        selection_active = False
        if selected_id:
            chosen = next(
                (p for p in active if p["player_id"] == selected_id), None
            )
            selection_active = chosen is not None
        if chosen is None:
            # Under the lock: _auto_select mutates the shared _last_player.
            chosen = _auto_select(active)

        if chosen is None:
            return {
                "playing": False,
                "paused": False,
                "mode": "stop",
                "player_name": None,
                "players": players,
                "selection_active": False,
            }
        result = dict(chosen)

    if result.get("playing") and result.get("time") is not None:
        result["time"] += age
    result["players"] = players
    result["selection_active"] = selection_active
    return result


def _auto_select(active):
    """Pick a player among the active ones: the one shown last if still playing,
    else the first playing in Lyrion's order, else the one shown last if paused,
    else the first paused. Records it in _last_player (cleared when nothing is
    active). Only reached on the automatic path, so an explicit per-client pick
    never pollutes the auto-pick other clients rely on.
    """
    if not active:
        _last_player["id"] = None
        _last_player["name"] = None
        return None

    def pick(candidates):
        last = next((p for p in candidates if p["player_id"] == _last_player["id"]), None)
        return last or (candidates[0] if candidates else None)

    chosen = pick([p for p in active if p.get("playing")]) or pick(active)
    _last_player["id"] = chosen["player_id"]
    _last_player["name"] = chosen["player_name"]
    return chosen


def _query_active_players():
    """Enumerate players and return those playing or paused, in Lyrion's order.

    Lyrion has no call returning every player's transport state, so each gets a
    `status` query; entries are get_now_playing payloads plus player_id/player_name.
    A disconnected player is left out: after an ungraceful drop its cached `mode`
    can still say "play". So is a powered-off one, and one paused for longer than
    PAUSE_TIMEOUT. Caller holds _now_lock.
    """
    started = time.monotonic()
    active, states, paused = [], [], set()
    for player in get_players():
        name = player.get("name")
        if not player.get("connected", 1):
            states.append(f"{name}=disconnected")
            continue
        player_id = player.get("playerid")
        if not player_id:
            continue
        now = get_now_playing(player_id)
        mode = now.get("mode")
        if not now.get("track_id") or not (now.get("playing") or now.get("paused")):
            states.append(f"{name}={mode or '?'}")
            continue
        if now.get("paused"):
            paused.add(player_id)
            since = _paused_since.setdefault(player_id, started)
            if started - since >= PAUSE_TIMEOUT:
                states.append(f"{name}=pause:{now['track_id']}:expired")
                continue
        now["player_id"] = player_id
        now["player_name"] = name
        active.append(now)
        states.append(f"{name}={mode}:{now['track_id']}")
    for player_id in set(_paused_since) - paused:
        del _paused_since[player_id]
    _log_players(states, int((time.monotonic() - started) * 1000))
    return active


def _log_players(states, elapsed):
    # Logged on change only: the enumeration repeats every NOW_PLAYING_TTL.
    # States are recorded only while DEBUG is on, so enabling it mid-run prints.
    if not log.isEnabledFor(logging.DEBUG) or states == _logged_states["states"]:
        return
    _logged_states["states"] = list(states)
    log.debug("players (%d ms): %s", elapsed, ", ".join(states) or "none")
