<p align="center"><a href="README.md">English</a> | <a href="README.fr.md">Français</a></p>

<p align="center"><img src="static/favicon.svg" alt="" width="56"></p>

<h1 align="center">Lyrion Dashboard</h1>

<p align="center">A Flask web app for <a href="https://github.com/LMS-Community/slimserver">Lyrion Music Server</a> (formerly Logitech Media Server / Squeezebox Server): a glanceable "now playing" page with synced lyrics, recent plays and library statistics, in a browser or through its companion <a href="https://f-droid.org/packages/com.werdeil.lyriondashboard/">Android app</a>.</p>

<p align="center">
  <img src="docs/screenshots/dashboard-en.png" alt="Dashboard" width="600">
  <img src="docs/screenshots/dashboard-app.png" alt="Android app" width="179">
</p>

## Features

- **Now Playing** -- The player currently playing is detected automatically and its track shown live (cover art, title, artist, album and the disc's own title if it has one) next to its volume, with the accent color sampled from the cover. A paused track stays on screen for 5 minutes (`PAUSE_TIMEOUT`), its progress bar and current lyric line pulsing gently. Clicking the cover grows it over the panel.
- **Recent plays** -- On wide screens the recently played albums stack up as a pile of sleeves under the cover, newest on top. Built from the play history, one cover per album; with the Alternative Play Count plugin installed, skips are excluded.
- **Synced lyrics** -- Lyrics with LRC timestamps scroll line by line in time with playback, karaoke-style. On a phone held upright the card shares the screen with the statistics; a tap on the lyrics gives it all of it, another brings the statistics back. A track tagged `[Instrumental]`, one without lyrics anywhere, or one whose lyrics you hid shows a record spinning with its cover as the label instead, stopped while playback is paused.
- **Web lyrics fallback** -- LRCLIB, Musixmatch, NetEase Cloud Music and Genius are queried for every playing track: they fill in what the library is missing and upgrade its plain text to a synced version when one exists. The provenance line under the lyrics then switches between everything found for the track — your library's own text and each upload the providers returned — so a wrong text in your tags, or a take whose words don't match the recording, can be read against the alternatives. Its last stop hides the lyrics when none of them fits; that is remembered on the device until another version of the track turns up. Musixmatch needs your account token in `MUSIXMATCH_TOKEN` and is skipped without one ([Configuration](docs/configuration.md#musixmatch-token)). Set `LYRICS_PROVIDERS` to an empty value to stop the app calling out at all.
- **Library statistics** -- Albums, artists, played/unplayed tracks and how deep the replays go, genres, ratings, lyrics, 30-day listening velocity, and a listening calendar — recent months day by day, the year week by week — when the Alternative Play Count plugin keeps its play history. While a track plays, a tinted box under the calendar gives its own figures: plays, last played, skips and when it was added.
- **File server** -- Serves files from a configurable directory.
- **Android app** -- A thin WebView wrapper (same principle as [lms-material-app](https://github.com/CDrummond/lms-material-app)) with LMS auto-discovery, published on [F-Droid](https://f-droid.org/packages/com.werdeil.lyriondashboard/), see [`android/`](android/README.md).

## Demo

<p>
  <a href="docs/screenshots/demo-cover-zoom.png"><img src="docs/screenshots/demo-cover-zoom.png" alt="Enlarged cover" title="Click the cover: it fills the panel, playback progress on its bottom edge" width="210"></a>
  <a href="docs/screenshots/demo-empty.png"><img src="docs/screenshots/demo-empty.png" alt="Empty state" title="Nothing playing: a slow mosaic of the albums played recently, a record marking the last one" width="210"></a>
  <a href="docs/screenshots/demo-lyrics.png"><img src="docs/screenshots/demo-lyrics.png" alt="Synced lyrics" title="Karaoke lyrics: the current line is highlighted, the source tinted when synced" width="135"></a>
  <a href="docs/screenshots/demo-instrumental.png"><img src="docs/screenshots/demo-instrumental.png" alt="Instrumental track" title="No words to show: a record spins with the cover as its label" width="135"></a>
  <a href="docs/screenshots/dashboard-mobile.png"><img src="docs/screenshots/dashboard-mobile.png" alt="Mobile view" title="The responsive mobile layout" width="85"></a>
  <a href="docs/screenshots/demo-recent.png"><img src="docs/screenshots/demo-recent.png" alt="Recent plays" title="The pile of recently played sleeves" width="85"></a>
  <a href="docs/screenshots/demo-stats.png"><img src="docs/screenshots/demo-stats.png" alt="Library statistics" title="The library statistics panel" width="85"></a>
</p>

Left to right, click any of them for the full-size image: the enlarged cover, the empty state's mosaic of recently played albums, where a record marks the last one, the karaoke lyrics, the record shown for an instrumental track, the mobile layout, the pile of recent sleeves and the statistics panel.

## Requirements

- An accessible Lyrion Music Server
- Lyrion 8.5 or later for the plugin, or Docker and Docker Compose for the container
- Recommended: the [Alternative Play Count](https://github.com/AF-1/lms-alternativeplaycount) plugin on Lyrion. Without it the dashboard reads Lyrion's own play counters instead: the skip count disappears from the statistics, and since Lyrion bumps a track's last-played time on a skip too, an album that was only skipped past can surface in the recent plays. With the plugin's play history on (its default), the 30-day and 12-month figures count plays — shown as a minimum, marked ≥, while the history is younger than the period, since the plugin only records it from its March 2026 release on; otherwise they count the tracks played in the period.

## Installation

### As a Lyrion plugin (recommended)

The simplest way: the dashboard runs inside Lyrion 8.5 or later, with nothing else to install. In Lyrion, under *Settings → Plugins → Additional Repositories*, add this address, then install **Lyrion Dashboard** from the plugin list and restart Lyrion:

```
https://raw.githubusercontent.com/werdeil/lyrion-dashboard/master/repo.xml
```

The page is then at `http://your-server:9000/dashboard/`. Details, differences and moving from Docker: see the [plugin](plugin/README.md) page.

### With Docker (deprecated)

The container keeps working and gets fixes, but no new features, and a future major version will stop publishing it. New installs should use the plugin; [moving to it](plugin/README.md#moving-from-docker) takes a few minutes and nothing has to be exported.

Fetch [`docker-compose.yml`](docker-compose.yml), set your Lyrion URL and the path to its data directory in it, then start it:

```bash
curl -O https://raw.githubusercontent.com/werdeil/lyrion-dashboard/master/docker-compose.yml
$EDITOR docker-compose.yml
docker compose up -d
```

This pulls `ghcr.io/werdeil/lyrion-dashboard:latest`, built for amd64 and arm64 on every release. The app is then available at `http://localhost:1111`. Pinning a version and updating are on the [Docker](docs/docker.md) page.

Running from the sources instead — to develop, or on a host where Docker is not wanted — is on the [Development](docs/development.md) page.

### Android app

The companion app is published on F-Droid:

[<img src="https://fdroid.gitlab.io/artwork/badge/get-it-on.png" alt="Get it on F-Droid" height="70">](https://f-droid.org/packages/com.werdeil.lyriondashboard/)

A signed APK is also attached to each [GitHub release](https://github.com/werdeil/lyrion-dashboard/releases). On first launch, let it discover the Lyrion server on the local network or enter the dashboard URL yourself — see [`android/`](android/README.md).

## Documentation

- [Configuration](docs/configuration.md) — environment variables.
- [Docker](docs/docker.md) — image tags, updating, filesystem permissions.
- [Development](docs/development.md) — running from the sources, the `dev` image, building the image locally.
- [Lyrics](docs/lyrics.md) — where the lyrics on screen come from, and how the web search picks a version.
- [Logs](docs/logs.md) — what the app prints at each level, and how to read a lyrics search that found nothing.
- [Endpoints](docs/endpoints.md) — the HTTP routes, and the Homepage widget fed by `/stats.json`.
- [Scripts](docs/scripts.md) — regenerating these screenshots.
- [Android app](android/README.md) — the WebView wrapper: install, build, discovery.

## Security

The dashboard has **no authentication, by design**: it is a glanceable, always-on display meant for a **trusted home LAN**. Anyone who can reach the port can see what is playing in real time (presence information), read the library statistics and download everything under `CUSTOM_DATA_DIR` (`/files/`).

- Never expose the port directly to the Internet (no port forwarding, no public reverse proxy).
- For remote access, join the LAN instead of opening the dashboard up: a VPN such as WireGuard or Tailscale keeps it LAN-only while your devices connect from anywhere.

## Sponsor

If this dashboard is useful to you, you can support its development through [GitHub Sponsors](https://github.com/sponsors/werdeil). It is entirely optional: the project stays free and MIT-licensed either way.

## License

This project is distributed under the MIT license — see the [LICENSE](LICENSE) file.
