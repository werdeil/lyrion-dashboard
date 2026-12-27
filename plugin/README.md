[English](README.md) | [Français](README.fr.md) — back to the [main README](../README.md)

# Lyrion plugin

The dashboard as a plugin of [Lyrion Music Server](https://github.com/LMS-Community/slimserver) 9.2 or later: the same page, served by Lyrion itself at `http://your-server:9000/dashboard/`. No container, no volume to mount, no server address to set.

## Installation

1. Build the archive with `python plugin/build.py --zip`, from the root of the repository.
2. Unzip it into a `LyrionDashboard` folder inside `InstalledPlugins/Plugins/`, under Lyrion's cache directory (`/var/lib/squeezeboxserver/cache` on Debian and Raspberry Pi OS). The files must be readable by the user Lyrion runs as.
3. Restart Lyrion, then open the dashboard from the Extras menu.

## Settings

In Lyrion's settings, on the plugin's own page:

- **Play counts** — automatic (Alternative Play Count when it is installed), or Lyrion's own counters.
- **Web lyrics** — LRCLIB and NetEase Cloud Music, in either order, one alone, or no web search at all.
- **LRCLIB timeout** and **how long a paused track stays on screen**.

Logs go to Lyrion's own log, under `plugin.lyriondashboard`.

## Differences with the Docker version

- Lyrics come from the library, LRCLIB and NetEase; Musixmatch and Genius are not included.
- There is no `/files/` server.
- The page is up only while Lyrion is, and shares its password if one is set.
- The Android app does not discover the plugin: enter `http://your-server:9000/dashboard/` as the address yourself.

Library statistics are computed in small slices, so that Lyrion keeps serving the players meanwhile. On a large library the first figures can take a few seconds to show after a restart.

Developing the plugin: [DEVELOPMENT.md](DEVELOPMENT.md).
