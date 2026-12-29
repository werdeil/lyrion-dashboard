[English](logs.md) | [Français](logs.fr.md) — back to the [README](../README.md)

# Logs

Everything the app has to say goes to the container's standard output:

```bash
docker logs -f lyrion-dashboard
```

At start-up it reports the version, the resolved `LYRION_HOST`, the provider order and whether `library.db` / `persist.db` were actually found — the first thing to check when the page stays empty. A `WARNING` also reminds that the Docker version is [deprecated](docker.md).

At `INFO` (the default), a track that ends up without lyrics tells its whole story: the library lookup, then each provider, then the verdict.

```
track 12345: no lyrics in the library
lyrics: lrclib has no match (312 ms)
lyrics: musixmatch unreachable after 5003 ms (Read timed out)
lyrics: genius has no match (486 ms)
lyrics: 'Hocus Pocus' by 'Focus' -> none (synced=False, plain=False) in 5801 ms
```

A healthy search is a single line, `lyrics: 'Space Debris' by 'Deep Purple' -> lrclib (synced=True, plain=True) in 412 ms`. `source` tells the outcomes apart: a provider name (found), `none` (searched, nothing matched), `unavailable` (no provider answered). A search during which any provider was unreachable is not cached unless it found synced lyrics, and says so with `lyrics: a provider was unreachable, … not cached`: it is retried on the next track change or retry. Also at `INFO`: a result served from the cache instead of a new search, a search refused by the rate limit or the refresh cooldown, a stats recompute with its duration, and `musixmatch: 3 search results, none is 'Space Debris' by 'Muse' (247s) - first is 'Nu Ma Uita' by 'Elena' (199s)` when Musixmatch's search only listed other songs or other recordings. A length the provider or your tags don't give reads `(length unknown)`.

Two LRCLIB lines carry a URL, for the tracks worth a closer look. `lrclib: no record, catalogue search: https://lrclib.net/search/Focus%20Hocus%20Pocus` runs your own tags through LRCLIB's search page: it says whether the catalogue really holds nothing, or whether it spells the artist or the title differently from your library. `lrclib: https://lrclib.net/tracks/22439347 is 419s, this track is 302s - its timings dropped` is the other frequent case — the right song, but a live or extended upload whose LRC would scroll against the wrong timeline, so its words are kept as plain lyrics and the karaoke is not. That browsable search does not filter on length the way the app does, so it will list records the app then refuses: the gap between the two is the diagnosis, not a bug.

`LOG_LEVEL=DEBUG` adds each provider's HTTP detail, the lookups that succeeded and the player enumeration. The enumeration repeats every 2s with the now-playing poll, so it only prints when what it finds changes: `players (63 ms): Salon=play:12345, Cuisine=stop` names every player Lyrion knows, with the track id of the ones shown, `disconnected` for a player that dropped off. Use it while reproducing a problem, then set it back.

`LOG_LEVEL` is read at start-up, but the level can also be switched while the container runs — no restart, no lost state, handy when the problem is already happening:

```bash
curl -X POST 'http://lyrion-dashboard:1111/log-level?level=debug'
# {"default":"INFO","level":"DEBUG"}
curl http://lyrion-dashboard:1111/log-level   # what it is now, and what a restart would restore
curl -X POST 'http://lyrion-dashboard:1111/log-level?level=info'
```

The change lives in the running process — a restart goes back to `LOG_LEVEL`, which is what `default` reports. Like the rest of the app it asks for no credentials, so keep it on the LAN.

## Musixmatch

Musixmatch needs your account token ([Configuration](configuration.md#musixmatch-token)), and its three states each have their line:

- `musixmatch: skipped, MUSIXMATCH_TOKEN is not set …` — a `WARNING` written once per start-up; Musixmatch is left out of every search until a token is set.
- `lyrics: musixmatch unreachable after … (musixmatch refused the request (HTTP 401, status 401): MUSIXMATCH_TOKEN is likely expired or revoked …)` — the token was turned down; copy a fresh one.
- `lyrics: musixmatch unreachable after … (musixmatch answered with its placeholder track 'NOKIA' by 'Drake' instead of searching …)` — Musixmatch answers every search with the same placeholder song when it no longer trusts the caller; that is an outage, not a miss, so the search is not cached.

Both refusals count as an outage, so the search is retried at the next track. To check a token without waiting for one, run a search inside the container with the app's own client, which signs the request the way Musixmatch requires:

```bash
docker exec lyrion-dashboard python -c "from services.lyrics import _provider_musixmatch as m; print(m('Henri Salvador', 'Embrasse-la', None, None))"
```

It prints the lyrics found (`{'lyrics': …, 'synced': '[00:…`), `None` when Musixmatch has no match, or the refusal above as an error.
