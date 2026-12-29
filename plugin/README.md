[English](README.md) | [Français](README.fr.md) — back to the [main README](../README.md)

# Lyrion plugin

The dashboard as a plugin of [Lyrion Music Server](https://github.com/LMS-Community/slimserver) 8.5 or later: the same page, served by Lyrion itself at `http://your-server:9000/dashboard/`. No container, no volume to mount, no server address to set.

## Installation

1. In Lyrion, under *Settings → Plugins → Additional Repositories*, add `https://raw.githubusercontent.com/werdeil/lyrion-dashboard/master/repo.xml`.
2. Install **Lyrion Dashboard** from the plugin list and restart Lyrion.
3. Open the dashboard from the Extras menu, or at `http://your-server:9000/dashboard/`.

Updates then come with Lyrion's own plugin updates. Without access to GitHub from the server, unzip the `LyrionDashboard-X.Y.Z.zip` of a [release](https://github.com/werdeil/lyrion-dashboard/releases) into a `LyrionDashboard` folder inside Lyrion's folder for manual plugins, and restart Lyrion: `cache/Plugins/` in the data directory with Docker and piCorePlayer, `/usr/share/squeezeboxserver/Plugins/` on Debian and Raspberry Pi OS. Not `InstalledPlugins/`, which Lyrion clears of what it did not install itself.

## Settings

In Lyrion's settings, on the plugin's own page:

- **Play counts** — automatic (Alternative Play Count when it is installed), or Lyrion's own counters.
- **Web lyrics** — LRCLIB and NetEase Cloud Music, in either order, one alone, or no web search at all.
- **Length tolerance** — how far, in seconds, the length of lyrics found on the web may be from the playing track's before they count as another recording's.
- **LRCLIB timeout** and **how long a paused track stays on screen**.

Logs go to Lyrion's own log, under `plugin.lyriondashboard`.

## Differences with the Docker version

- Lyrics come from the library, LRCLIB and NetEase; Genius is not included.
- There is no `/files/` server.
- The page is up only while Lyrion is, and shares its password if one is set.

## Moving from Docker

Nothing has to be exported: the dashboard only reads Lyrion's data, so the plugin shows the same figures from the start. Both can run side by side while you compare them.

1. Install the plugin and open it.
2. Set again what your `docker-compose.yml` changed:

| Docker variable | In the plugin |
|---|---|
| `LYRION_HOST`, `LYRION_DATA_DIR`, `DB_DIR`, `DB_PERSIST_DIR` | Not needed |
| `PLAY_COUNTS_SOURCE` | **Play counts** setting |
| `LYRICS_PROVIDERS` | **Web lyrics** setting |
| `LYRICS_VERIFY_DURATION_TOLERANCE` | **Length tolerance** setting |
| `LRCLIB_TIMEOUT`, `PAUSE_TIMEOUT` | Settings of the same name |
| `TZ` | Lyrion's own time zone |
| `LOG_LEVEL` | Lyrion's logging settings, `plugin.lyriondashboard` |
| `CUSTOM_DATA_DIR` | No equivalent |
| `MUSIXMATCH_TOKEN` | No longer used, Musixmatch is not supported any more |

3. Point your bookmarks and widgets at the new address: `http://your-server:1111/stats.json` becomes `http://your-server:9000/dashboard/stats.json`.
4. Stop the container with `docker compose down`.

The Android app, from version 1.0.0, moves to the plugin by itself once the container no longer answers, when both ran on the same machine. The browser remembers the chosen player and the lyrics you hid per address, so those two start afresh.

Genius and `/files/` have no equivalent in the plugin, and the [Docker version is deprecated](../docs/docker.md): it gets fixes, but no new features.

## Statistics on a large library

Library statistics are computed in small slices, so that Lyrion keeps serving the players meanwhile. On a large library the first figures can take a few seconds to show after a restart.

Developing the plugin: [DEVELOPMENT.md](DEVELOPMENT.md).
