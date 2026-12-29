"""Compare every endpoint of the plugin with the Flask app reading the same running Lyrion.

    python plugin/t/parity.py --lyrion http://localhost:9000 --flask http://localhost:1111

Both must use the same lyrics providers. Drives the first connected player, so not for a server in use.
"""

import argparse
import json
import sys
import time

import requests

# Counts down between the two calls, or depends on the clock.
VOLATILE = {"time", "now", "retry_after"}
# A path of Lyrion's for the plugin, an absolute URL for Flask.
PLUGIN_SPECIFIC = {"artwork_url"}


def without(value, keys):
    if isinstance(value, dict):
        return {k: without(v, keys) for k, v in value.items() if k not in keys}
    return [without(v, keys) for v in value] if isinstance(value, list) else value


def typed(value):
    """`value` with whole floats as ints: Perl has no 12.0."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: typed(v) for k, v in value.items()}
    return [typed(v) for v in value] if isinstance(value, list) else value


class Parity:
    def __init__(self, lyrion, flask):
        self.lyrion, self.flask = lyrion, flask
        self.failures = self.checks = 0

    def command(self, player, *args):
        answer = requests.post(f"{self.lyrion}/jsonrpc.js", timeout=10, json={
            "id": 1, "method": "slim.request", "params": [player, list(args)]})
        return answer.json()["result"]

    def check(self, path, label=None, **params):
        """Compare status and JSON of one endpoint, and return the plugin's answer."""
        ours = requests.get(f"{self.lyrion}/dashboard/{path}", params=params, timeout=30)
        theirs = requests.get(f"{self.flask}/{path}", params=params, timeout=30)
        ignored = VOLATILE | PLUGIN_SPECIFIC
        self.checks += 1
        label = label or f"{path} {params or ''}"
        if ours.status_code != theirs.status_code:
            return self.fail(label, theirs.status_code, ours.status_code)
        if theirs.status_code != 200:
            return None
        mine, reference = (json.dumps(typed(without(r.json(), ignored)), sort_keys=True) for r in (ours, theirs))
        if mine != reference:
            return self.fail(label, reference, mine)
        print(f"ok    {label}")
        return ours.json()

    def check_cover(self, path, **params):
        ours, theirs = (requests.get(f"{base}/{path}", params=params, timeout=30)
                        for base in (f"{self.lyrion}/dashboard", self.flask))
        self.checks += 1
        if ours.content != theirs.content or ours.headers["Content-Type"] != theirs.headers["Content-Type"]:
            self.fail(path, f"{len(theirs.content)} bytes", f"{len(ours.content)} bytes")
        else:
            print(f"ok    {path} {params or ''}")

    def fail(self, label, reference, mine):
        self.failures += 1
        print(f"FAIL  {label}\n      flask:  {reference}\n      plugin: {mine}")

    def run(self):
        # First: the skips below reach the two statistics caches at different times.
        self.check("stats.json")
        player = next(p["playerid"] for p in self.command("", "players", 0, 100)["players_loop"] if p["connected"])
        self.command(player, "stop")
        time.sleep(2.5)
        self.check("now-playing.json", "now playing: stopped")

        tracks = self.command("", "titles", 0, 12, "tags:adcl", "sort:id")["titles_loop"]
        for track in tracks:
            self.command(player, "playlistcontrol", "cmd:load", f"track_id:{track['id']}")
            time.sleep(2.5)
            now = self.check("now-playing.json", f"now playing: {track['title']}")
            self.check("track-stats.json", track_id=track["id"])
            if now:
                self.check("now-playing.json", "now playing: known track",
                           known="|".join(str(now[k] or "") for k in ("track_id", "title", "artist", "album")))
        self.command(player, "pause", "1")
        time.sleep(2.5)
        self.check("now-playing.json", "now playing: paused")
        self.command(player, "stop")

        for value in ("", "abc", "0", "-1", "999999", "1;2", "1" * 30):
            self.check("track-stats.json", track_id=value)
        played = requests.get(f"{self.flask}/recent-covers.json", timeout=10).json()
        # Without any play the mosaic is a random draw.
        for path in ("recent-covers.json", "mosaic-covers.json") if played else ("recent-covers.json",):
            for limit in ("", "0", "3", "-5", "1000", "x"):
                self.check(path, limit=limit)
        for cover in [t["coverid"] for t in tracks if t.get("coverid")][:2] + ["0"]:
            for size in ({}, {"size": 300}, {"size": 5}, {"size": 9999}, {"size": "x"}):
                self.check_cover(f"cover/{cover}.jpg", **size)
        for path in ("cover/xyz.jpg", "nope", "static/nope.js"):
            self.check(path)
        health = requests.get(f"{self.lyrion}/dashboard/health", timeout=5).json()
        if (health["status"], health["app"]) != ("ok", "lyrion-dashboard"):
            self.fail("health", "ok", health)
        for title in ("Hysteria", "Nothing here"):
            self.check("lyrics.json", track_id=1, artist="Muse", title=title, album="Absolution", duration=200)
        self.check("lyrics.json", artist="", title="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lyrion", default="http://localhost:9000")
    parser.add_argument("--flask", default="http://localhost:1111")
    options = parser.parse_args()
    parity = Parity(options.lyrion, options.flask)
    parity.run()
    print(f"{parity.checks} comparisons, {parity.failures} differences")
    sys.exit(1 if parity.failures else 0)
