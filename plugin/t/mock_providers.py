"""Stand-in for LRCLIB and NetEase, answering from a scenario set.

One server answers both APIs: pass its address as LD_LRCLIB_SITE, and with /api appended as
LD_NETEASE_BASE. A scenario is found by its title, whichever spelling a provider asks for.

An answer is a dict: status (200), body (JSON) or raw (bytes), delay (seconds), gzip, chunked, location,
and break: "drop" (no answer), "cut" (half the body), "stall" (the connection hangs in the body) or
"headers" (it hangs in the headers).

Run alone, it serves the scenarios on --port until interrupted.
"""

import argparse
import gzip
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

LRC = "[00:12.00] la la la"
STALL_SECONDS = 9
NOT_FOUND = {"status": 404, "body": {"code": 404, "name": "TrackNotFound"}}


def record(rec_id, synced=None, plain="la la la", album="Absolution", duration=200, **extra):
    """An LRCLIB record."""
    return {"id": rec_id, "trackName": "t", "artistName": "a", "albumName": album, "duration": duration,
            "instrumental": False, "plainLyrics": plain, "syncedLyrics": synced, **extra}


def song(song_id, name, artists, millis=200000, album="Absolution"):
    """A NetEase search hit."""
    return {"id": song_id, "name": name, "ar": [{"name": a} for a in artists], "al": {"name": album}, "dt": millis}


def songs(*hits):
    return {"body": {"result": {"songs": list(hits), "songCount": len(hits)}, "code": 200}}


def lyric(text):
    return {"body": {"lrc": {"version": 3, "lyric": text}, "code": 200}}


def body(data):
    return {"body": data}


# pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-statements,line-too-long
def scenario(name, get=None, search=None, hits=None, text=None, artist="Muse", title=None, album="Absolution", duration="200"):
    """One track and what the providers say of it.

    `search` is one answer for every LRCLIB search, or a dict by attempt: album, any, loose-album, loose."""
    title = title or f"song {name}"
    return {"name": name, "args": {"artist": artist, "title": title, "album": album, "duration": duration},
            "get": get or NOT_FOUND, "search": search or body([]), "songs": hits or songs(), "lyric": text or lyric("")}


def _lrclib_scenarios():
    yield scenario("getsynced", get=body(record(1, LRC)))
    yield scenario("getplain", get=body(record(1)))
    yield scenario("getplainupgraded", get=body(record(1, plain="from get")), search=body([record(2), record(3, LRC)]))
    yield scenario("getinsearch", get=body(record(1)), search=body([record(1), record(2, LRC, album="Other")]))
    yield scenario("getinplainsearch", get=body(record(1)), search=body([record(1), record(2, plain="other")]))
    yield scenario("getotherlength", get=body(record(1, LRC, duration=320)))
    yield scenario("getotherlengthupgraded", get=body(record(1, LRC, duration=320)), search=body([record(2, LRC, duration=201)]))
    yield scenario("getnull", get=body(None), search=body([record(2)]))
    yield scenario("getempty", get=body({}))
    yield scenario("getemptysearch", get=body({}), search=body([record(2, LRC)]))
    yield scenario("getlist", get=body([1]), search=body([record(2, LRC)]))
    yield scenario("getmalformed", get={"raw": b"<html>busy"}, search=body([record(2, LRC)]))
    yield scenario("getempty200", get={"raw": b""}, search=body([record(2)]))
    yield scenario("getdropped", get={"break": "drop"}, search=body([record(2, LRC)]))
    yield scenario("getcut", get={"body": record(1, LRC), "break": "cut"}, search=body([record(2)]))
    yield scenario("getinstrumental", get=body(record(1, None, None, instrumental=True)))
    yield scenario("searchlater", search={"album": body([record(2)]), "any": body([record(3, LRC)])})
    yield scenario("searchplainthenplain", search={"album": body([record(2)]), "any": body([record(3, plain="x"), record(4)])})
    yield scenario("getplainthentwoplain", get=body(record(1)),
                   search={"album": body([record(1)]), "any": body([record(3, plain="x"), record(1)])})
    yield scenario("article", artist="Les Fatals Picards", search={"loose": body([record(5, LRC)])})
    yield scenario("articletitle", title="The song articletitle", search={"loose-album": body([record(5, LRC)])})
    yield scenario("articleonly", artist="The ", search={"loose": body([record(5, LRC)])})
    yield scenario("noalbum", album="", search=body([record(5)]))
    yield scenario("otherlength", search=body([record(2, LRC, duration=419), record(3, plain="right recording")]))
    yield scenario("onlyotherlength", search=body([record(2, LRC, duration=419), record(3, duration=300)]))
    yield scenario("edges", search=body([record(i, LRC, album=str(d), duration=d) for i, d in
                                         enumerate([203.01, 196.99, 203, 197, 200.5, 199.5, None, 0, 200.25, "199.9"])]))
    yield scenario("cap", search=body([record(i, LRC, album=f"A{i}") for i in range(12)] + [record(90, album="P")]))
    yield scenario("plainbehind", search=body([record(2, album="P1", duration=203), record(3, LRC, album="S1"),
                                               record(4, album="P2"), record(5, LRC, album="S2", duration=201)]))
    yield scenario("noids", get=body(record(None)), search=body([record(None, LRC), record(None)]))
    yield scenario("stringids", get=body(record(1)), search=body([record("x1", LRC), record(1)]))
    yield scenario("emptytexts", search=body([record(2, "", ""), record(3, "", "words")]))
    yield scenario("textzero", get=body(record(1, None, "0")))
    yield scenario("syncedonly", get=body(record(1, LRC, None)))
    yield scenario("unicode", artist="Björk & Sigur Rós", title="song unicode Jóga ’’ 你好 🎵", album="Ágætis byrjun",
                   get=body(record(1, "[00:01.00] été 🎵 \u2028 你好", "été 🎵 \u2028 你好\u0000\u0007 \"\\", "Ágætis")))
    yield scenario("reserved", artist="AC/DC", title="song reserved a+b=c & d?e#f%20;~*'()", album="50% off",
                   search=body([record(1, LRC)]))
    yield scenario("badutf8", get={"raw": json.dumps(record(1, LRC, "bad X"), ensure_ascii=False).replace("X", "\udce9")
                                   .encode("utf-8", "surrogateescape")})
    for length in ("200.4", "", "0", "abc", " 200 ", "2e2", "1_99.5", "nan", "inf", "-5", "-0.5", "200.", ".5", "1e400", "0x10"):
        key = "duration" + "".join(c if c.isalnum() else f"-{ord(c)}-" for c in length)
        yield scenario(key, duration=length, search=body([record(2, LRC, duration=201), record(3, LRC, duration=None)]))
    yield scenario("gzip", get={"body": record(1, LRC, "été" * 500), "gzip": True})
    yield scenario("bigbody", search=body([record(i, LRC, "words " * 20000) for i in range(6)]))
    yield scenario("biggzip", search={"body": [record(i, LRC, f"words {i} " * 9000) for i in range(6)], "gzip": True})
    yield scenario("chunked", get={"body": record(1, LRC, "été" * 9000), "chunked": True})
    yield scenario("redirect", get={"status": 302, "location": "/api/moved"})
    yield scenario("redirectloop", get={"status": 302, "location": "/api/loop"}, search=body([record(2)]))
    yield scenario("searchmalformed", search={"raw": b"[{"})
    yield scenario("searchmalformedwithget", get=body(record(1)), search={"raw": b"[{"})
    yield scenario("searchobject", search=body({"error": "x"}))
    yield scenario("searchnull", search=body(None))
    yield scenario("searchmixed", search=body([record(1, LRC), "x"]))
    yield scenario("slow", get={"body": record(1, LRC), "delay": 1})
    for status in (400, 404, 418, 429, 500, 502, 503):
        yield scenario(f"get{status}", get={"status": status, "body": {}}, search=body([record(2, LRC)]))
        yield scenario(f"search{status}", search={"status": status, "body": {}})
        yield scenario(f"laterget{status}", get=body(record(1)), search={"status": status, "body": {}})
        yield scenario(f"later{status}", search={"album": body([record(2)]), "any": {"status": status, "body": {}}})
    yield scenario("get204", get={"status": 204, "raw": b""}, search=body([record(2, LRC)]))
    for broken in ("drop", "cut", "stall", "headers"):
        yield scenario(f"search{broken}", search={"body": [record(1, LRC)], "break": broken})
        yield scenario(f"searchget{broken}", get=body(record(1)), search={"body": [record(1, LRC)], "break": broken})
    yield scenario("searchchunkedcut", search={"body": [record(1, LRC, "x" * 9000)], "chunked": True, "break": "cut"})
    yield scenario("searchchunkedbad", search={"raw": b"[{", "chunked": True})
    yield scenario("getstall", get={"body": record(1, LRC), "break": "stall"}, search=body([record(2)]))
    yield scenario("getlate", get={"body": record(1, LRC), "delay": 4}, search=body([record(2, LRC)]))
    yield scenario("searchlate", search={"body": [record(1, LRC)], "delay": 4})


def _netease_scenarios():
    credits_lrc = ("[00:00.000] 作词 : X\n[00:01.000]作曲：Y\n[00:02.0] 编曲 : Z\n[00:03.00]制作人: W\n[by:someone]\n"
                   "[00:12.34]la la\n[00:15.00]词语 不是\n[00:16.00]曲 : no")

    def named(name, artists=("Muse",), **extra):
        return song(7, f"song {name}", artists, **extra)

    def netease(name, *hits, text=None, **kwargs):
        return scenario(name, hits=songs(*(hits or (named(name),))), text=text or lyric(LRC), **kwargs)

    yield netease("nsynced")
    yield netease("nupgrade", get=body(record(1)))
    yield netease("ncredits", text=lyric(credits_lrc))
    yield netease("ncreditsonly", text=lyric("[00:00.000] 作词 : X\n[00:01.000] 作曲 : Y"))
    yield netease("nplain", text=lyric("  la la\r\nla\x0bla\u2028la \x85 la  \n"))
    yield netease("nplainafterplain", get=body(record(1, plain="first")), text=lyric("second"))
    yield netease("nseparators", text=lyric("[00:01.00]a\r[00:02.00] 词:b\x1c[00:03.00]c\x0c\x1f"))
    yield netease("nohour", text=lyric("[0:1.00]a\nb"))
    yield netease("nemptylyric", text=lyric(None))
    yield netease("nnolyric", text=body({"nolyric": True, "code": 200}))
    yield netease("nlyricodd", text=body({"lrc": "x"}))
    yield netease("nlyriclist", text=body([1]))
    yield netease("nlyricnull", text=body(None))
    yield netease("nlyricnumber", text=lyric(12))
    yield netease("nlyric404", text={"status": 404, "body": {}})
    yield netease("nlyric500", text={"status": 500, "body": {}})
    yield netease("nlyricmalformed", text={"raw": b"{"})
    yield netease("nlyricdrop", text={"break": "drop"})
    yield netease("nother", song(1, "Another", ["Muse"]))
    yield netease("notherartist", named("notherartist", ["Radiohead"]))
    yield netease("nlength", named("nlength", millis=203000), dict(named("nlength", millis=200400), id=8))
    yield netease("ntoolong", named("ntoolong", millis=203100))
    yield netease("nnolength", named("nnolength", millis=0), dict(named("nnolength", millis=202000), id=8))
    yield netease("nstringlength", named("nstringlength", millis="900000"))
    yield netease("nfloatlength", named("nfloatlength", millis=200000.5))
    yield netease("nnoid", dict(named("nnoid"), id=0), dict(named("nnoid"), id=None))
    yield netease("nbigid", dict(named("nbigid"), id=2099999999999))
    yield netease("noddhits", "x",
                  None, {"id": 3}, {"id": 4, "name": "song noddhits", "ar": [None, {"name": "Muse"}, {}], "al": None})
    yield netease("nduet", named("nduet", ["Someone", "Muse"]))
    yield netease("ntrio", named("ntrio", ["Carole Fredericks", "Jean-Jacques Goldman", "Michael Jones"]),
                  artist="Fredericks, Goldman, Jones")
    yield netease("ncjk", song(7, "song ncjk 山川 (Live)", ["李荣浩"]), artist="李荣浩", title="song ncjk 山川")
    yield netease("nnoduration", named("nnoduration", millis=900000), duration="")
    for name, answer in (
        ("nencrypted", body({"result": "35b1748964af8a7c", "code": 200})), ("nblocked", body({"code": -462, "message": "x"})),
        ("nlist", body([1])), ("nnull", body(None)), ("nnosongs", body({"result": {"songCount": 0}, "code": 200})),
        ("nnullsongs", body({"result": {"songs": None}})), ("nmalformed", {"raw": b"nope"}), ("ndrop", {"break": "drop"}),
        ("n404", {"status": 404, "body": {}}), ("n429", {"status": 429, "body": {}}), ("n500", {"status": 500, "body": {}}),
        ("nlate", {"body": {}, "delay": 8}),
    ):
        yield scenario(name, hits=answer)
        yield scenario(f"{name}plain", get=body(record(1)), hits=answer)
        yield scenario(f"{name}down", get={"status": 503, "body": {}}, hits=answer)


def _random_scenarios(count, seed=15):
    rng = random.Random(seed)

    def records():
        return [record(rng.randrange(8), rng.choice([None, "", LRC, f"[00:0{i}.00] x"]), rng.choice([None, "", "0", f"plain {i}"]),
                       rng.choice([None, "", "Deluxe", f"A{i}"]), rng.choice([None, 0, 200, 201, 199.6, 200.123456, 203, 204, 260]))
                for i in range(rng.randrange(9))]

    def answer(data):
        return rng.choice([data] * 9 + [{"status": rng.choice([404, 429, 500, 503]), "body": {}}])

    for number in range(count):
        name = f"random{number}x"
        found = (records() + [None])[0]
        yield scenario(
            name, artist=rng.choice(["Muse", "The Muse", "Les Muses"]), album=rng.choice(["", "Absolution"]),
            duration=rng.choice(["", "200", "200.1", "201.9", "250"]),
            get=answer(body(found) if found else NOT_FOUND),
            search={key: answer(body(records())) for key in ("album", "any", "loose-album", "loose")},
            hits=answer(songs(*(song(i + 1, f"song {name}" + rng.choice(["", " (Live)", " two"]), [rng.choice(["Muse", "The Muses", "X"])],
                                     rng.choice([0, 200000, 201500, 260000])) for i in range(rng.randrange(4))))),
            text=lyric(rng.choice(["", "words", LRC])))


def _self_test_scenarios():
    down = {"status": 503, "body": {}}
    yield scenario("selfslow", title="selfslow", get={"body": record(1, LRC), "delay": 0.5})
    yield scenario("selfmiss", title="selfmiss")
    yield scenario("selfdown", title="selfdown", get=down, hits={"break": "drop"})
    yield scenario("selfhalf", title="selfhalf", get=body(record(1)), hits={"break": "drop"})
    yield scenario("selfkept", title="selfkept", get=body(record(1, LRC)), hits=down)
    yield scenario("selfbroken", title="selfbroken", hits=songs(song(1, "selfbroken", ["Muse"])), text=lyric(LRC))
    yield scenario("selfstall", title="selfstall", get={"status": 404, "body": {}},
                   search={"body": [], "break": "headers"}, hits={"break": "drop"})


def scenarios(fuzzed=250):
    """The scenarios to compare: hand-written ones, then `fuzzed` generated ones, always the same."""
    return [*_lrclib_scenarios(), *_netease_scenarios(), *_random_scenarios(fuzzed)]


class MockProviders(ThreadingHTTPServer):
    """The server; `calls` holds, by scenario name, the (path, sorted query) pairs asked, in order."""

    daemon_threads = True
    request_queue_size = 256

    def __init__(self, port=0):
        super().__init__(("127.0.0.1", port), _Handler)
        self.site = f"http://127.0.0.1:{self.server_port}"
        self.calls = {}
        self.agents = set()
        self.lock = threading.Lock()
        self.known = [*scenarios(), *_self_test_scenarios()]
        self.songs = {}
        for index, known in enumerate(self.known):
            self._number_songs(index, known)

    def _number_songs(self, index, known):
        """Give each scenario's songs ids of their own, since a lyric call carries nothing else."""
        result = known["songs"].get("body", {})
        result = result.get("result") if isinstance(result, dict) else None
        for hit in (result.get("songs") or []) if isinstance(result, dict) else []:
            if isinstance(hit, dict) and hit.get("id"):
                hit["id"] += (index + 1) * 1000
                self.songs[str(hit["id"])] = known

    def start(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def handle_error(self, request, client_address):
        """A client that gives up on a slow answer is part of the scenarios."""


class _Handler(BaseHTTPRequestHandler):
    server_version = "mock"

    def log_message(self, format, *args):  # pylint: disable=redefined-builtin
        pass

    def _scenario(self, query):
        wanted = query.get("track_name") or query.get("s") or query.get("title") or ""
        words = wanted.split()
        return next((s for s in self.server.known if s["args"]["title"].split()[-1] in words), None)

    def _choose(self, path, query):
        if path in ("/api/moved", "/api/loop"):
            return None, body(record(1, LRC, "moved")) if path == "/api/moved" else {"status": 302, "location": path}
        if path == "/api/song/lyric":
            found = self.server.songs.get(query["id"])
            return found, found["lyric"] if found else NOT_FOUND
        found = self._scenario(query)
        if not found:
            return None, NOT_FOUND
        if path == "/api/get":
            return found, found["get"]
        if path == "/api/cloudsearch/pc":
            return found, found["songs"]
        answer = found["search"]
        if path == "/api/search" and not {"album", "any", "loose-album", "loose"}.isdisjoint(answer):
            loose = (query["artist_name"], query["track_name"]) != (found["args"]["artist"], found["args"]["title"])
            attempt = ("loose-album" if loose else "album") if "album_name" in query else "loose" if loose else "any"
            return found, answer.get(attempt, body([]))
        return found, answer

    def do_GET(self):  # pylint: disable=invalid-name
        """Answer both providers' endpoints, and /count?title= with the number of LRCLIB calls for a title."""
        url = urlsplit(self.path)
        query = dict(parse_qsl(url.query, keep_blank_values=True, errors="strict"))
        if url.path == "/count":
            count = sum(path in ("/api/get", "/api/search") for path, _ in self.server.calls.get(query["title"], []))
            return self._write({"body": count})
        found, answer = self._choose(url.path, query)
        with self.server.lock:
            self.server.agents.add((url.path.split("/")[2], self.headers["User-Agent"], self.headers["Referer"]))
            if found:
                self.server.calls.setdefault(found["name"], []).append((url.path, sorted(query.items())))
        return self._write(answer)

    def _write(self, answer):
        time.sleep(answer.get("delay", 0))
        broken = answer.get("break")
        if broken == "drop":
            return
        payload = answer["raw"] if "raw" in answer else json.dumps(answer.get("body"), ensure_ascii=False).encode()
        if broken == "headers":
            self.wfile.write(b"HTTP/1.0 200 OK\r\nContent-Type: appli")
            time.sleep(STALL_SECONDS)
            return
        if answer.get("chunked"):
            self.protocol_version = "HTTP/1.1"
        self.send_response(answer.get("status", 200))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if "location" in answer:
            self.send_header("Location", answer["location"])
        if answer.get("gzip"):
            payload = gzip.compress(payload)
            self.send_header("Content-Encoding", "gzip")
        if answer.get("chunked"):
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            for start in range(0, len(payload) // (2 if broken else 1), 5000):
                part = payload[start:start + 5000]
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
            self.wfile.write(b"" if broken else b"0\r\n\r\n")
            return
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload[:len(payload) // 2] if broken else payload)
        if broken == "stall":
            self.wfile.flush()
            time.sleep(STALL_SECONDS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8099)
    MockProviders(parser.parse_args().port).serve_forever()
