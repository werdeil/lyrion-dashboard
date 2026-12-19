"""Tests for the /track-stats.json route: payload passthrough, and the 404s for
a malformed id and a track without figures."""
# The env scaffolding is intentionally the same as in the other tests; that
# repetition is what keeps each file standalone.
# pylint: disable=duplicate-code

import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("LYRION_HOST", "http://localhost:9000")
os.environ.setdefault("DB_DIR", tempfile.mkdtemp())
os.environ.setdefault("DB_PERSIST_DIR", tempfile.mkdtemp())

# The config env vars above must be set before anything imports config.py.
# pylint: disable=wrong-import-position
from app import create_app

STATS = {"track_id": 42, "playcount": 3, "skipcount": 1, "lastplayed": 900, "added": 100, "now": 1000}


class TrackStatsRouteTest(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()

    @patch("routes.nowplaying.get_track_stats", return_value=STATS)
    def test_returns_the_track_figures(self, mock_get):
        response = self.client.get("/track-stats.json?track_id=42")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), STATS)
        mock_get.assert_called_once_with(42)

    @patch("routes.nowplaying.get_track_stats", return_value=STATS)
    def test_negative_ids_reach_the_service(self, mock_get):
        self.client.get("/track-stats.json?track_id=-7")
        mock_get.assert_called_once_with(-7)

    @patch("routes.nowplaying.get_track_stats")
    def test_malformed_ids_are_refused_before_the_service(self, mock_get):
        for query in ("", "?track_id=", "?track_id=abc", "?track_id=1;DROP", "?track_id=" + "9" * 30):
            self.assertEqual(self.client.get("/track-stats.json" + query).status_code, 404)
        mock_get.assert_not_called()

    @patch("routes.nowplaying.get_track_stats", return_value=None)
    def test_a_track_without_figures_is_a_404(self, _mock_get):
        self.assertEqual(self.client.get("/track-stats.json?track_id=5").status_code, 404)


if __name__ == "__main__":
    unittest.main()
