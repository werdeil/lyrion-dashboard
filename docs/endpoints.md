[English](endpoints.md) | [Français](endpoints.fr.md) — back to the [README](../README.md)

# Endpoints

| Method | Route | Description |
|---|---|---|
| GET | `/` | Main dashboard (now playing + stats) |
| GET | `/health` | Health check: `{"status": "ok", "app": "lyrion-dashboard", "version": "X.Y.Z"}`; the Android app relies on `app` to recognize the dashboard |
| GET, POST | `/log-level` | Reads the current log level; `POST ?level=debug` changes it without a restart |
| GET | `/stats.json` | Library statistics (JSON) |
| GET | `/now-playing.json` | Live state of the playing (or briefly paused) track, auto-detected (JSON) |
| GET | `/cover/{coverid}.jpg` | Proxies an album cover from Lyrion, same-origin |
| GET | `/cover/remote.jpg?player={id}` | Proxies the artwork of the remote/streaming track on that player; without `player`, on the one detected automatically |
| GET | `/mosaic-covers.json` | Album cover ids for the empty-state mosaic, recently played first (JSON) |
| GET | `/recent-covers.json` | Recently played album cover ids, newest first (JSON) |
| GET | `/track-stats.json?track_id={id}` | Play count, skips, last played and date added of a library track, with the server's clock (JSON); 404 for a track that is not a local file |
| GET | `/lyrics.json` | Fetches lyrics from the web for a track, on demand |
| GET | `/files/{path}` | Serves a file from the custom data directory |

The JSON endpoints are not localized: they return raw values, which the page formats.

## Homepage widget

`/stats.json` returns plain JSON, so it plugs directly into a [Homepage](https://gethomepage.dev) [`customapi`](https://gethomepage.dev/widgets/services/customapi/) widget to surface library stats on your dashboard:

```yaml
- Lyrion Dashboard:
    href: http://lyrion-dashboard:1111
    widget:
      type: customapi
      url: http://lyrion-dashboard:1111/stats.json
      mappings:
        - field: albums_total
          label: Albums
        - field: songs_total
          label: Tracks
        - field: velocity_30d
          label: Played (30 d)
```

Any key from the JSON works as a `field` — check `/stats.json` in a browser to pick the ones you want.
