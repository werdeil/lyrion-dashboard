"""Compare the plugin's lyrics search with services/lyrics.py, on the same mock providers.

LYRION_SRC names a Lyrion source tree. Run with the repository's Python environment:
LYRION_SRC=~/slimserver python plugin/t/lyrics_compare.py
"""

import json
import math
import os
import random
import subprocess
import sys
import unicodedata
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
os.environ.update(LYRICS_PROVIDERS="lrclib,netease", LRCLIB_TIMEOUT="2")

# pylint: disable=wrong-import-position,wrong-import-order,import-error,protected-access,line-too-long,too-many-locals
import services.lyrics as L
from mock_providers import MockProviders, scenarios

LYRION = os.environ.get("LYRION_SRC", "")


def run_plugin(mode, work, mock=None):
    """Run the Perl harness in `mode` and return its decoded answer."""
    env = {**os.environ, "LC_ALL": "C.UTF-8"}
    if mock:
        env.update(LD_LRCLIB_SITE=mock.site, LD_NETEASE_BASE=f"{mock.site}/api")
    done = subprocess.run(["perl", str(HERE / "lyrics_harness.pl"), LYRION, str(HERE.parent / "src"), mode],
                          input=json.dumps(work).encode(), env=env, capture_output=True, timeout=100, check=False)
    if done.returncode:
        raise AssertionError(done.stderr.decode() + done.stdout.decode()[-2000:])
    return done.stdout.decode()


def _comparable(value):
    """JSON::XS writes 15 significant digits, Python up to 17."""
    if isinstance(value, float):
        return float(f"{value:.15g}")
    if isinstance(value, dict):
        return {k: _comparable(v) for k, v in value.items()}
    return [_comparable(v) for v in value] if isinstance(value, list) else value


@unittest.skipUnless(LYRION, "LYRION_SRC is not set")
class LyricsCompareTest(unittest.TestCase):
    maxDiff = None

    def test_same_results_and_same_calls(self):
        self.compare(scenarios(), 3)

    def test_same_results_at_other_tolerances(self):
        cases = [case for case in scenarios() if case["name"].startswith("random")]
        for tolerance in (0, 1, 30):
            self.compare(cases, tolerance)

    def compare(self, cases, tolerance):
        jobs = [{"track_id": str(i), **case["args"]} for i, case in enumerate(cases)]

        reference = MockProviders().start()
        L._cache.clear()
        with patch.multiple(L, LRCLIB_SITE=reference.site, LRCLIB_BASE=f"{reference.site}/api", NETEASE_BASE=f"{reference.site}/api",
                            VERIFY_DURATION_TOLERANCE=tolerance), \
                patch.dict(os.environ, NO_PROXY="*"), ThreadPoolExecutor(32) as pool:
            expected = list(pool.map(lambda job: L.fetch_lyrics(**job), jobs))
        cached = len(L._cache)

        mock = MockProviders().start()
        prefs = {"lyricsProviders": "lrclib,netease", "lrclibTimeout": 2, "durationTolerance": tolerance}
        answer = json.loads(run_plugin("fetch", {"prefs": prefs, "jobs": jobs}, mock))

        for case, want, got, calls in zip(cases, expected, answer["results"], answer["calls"]):
            name = case["name"]
            with self.subTest(name, tolerance=tolerance):
                self.assertEqual(calls, 1)
                self.assertEqual(got, _comparable(want))
                self.assertEqual(json.dumps(got.get("versions")), json.dumps(_comparable(got.get("versions"))))
                self.assertEqual(mock.calls.get(name), reference.calls.get(name))
        self.assertEqual(answer["cached"], cached)
        self.assertEqual(mock.agents, reference.agents)
        self.assertLess(answer["slowest"], 0.5)
        sources = [r["source"] for r in expected]
        print(f"\n{len(cases)} scenarios within {tolerance} s:", {s: sources.count(s) for s in sorted(set(sources))},
              f"longest event loop pause {answer['slowest'] * 1000:.0f} ms", file=sys.stderr)

    def test_same_match_functions(self):
        cases = _pairs()
        answers = json.loads(run_plugin("match", cases))
        for (asked, got, duration), mine in zip(cases, answers):
            with self.subTest(asked=asked, got=got, duration=duration):
                seconds = L._float_duration(duration)
                self.assertEqual(mine, {
                    "normalize": [L._normalize(asked), L._normalize(got)],
                    "fold": [L._fold_name(asked), L._fold_name(got)],
                    "article": [L._drop_article(asked), L._drop_article(got)],
                    "artists": int(L._artists_match(asked, got)),
                    "request": int(L._matches_request({"artist": got, "title": asked, "duration": 200}, asked, got, duration)),
                    "lines": (asked or "").strip().splitlines(),
                    "credit": int(bool(L._NETEASE_CREDIT_RE.match((got or "").strip()))),
                    "seconds": None if seconds is None else f"{abs(seconds) if math.isnan(seconds) else seconds:.6f}",
                })
        print(f"\n{len(cases)} pairs", file=sys.stderr)

    def test_same_character_classes(self):
        """Every code point inside a word, but for the block Unicode 15.1 adds and Perl 5.38 does not know."""
        known = [chr(c) for c in range(1, 0x110000) if unicodedata.category(chr(c)) not in ("Cn", "Cs", "Co")
                 and not 0x2EBF0 <= c <= 0x2EE5D]
        chunks = ["\n".join(f"a{c}b" for c in known[i:i + 64]) for i in range(0, len(known), 64)]
        answers = json.loads(run_plugin("match", [[chunk, chunk, None] for chunk in chunks]))
        wrong = [chunk for chunk, mine in zip(chunks, answers) if mine["normalize"][0] != L._normalize(chunk)]
        if wrong:
            singles = [c for chunk in wrong for c in chunk.split("\n")]
            answers = json.loads(run_plugin("match", [[c, c, None] for c in singles]))
            wrong = [(c, hex(ord(c[1])), m["normalize"][0], L._normalize(c)) for c, m in zip(singles, answers)
                     if len(c) == 3 and m["normalize"][0] != L._normalize(c)]
        self.assertEqual(wrong, [])

    def test_cache_and_callbacks(self):
        mock = MockProviders().start()
        output = run_plugin("self", None, mock)
        self.assertNotIn("not ok", output)
        print("\n" + output, file=sys.stderr)


def _pairs():
    names = [
        "Muse", "muse", "MUSE", "The Muse", "Éléphant!", "Elephant", "E\u0301le\u0301phant", "Space Debris (Remastered 2019)",
        "Space Debris", "Space Debris [Live] {x}", "Muse feat. Someone", "Muse ft Someone", "Muse featuring X & Y", "Soft featherweight",
        "李荣浩", "山川", "山", "Мумий Тролль!", "мумии тролль", "The xx", "xx", "L'Affaire Louis Trio", "L’Affaire Louis Trio",
        "Affaire Louis Trio", "Les Fatals Picards", "Fatal Picards", "Take The Power Back", "Take Power Back", "Yes", "Ye",
        "The Beatles", "The Beach Boys", "Fredericks, Goldman, Jones", "Carole Fredericks/Jean-Jacques Goldman/Michael Jones",
        "Carole Fredericks, Jean-Jacques Goldman, Michael Jones", "Carole Fredericks/Michael Jones", "Jones, Jones", "Michael Jones",
        "Goldman", "Jean-Jacques Goldmann", "Beyoncé", "Beyonce & Jay-Z", "Jay-Z; Beyoncé", None, "", " ", "0", "???", "!!!", "The ", "the",
        "ΟΔΟΣ", "οδός", "ΣΑΣ ΣΙΣ", "Σ", "ΑΣ'Σ ΑΣ.", "Björk", "Bjo\u0308rk", "Sigur Rós", "Ångström", "ＭＵＳＥ", "Ⅳ Ⅸ", "H₂O", "²½①", "ﬁn ﬀ ﬅ",
        "Straße", "STRASSE", "ẞ", "İl Divo", "ıl Divo", "Il Divo", "FEATURİNG x", "a featurıng b", "Leſ Fatals", "Daſ Boot", "हिन्दी गीत", "ไทย เพลง",
        "가수", "ガギグ", "がぎぐ", "ｶﾞ", "עִבְרִית", "العَرَبِيَّة", "a\u200db", "a\u200cb", "a_b__c", "a‿b", "P!nk", "Ke$ha", "AC/DC", "AC-DC", "A$AP Rocky",
        "Guns N’ Roses", "Guns N' Roses", "Guns N Roses", "(What's the Story) Morning Glory?", "(((nested) x) y", "unclosed (paren", "wrong] order [",
        "line\nfeat. x\nbreak", "tab\tsep", "nb\xa0sp", "\x1cfs\x1d \x85", "l\xa0affaire", "les\x1cPicards", "les\x0bPicards", "d'Accord", "Un une",
        "Las Ketchup", "Die Ärzte", "An Pierlé", "An", "A", "A Perfect Circle", "a-ha", "The The", "The' x", "the''  Band", "Class", "Glass", "Bass",
        "[00:00.000] 作词 : X", "[00:01] 作曲：Y", "[00:01]词语", "[０0:01.0] 编曲 :", "[]词:", "[00:01]\xa0曲\u3000:", "x\r\ny\rz\x0b\x0c\u2028w\u2029",
        "🎵 song 🎶", "👩‍🚀", "𝕄𝕦𝕤𝕖", "Ⓜuse", "ǅ ǆ Ǆ", "ŉ", "Ǆ", "ᾳ ᾼ", "Ա և", "\u0345a", "a\u0345", "Ꭰ ꭰ", "ⱯⱯ", "x\u0000y", "e\u0301", "K Å",
    ]
    lengths = ["200", "203", "203.0001", "197", "196.9", "", None, "0", "x", " 200\n", "1_9_9", "_199", "1e2", "nan", "-inf", "Infinity", "+.5", "1.", "."]
    rng = random.Random(5)
    pieces = [c for n in names if n for c in (n, n.upper(), n.lower())] + list(" /,;&'’()[]._-\u0301\u0327ßſıİΣσς") + [" feat. ", " ft ", "the ", "s", "\x85"]
    pairs = [[a, b, rng.choice(lengths)] for i, a in enumerate(names) for b in (a, names[i - 1], names[i - 2])]
    pairs += [["Muse", "The Muse", length] for length in lengths]
    for _ in range(1500):
        text = "".join(rng.choice(pieces) for _ in range(rng.randrange(1, 5)))
        pairs.append([text, rng.choice([text.swapcase(), "The " + text, text + "s", rng.choice(pieces) + text, text[::-1]]), rng.choice(lengths)])
    return pairs


if __name__ == "__main__":
    unittest.main()
