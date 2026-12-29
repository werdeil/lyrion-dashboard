#!/usr/bin/env python3
"""Regenerate the README screenshots from fake data.

Runs the real Flask app with the Lyrion/SQLite layers monkeypatched to serve
a fake now-playing state (synced LRC lyrics, generated cover art, canned
library stats), then captures it with headless Chromium via Playwright:

- dashboard-en.png   desktop 1440x820, English, rose cover, recent-plays pile
- dashboard-fr.png   desktop 1440x820, French, same rose cover and pile
- dashboard-mobile.png  phone 390x844, French, teal cover; the library has
                     no lyrics for this track so the (mocked) web search
                     provides them, showing "Source: LRCLIB"
- dashboard-app.png  phone 390x844 in a device frame, English, ember cover,
                     with the Android bridge injected so the in-app settings
                     button shows
- demo-cover-zoom.png   desktop, the cover clicked open over the panel
- demo-lyrics.png    the now-playing card alone, karaoke line highlighted
- demo-instrumental.png  the lyrics box of an instrumental track: the record
- demo-recent.png    the cover and the pile of recently played sleeves
- demo-stats.png     the library statistics panel alone
- demo-empty.png     desktop with nothing playing: the recently-played mosaic

Three different covers on purpose: the accent colour (progress bar, artist
name, switch, source line) is sampled from the artwork, so varied covers
show the adaptation.

Usage, from the repo root:

    pip install -r requirements.txt playwright
    playwright install chromium        # once; or set CHROMIUM_PATH
    python scripts/generate_screenshots.py [--out docs/screenshots]

No Lyrion server, database or network is needed.
"""

import argparse
import base64
import math
import os
import sys
import threading
from datetime import date, datetime, timedelta
from types import MappingProxyType
from typing import Mapping, NamedTuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

# Config reads env at import time; the host only feeds the "open Lyrion" link.
os.environ.setdefault("LYRION_HOST", "https://lyrion.local:9000")

# These imports need the sys.path/env setup above to run first.
# pylint: disable=wrong-import-position
from playwright.sync_api import sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

# Repo-root imports, resolved by the sys.path insert (invisible to pylint).
import routes.nowplaying as np_routes  # noqa: E402  pylint: disable=import-error
from app import create_app  # noqa: E402  pylint: disable=import-error


# ---------------------------------------------------------------------------
# Fake data
# ---------------------------------------------------------------------------

def _pct(part, total):
    return round(part * 100 / total, 1) if total else 0


def _stats():
    s = {
        "albums_total": 842, "albums_played": 511,
        "albums_not_fully": 268, "albums_never": 63,
        "artists_total": 396, "artists_played": 201,
        "artists_partial": 168, "artists_unplayed": 27,
        "track_artists_total": 612, "track_artists_fully_played": 298,
        "track_artists_partially_played": 279, "track_artists_unplayed": 35,
        "songs_total": 11284, "songs_played_apc": 8930,
        "songs_unplayed_apc": 2354, "songs_total_plays_apc": 46215,
        "songs_total_skips_apc": 1873, "apc_available": True,
        "songs_played_once": 3961, "songs_played_2_4": 3742, "songs_played_5_plus": 1227,
        "genres": 58, "rated_songs": 1024, "songs_with_lyrics": 6725,
        "velocity_today": 9, "velocity_30d": 412, "velocity_1year": 3980,
    }
    for key, total in [
        ("albums_played", "albums_total"),
        ("albums_not_fully", "albums_total"),
        ("albums_never", "albums_total"),
        ("artists_played", "artists_total"),
        ("artists_partial", "artists_total"),
        ("artists_unplayed", "artists_total"),
        ("track_artists_fully_played", "track_artists_total"),
        ("track_artists_partially_played", "track_artists_total"),
        ("track_artists_unplayed", "track_artists_total"),
        ("rated_songs", "songs_total"),
        ("songs_with_lyrics", "songs_total"),
    ]:
        s[key + "_pct"] = _pct(s[key], s[total])
    s["songs_played_pct"] = _pct(s["songs_played_apc"], s["songs_total"])
    s["songs_unplayed_apc_pct"] = _pct(s["songs_unplayed_apc"], s["songs_total"])
    for key in ("songs_played_once", "songs_played_2_4", "songs_played_5_plus"):
        s[key + "_pct"] = _pct(s[key], s["songs_total"])
    return s


def _listening_calendar(today=date(2026, 10, 15), start=date(2025, 11, 12)):
    # Deterministic, so the screenshots only change with the code.
    days = {}
    day = start
    while day <= today:
        noise = (math.sin(day.toordinal() * 12.9898) * 43758.5453) % 1
        holiday = day.month == 8 and 3 <= day.day <= 19
        if noise > (0.8 if holiday else 0.12):
            weekend = day.weekday() >= 5
            days[day.isoformat()] = 1 + int(noise * (3 if holiday else 22 if weekend else 11))
        day += timedelta(days=1)
    return {"today": today.isoformat(), "start": start.isoformat(), "days": days}


FAKE_STATS = _stats()
FAKE_STATS["listening_calendar"] = _listening_calendar()
# The demo history starts in November: the year's figure adds a floor for the weeks before it.
FAKE_STATS["velocity_1year"] = sum(FAKE_STATS["listening_calendar"]["days"].values()) + 184
FAKE_STATS["velocity_1year_partial"] = True
FAKE_STATS["velocity_30d_partial"] = False
FAKE_STATS["velocity_today_partial"] = False
FAKE_STATS["velocity_today"] = FAKE_STATS["listening_calendar"]["days"].get("2026-10-15", 0)
FAKE_STATS["velocity_30d"] = sum(
    plays for day, plays in FAKE_STATS["listening_calendar"]["days"].items() if day >= "2026-09-16"
)


DAY = 86400


# The demo calendar's last day: the page ages the track's dates against this, not its own clock.
DEMO_NOW = int(datetime(2026, 10, 15, 18, 0).timestamp())


def _track_stats(playcount, skipcount, last_days, added_days):
    """The playing track's figures, dated back from DEMO_NOW."""
    now = DEMO_NOW
    return {
        "playcount": playcount, "skipcount": skipcount, "now": now,
        "lastplayed": now - last_days * DAY if last_days is not None else None,
        "added": now - added_days * DAY,
    }


def _lrc(start, gap, lines, hold_after=None):
    """Build LRC text: one timestamped line every `gap` seconds, blank strings
    becoming untimed separators. `hold_after` marks the line meant to be
    highlighted in the screenshot: the next line is pushed 15s later so the
    karaoke highlight can't move while the capture settles (the timestamps
    themselves are invisible)."""
    out, t = [], start
    for line in lines:
        if line == "":
            out.append("")
            continue
        mm, ss = divmod(t, 60)
        out.append(f"[{int(mm):02d}:{ss:05.2f}]{line}")
        t += gap + (15 if line == hold_after else 0)
    return "\n".join(out)


# Cover ids get spliced into the upstream Lyrion URL, so the /cover route only
# accepts hex (S3, PR #15) — these are arbitrary hex handles, not readable names.
COVER_ROSE, COVER_TEAL, COVER_EMBER = "a1b2c3", "d4e5f6", "0a1b2c"

TRACKS = {
    "rose": {
        "now": {
            "playing": True, "mode": "play", "time": 46.5, "duration": 214,
            "track_id": 1001, "title": "Horizon bleu", "artist": "Nova Ondine",
            "album": "Marées", "coverid": COVER_ROSE, "artwork_url": None,
            "disc_title": "Marée haute", "disc": 1, "disc_count": 2,
            "player_name": "Salon", "player_id": "aa:bb:cc:dd:ee:01",
            "volume": 42, "muted": False,
        },
        "track_stats": _track_stats(13, 1, 9, 4 * 365),
        "lyrics": _lrc(9, 5.5, [
            "On y va, on y va, tous les deux",
            "Horizon bleu, horizon bleu",
            "La marée nous ramène chez nous",
            "",
            "Les phares s'allument, la nuit se fait douce",
            "On écrit nos noms dans le vent qui pousse",
            "Rien ne s'efface tant qu'on reste ensemble",
            "Le ciel et la mer, on dirait qu'ils se ressemblent",
            "",
            "Horizon bleu, horizon bleu",
            "On y va, on y va, tous les deux",
            "Horizon bleu, horizon bleu",
            "La marée nous ramène chez nous",
            "",
            "On garde le large",
            "On garde nos rires",
            "Jusqu'à l'horizon bleu",
        ], hold_after="On écrit nos noms dans le vent qui pousse"),
    },
    "teal": {
        "now": {
            "playing": True, "mode": "play", "time": 30.5, "duration": 189,
            "track_id": 1002, "title": "Nuit corail", "artist": "Forêt Numérique",
            "album": "Signaux", "coverid": COVER_TEAL, "artwork_url": None,
            "player_name": "Chambre", "player_id": "aa:bb:cc:dd:ee:02",
            "volume": 65, "muted": False,
        },
        "track_stats": _track_stats(1, 0, 210, 2 * 365),
        # No library lyrics: the auto web search (mocked below) finds the
        # synced version, so this capture shows a web source (LRCLIB).
        "lyrics": None,
        "web_source": "lrclib",
        "web_lyrics": _lrc(7, 5, [
            "Les diodes clignotent comme des lucioles",
            "Sous les arbres de fibre, la ville s'envole",
            "",
            "Nuit corail, nuit corail",
            "Les écrans s'allument, plus rien ne défaille",
            "Nuit corail, nuit corail",
            "On avance sans bruit dans les broussailles",
            "",
            "Chaque pixel raconte une histoire",
            "Un peu de nous dans la mémoire",
            "On garde le rythme, on garde le fil",
            "Même quand la nuit devient fragile",
            "",
            "Nuit corail, nuit corail",
        ], hold_after="Les écrans s'allument, plus rien ne défaille"),
    },
    "ember": {
        "now": {
            "playing": True, "mode": "play", "time": 29.5, "duration": 201,
            "track_id": 1003, "title": "Braises", "artist": "Les Lanternes",
            "album": "Solstice", "coverid": COVER_EMBER, "artwork_url": None,
            "player_name": "Cuisine", "player_id": "aa:bb:cc:dd:ee:03",
            "volume": 30, "muted": False,
        },
        "track_stats": _track_stats(4, 0, 32, 600),
        "lyrics": _lrc(8, 5, [
            "Un feu qui dort sous la cendre grise",
            "On souffle doucement sur les braises",
            "Les étincelles montent, la nuit se brise",
            "Et nos ombres dansent à leur aise",
            "",
            "Braises, braises, le cœur qui veille",
            "On garde la chaleur pour demain",
            "Braises, braises, jusqu'au soleil",
            "La lumière nous tient la main",
            "",
            "Un feu qui dort jamais ne meurt",
            "On le ranime à chaque heure",
        ], hold_after="Les étincelles montent, la nuit se brise"),
    },
    # Tagged instrumental: the lyrics box shows the record instead of text.
    "interlude": {
        "now": {
            "playing": True, "mode": "play", "time": 41.0, "duration": 156,
            "track_id": 1004, "title": "Interlude", "artist": "Les Lanternes",
            "album": "Solstice", "coverid": COVER_EMBER, "artwork_url": None,
            "player_name": "Cuisine", "player_id": "aa:bb:cc:dd:ee:03",
            "volume": 30, "muted": False,
        },
        "lyrics": "[Instrumental]",
    },
    # Nothing playing: the page falls back to its empty state, whose backdrop
    # is a mosaic of the recently played covers.
    "idle": {
        "now": {"playing": False, "mode": "stop", "player_name": None},
        "lyrics": None,
    },
}


# ---------------------------------------------------------------------------
# Generated cover art (SVG rendered to PNG by the same headless Chromium)
# ---------------------------------------------------------------------------

def _wave(y0, amp, period, phase, *, width=600, step=6):
    pts = [
        f"{x},{y0 + amp * math.sin(2 * math.pi * x / period + phase):.1f}"
        for x in range(0, width + step, step)
    ]
    return "M" + " L".join(pts)


def _cover_svg(stops, circles, wave_specs):
    grad = "".join(
        f'<stop offset="{off}" stop-color="{col}"/>' for off, col in stops
    )
    discs = "".join(
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" opacity="{op}"/>'
        for cx, cy, r, op, fill in circles
    )
    waves = "".join(
        f'<path d="{_wave(*spec)}" fill="none" stroke="#ffffff" '
        f'stroke-width="{sw}" opacity="{op}"/>'
        for spec, sw, op in wave_specs
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="600">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="0.3" y2="1">'
        f"{grad}</linearGradient></defs>"
        '<rect width="600" height="600" fill="url(#g)"/>'
        f"{discs}{waves}</svg>"
    )


COVER_SVGS = {
    COVER_ROSE: _cover_svg(
        [(0, "#232a5c"), (0.55, "#8a4d8f"), (1, "#e07ba8")],
        [(180, 200, 150, 0.10, "#ffffff"), (120, 130, 90, 0.12, "#ffffff"),
         (300, 300, 190, 0.07, "#ffffff"), (90, 330, 70, 0.10, "#ffffff")],
        [((330, 26, 300, 0.0), 3, 0.55), ((370, 30, 340, 1.8), 3, 0.35),
         ((410, 24, 280, 3.6), 3, 0.25)],
    ),
    COVER_TEAL: _cover_svg(
        [(0, "#0e2f2a"), (0.55, "#1f6e5d"), (1, "#63c9a8")],
        [(170, 190, 140, 0.10, "#ffffff"), (110, 120, 85, 0.12, "#e8c56b"),
         (300, 290, 185, 0.07, "#ffffff"), (420, 140, 60, 0.10, "#e8c56b")],
        [((330, 22, 260, 0.8), 3, 0.50), ((368, 28, 320, 2.4), 3, 0.32),
         ((406, 22, 300, 4.2), 3, 0.22)],
    ),
    COVER_EMBER: _cover_svg(
        [(0, "#33150f"), (0.55, "#a34a22"), (1, "#f0a04b")],
        [(190, 210, 150, 0.10, "#ffffff"), (130, 140, 90, 0.12, "#ffd9a0"),
         (310, 300, 185, 0.07, "#ffffff"), (450, 180, 65, 0.10, "#ffd9a0")],
        [((335, 24, 290, 0.4), 3, 0.52), ((372, 28, 330, 2.1), 3, 0.34),
         ((410, 22, 270, 3.9), 3, 0.24)],
    ),
}


# Recently played albums: a pile of sleeves under the cover on the desktop
# shots, and the whole backdrop of the empty state's mosaic — which tiles a
# belt several rows deep, hence a set this size. Hues are spread by a step
# coprime with 360 so neighbours never repeat a colour. (hex id, gradient stops)
RECENT_COVERS = [
    (f"dd{i:04x}", [
        (0, f"hsl({(i * 47) % 360} 45% 14%)"),
        (0.55, f"hsl({(i * 47) % 360} 42% 38%)"),
        (1, f"hsl({(i * 47) % 360} 55% 68%)"),
    ])
    for i in range(36)
]

for _cid, _stops in RECENT_COVERS:
    COVER_SVGS[_cid] = _cover_svg(
        _stops,
        [(180, 200, 150, 0.10, "#ffffff"), (300, 300, 190, 0.07, "#ffffff")],
        [((330, 26, 300, 0.0), 3, 0.5), ((380, 24, 320, 2.0), 3, 0.3)],
    )


# ---------------------------------------------------------------------------
# Flask app with the data layer monkeypatched
# ---------------------------------------------------------------------------

SCENARIO = {}      # mutated between captures
COVER_PNGS = {}    # coverid -> PNG bytes, filled once Chromium is up

np_routes.get_active_now_playing = lambda selected_id=None: dict(SCENARIO["now"])
np_routes.get_track_lyrics = lambda track_id: SCENARIO.get("lyrics")
np_routes.get_stats = lambda: FAKE_STATS
np_routes.get_track_stats = lambda track_id: (
    dict(SCENARIO["track_stats"], track_id=track_id) if SCENARIO.get("track_stats") else None
)
np_routes.fetch_cover = lambda coverid, size=None: (COVER_PNGS[coverid], "image/png")
# Recently played covers feed the pile under the cover on the desktop shots.
np_routes.get_recent_album_covers = lambda limit=16: [
    cid for cid, _stops in RECENT_COVERS
][:limit]


def _fake_web_lyrics(**_kw):
    """The page (in auto mode) always asks the web: for a synced upgrade when
    the library has lyrics (return nothing, it keeps them), or from scratch
    when it doesn't (return the scenario's synced text with its provider)."""
    return {
        "lyrics": None,
        "synced": SCENARIO.get("web_lyrics"),
        "source": SCENARIO.get("web_source"),
    }


np_routes.fetch_lyrics = _fake_web_lyrics


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------

# Everything visible and settled: cover decoded, accent sampled from it,
# karaoke line highlighted, web search finished (the source chip names where
# the lyrics on screen came from, and no longer says a search is running).
READY_JS = """
() => {
    const cover = document.getElementById('np-cover-img');
    const chip = document.getElementById('np-lyrics-source');
    return document.documentElement.style.getPropertyValue('--accent-color') !== ''
        && cover && cover.naturalWidth > 0
        && !!document.querySelector('.lrc-line.active')
        && chip && !chip.hidden && !searching;
}
"""

# Nothing playing: the empty state's mosaic laid out, every tile loaded and
# revealed (they fade in one by one).
MOSAIC_READY_JS = """
() => {
    const tiles = document.querySelectorAll('.np-mosaic-tile');
    return document.getElementById('now-playing').classList.contains('is-empty')
        && tiles.length > 0
        && [...tiles].every(i => i.complete && i.classList.contains('is-shown'));
}
"""

# The record sized to its box, its label (the cover) loaded.
VINYL_READY_JS = """
() => {
    const label = document.querySelector('.np-lyrics.is-roomy .np-vinyl-label');
    return document.documentElement.style.getPropertyValue('--accent-color') !== ''
        && label && label.complete && label.naturalWidth > 0;
}
"""

# Stops the record at a fixed angle, so the capture only changes with the code.
STILL_VINYL_JS = (
    "() => document.getAnimations().filter(a => a.animationName === 'np-spin')"
    ".forEach(a => { a.pause(); a.currentTime = 700; })"
)

# The mosaic backs the playing card too: every tile loaded and revealed.
MOSAIC_SHOWN_JS = """
() => {
    const tiles = document.querySelectorAll('.np-mosaic-tile');
    return tiles.length > 0 && [...tiles].every(i => i.complete && i.classList.contains('is-shown'));
}
"""

# The playing track's group unfolded, past its 300ms transition.
TRACK_STATS_SHOWN_JS = """
() => {
    const box = document.getElementById('track-stats');
    return !box.hidden && !box.classList.contains('is-gone')
        && document.getAnimations().every(a => !box.contains(a.effect && a.effect.target));
}
"""

PLAYING_JS = "() => !document.getElementById('now-playing').classList.contains('is-empty')"
OPEN_ZOOM_JS = "() => document.getElementById('np-cover-button').click()"

FOLD_ALBUM_ARTISTS_JS = (
    "() => document.querySelector('[data-stat=\"artists_total\"]')"
    ".closest('.stat-group').querySelector('.stat-group-title').click()"
)

ANDROID_BRIDGE_JS = (
    "window.LyrionApp = { openMenu: function () {}, openSettings: function () {} };"
)

# Margin left around an element-only capture.
CROP_PAD = 14

DESKTOP = MappingProxyType({"width": 1440, "height": 820})
PHONE = MappingProxyType({"width": 390, "height": 844})


class Shot(NamedTuple):
    """One capture: which scenario, in what browser, and what to shoot.

    `action` is JS run once the page is ready (opening the enlarged cover, for
    one), `settle` the pause that follows it, `element` a selector to shoot
    instead of the viewport, and `frame` wraps the result in the phone bezel.
    """
    track: str
    locale: str = "en-US"
    viewport: Mapping[str, int] = DESKTOP
    dpr: int = 1
    android: bool = False
    ready: str = READY_JS
    action: str = ""
    settle: int = 0
    element: str = ""
    frame: bool = False


def capture(browser, base_url, shot):
    """Point a fresh browser context at the app showing `shot` and return its
    PNG screenshot."""
    SCENARIO.clear()
    SCENARIO.update(TRACKS[shot.track])
    ctx = browser.new_context(
        locale=shot.locale, viewport=dict(shot.viewport), device_scale_factor=shot.dpr,
    )
    if shot.android:
        ctx.add_init_script(ANDROID_BRIDGE_JS)
    page = ctx.new_page()
    page.goto(base_url)
    page.wait_for_function(shot.ready)
    page.wait_for_function(MOSAIC_SHOWN_JS)
    if SCENARIO.get("track_stats"):
        page.wait_for_function(TRACK_STATS_SHOWN_JS)
    # Past the lyrics scroll settling and the pile's 300ms debounced re-render.
    page.wait_for_timeout(400)
    # The pile renders only in the wide desktop layout (CSS min-width 1081px,
    # min-height 600px), and a loaded sleeve paints blank until decoded.
    wide = shot.viewport["width"] >= 1081 and shot.viewport["height"] >= 600
    if wide and page.evaluate(PLAYING_JS):
        page.wait_for_function(
            "() => { const s = document.querySelectorAll('.np-recent-sleeve img');"
            " return s.length > 0 && [...s].every(i => i.complete && i.naturalWidth > 0); }")
        page.evaluate(
            "() => Promise.all([...document.querySelectorAll('.np-recent-sleeve img')]"
            ".map(i => i.decode().catch(() => {})))")
        page.wait_for_timeout(300)
    if shot.action:
        page.evaluate(shot.action)
        page.wait_for_timeout(shot.settle)
    png = crop(page, shot.element) if shot.element else page.screenshot()
    ctx.close()
    return frame_phone(browser, png) if shot.frame else png


def crop(page, selector):
    """Screenshot one element with a margin on three sides, so text sitting
    flush against its box (the lyrics source line) isn't shaved by the edge.
    The top edge is kept as it is: every element captured here has a
    neighbouring line right above it, which a margin would drag in."""
    box = page.locator(selector).bounding_box()
    view = page.viewport_size
    x = max(box["x"] - CROP_PAD, 0)
    return page.screenshot(clip={
        "x": x, "y": box["y"],
        "width": min(box["width"] + 2 * CROP_PAD, view["width"] - x),
        "height": min(box["height"] + CROP_PAD, view["height"] - box["y"]),
    })


def render_cover(browser, svg):
    """Rasterise an SVG cover to PNG bytes with the browser already running."""
    ctx = browser.new_context(viewport={"width": 600, "height": 600})
    page = ctx.new_page()
    page.set_content(f"<body style='margin:0'>{svg}</body>")
    png = page.screenshot()
    ctx.close()
    return png


FRAME_HTML = """
<body style="margin:0; background:transparent;
             display:flex; justify-content:center; align-items:flex-start;">
<div id="phone" style="width:410px; padding:10px; box-sizing:border-box;
                       border-radius:42px; background:#0b0d12;">
  <div style="border-radius:32px; overflow:hidden; background:#101216;">
    <div style="position:relative; height:30px; display:flex; align-items:center;
                justify-content:space-between; padding:0 20px;
                font:600 12px system-ui,sans-serif; color:#c7ccd6;">
      <span>14:32</span>
      <div style="position:absolute; left:50%; top:9px; margin-left:-6px;
                  width:12px; height:12px; border-radius:50%; background:#000;"></div>
      <svg width="34" height="12" viewBox="0 0 34 12" fill="#c7ccd6">
        <path d="M6 10.5 1.5 5.4A7.6 7.6 0 0 1 6 3.8a7.6 7.6 0 0 1 4.5 1.6z"/>
        <rect x="14" y="2" width="16" height="8" rx="2"
              fill="none" stroke="#c7ccd6"/>
        <rect x="15.5" y="3.5" width="10" height="5" rx="1"/>
        <rect x="31" y="4.5" width="2" height="3" rx="1"/>
      </svg>
    </div>
    <img src="data:image/png;base64,{b64}" style="display:block; width:390px;">
  </div>
</div>
</body>
"""


def frame_phone(browser, screenshot_png):
    """Wrap a raw phone capture in a minimal device frame (bezel, status bar,
    punch-hole camera) so the app screenshot reads as 'the Android app'."""
    ctx = browser.new_context(
        viewport={"width": 440, "height": 960}, device_scale_factor=2,
    )
    page = ctx.new_page()
    page.set_content(FRAME_HTML.replace(
        "{b64}", base64.b64encode(screenshot_png).decode("ascii")
    ))
    png = page.locator("#phone").screenshot(omit_background=True)
    ctx.close()
    return png


SHOTS = {
    "dashboard-en.png": Shot("rose", action=FOLD_ALBUM_ARTISTS_JS, settle=300),
    "dashboard-fr.png": Shot("rose", locale="fr-FR", action=FOLD_ALBUM_ARTISTS_JS, settle=300),
    "dashboard-mobile.png": Shot("teal", locale="fr-FR", viewport=PHONE, dpr=2),
    "dashboard-app.png": Shot("ember", viewport=PHONE, dpr=2, android=True, frame=True),
    # Demo gallery: one feature per capture, cropped to what it shows.
    "demo-cover-zoom.png": Shot("rose", action=OPEN_ZOOM_JS, settle=600),
    "demo-lyrics.png": Shot("teal", locale="fr-FR", dpr=2, element=".np-lyrics-block"),
    "demo-instrumental.png": Shot(
        "interlude", dpr=2, ready=VINYL_READY_JS, action=STILL_VINYL_JS, element=".np-lyrics-block",
    ),
    "demo-recent.png": Shot("rose", dpr=2, element=".np-side"),
    "demo-stats.png": Shot("ember", dpr=2, action=FOLD_ALBUM_ARTISTS_JS, settle=300, element=".stats-panel"),
    "demo-empty.png": Shot("idle", ready=MOSAIC_READY_JS),
}


def main():
    """Serve the mocked app on a random port and write every screenshot."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out", default=os.path.join(REPO_ROOT, "docs", "screenshots"),
        help="output directory (default: docs/screenshots)",
    )
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)

    server = make_server("127.0.0.1", 0, create_app())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_port}/"

    with sync_playwright() as p:
        launch = {}
        if os.environ.get("CHROMIUM_PATH"):
            launch["executable_path"] = os.environ["CHROMIUM_PATH"]
        browser = p.chromium.launch(**launch)

        for coverid, svg in COVER_SVGS.items():
            COVER_PNGS[coverid] = render_cover(browser, svg)

        shots = {
            name: capture(browser, base_url, shot) for name, shot in SHOTS.items()
        }
        browser.close()

    for name, png in shots.items():
        path = os.path.join(args.out, name)
        with open(path, "wb") as fh:
            fh.write(png)
        print(f"wrote {path} ({len(png) // 1024} KiB)")


if __name__ == "__main__":
    main()
