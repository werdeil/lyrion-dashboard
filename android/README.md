# Lyrion Dashboard — Android app

A thin Android WebView wrapper around the Lyrion Dashboard app, following the same principle as [lms-material-app](https://github.com/CDrummond/lms-material-app): the whole UI lives in the web page served by the [Lyrion plugin](../plugin/README.md) or the Flask app, the Android app only provides the native shell.

<img src="../docs/screenshots/dashboard-app.png" alt="Android app" width="240">

## Install

[<img src="https://fdroid.gitlab.io/artwork/badge/get-it-on.png" alt="Get it on F-Droid" height="70">](https://f-droid.org/packages/com.werdeil.lyriondashboard/)

Or install the signed APK attached to a [GitHub release](https://github.com/werdeil/lyrion-dashboard/releases).

## Features

- Full screen WebView loading the dashboard
- Settings screen (server URL, keep screen on); a URL is saved, and loaded, only if `/health` identifies Lyrion Dashboard (`"app": "lyrion-dashboard"`, so the dashboard must be at least as recent as the app), so any other site is refused; given the address of the Lyrion server itself, the app looks for the plugin there
- Automatic discovery of the Lyrion Music Server on the local network (UDP broadcast on port 3483, the standard LMS discovery protocol); the app then looks for the dashboard on that host, first as a plugin (`/dashboard/` on Lyrion's port), then as a container on port 1111. Note: discovery cannot work while a VPN is active on the phone (UDP broadcasts do not cross the tunnel) — disable the VPN during discovery or enter the URL manually
- Keeps the screen on while the dashboard is displayed (configurable)
- Asks for the username and password of a protected Lyrion server; they stay on the device and out of its backups
- Moves to the plugin by itself when the container it used on the same host is gone
- Works over plain HTTP on the local network (cleartext traffic allowed)
- App menu (Settings / Reload / Quit) opened from the ⋮ button in the dashboard header; the back button/gesture simply leaves the app
- Pull down from anywhere on the page, once at its top, to reload the dashboard; with the card full screen or the phone in landscape, only from the cover/title/artist area, as the lyrics scroll there

## Requirements

- Android 8.0 (API 26) or newer
- Lyrion Dashboard installed on your side and reachable from the phone: as a [plugin of your Lyrion server](../plugin/README.md), or as a Docker container

## Building

With Android Studio: open the `android/` folder and run the `app` configuration.

From the command line (requires the Android SDK, `ANDROID_HOME` set):

```bash
cd android
./gradlew assembleDebug
# APK in app/build/outputs/apk/debug/app-debug.apk
```

Debug builds use a distinct application ID (`.debug` suffix) and label ("Lyrion Dashboard (debug)"), so they install side by side with the signed release app instead of refusing to install over it.

## CI builds

The GitHub Actions workflow `.github/workflows/android.yml`:

- builds a debug APK on every push touching `android/**` and uploads it as a workflow artifact;
- on a published GitHub release, builds a release APK and attaches it to the release. The APK is signed when the `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` and `ANDROID_KEY_PASSWORD` repository secrets are configured, and unsigned otherwise.

Versioning: bump `versionCode` and `versionName` in `app/build.gradle.kts` before releasing, then tag the release `vX.Y.Z` with the matching version. The values are static in the source on purpose — F-Droid builds from the tag and parses them from the gradle file — and the release workflow fails if the tag doesn't match `versionName`. `versionCode` packs the semver as `X*10000 + Y*100 + Z` (e.g. 0.1.0 → 100).

## F-Droid

The app is published on F-Droid: https://f-droid.org/packages/com.werdeil.lyriondashboard/. F-Droid builds it itself from the tagged source of this repo (gradle subdir `android/app`, `UpdateCheckMode: Tags`, `AutoUpdateMode: Version`), so a new `vX.Y.Z` tag is picked up and built automatically — which is why `versionCode`/`versionName` stay static literals in the gradle file. The store listing texts live under [`fastlane/metadata/android/`](../fastlane/metadata/android), in English and French, next to the `images/icon.png` F-Droid shows on the app page — it needs a bitmap there because its indexer cannot render the adaptive-icon XML the APK ships as its launcher icon. Regenerate it by rendering `static/favicon.svg` at 512x512.

To create a keystore and export it for CI:

```bash
keytool -genkeypair -v -keystore release.jks -alias lyrion \
        -keyalg RSA -keysize 2048 -validity 10000
base64 -w0 release.jks   # value for ANDROID_KEYSTORE_BASE64
```
