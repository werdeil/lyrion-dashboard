"""Tests for GET /cover/remote.jpg: whose artwork it serves."""
# pylint: disable=duplicate-code

import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("LYRION_HOST", "http://localhost:9000")
os.environ.setdefault("DB_DIR", tempfile.mkdtemp())
os.environ.setdefault("DB_PERSIST_DIR", tempfile.mkdtemp())

from app import create_app  # pylint: disable=wrong-import-position
from services import lyrion  # pylint: disable=wrong-import-position


def _streaming(player_id):
    return {"player_id": player_id, "player_name": player_id, "playing": True, "paused": False,
            "time": 1, "artwork_url": f"https://cdn.test/{player_id}.jpg"}


@patch("routes.nowplaying.fetch_remote_cover", side_effect=lambda url: (url.encode(), "image/jpeg"))
@patch("services.lyrion._query_active_players", return_value=[_streaming("aa:01"), _streaming("aa:02")])
class CoverRemoteRouteTest(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()
        lyrion._now_cache["expires_at"] = 0  # pylint: disable=protected-access
        lyrion._last_player["id"] = None  # pylint: disable=protected-access
        self.addCleanup(lyrion._now_cache.update, expires_at=0)  # pylint: disable=protected-access

    def test_serves_the_named_player(self, _query, _fetch):
        r = self.client.get("/cover/remote.jpg?player=aa:02")
        self.assertEqual(r.data, b"https://cdn.test/aa:02.jpg")

    def test_automatic_player_without_a_name_or_with_a_malformed_one(self, _query, _fetch):
        for query in ("", "?player=", "?player=not/an/id"):
            with self.subTest(query=query):
                r = self.client.get("/cover/remote.jpg" + query)
                self.assertEqual(r.data, b"https://cdn.test/aa:01.jpg")

    def test_inactive_player_does_not_get_another_ones_cover(self, _query, fetch):
        self.assertEqual(self.client.get("/cover/remote.jpg?player=aa:03").status_code, 404)
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
