# Media Shelf

Browse and play movies and TV shows from an SMB share on **Android TV, Android phones and Linux**. No media server required.

Each device keeps a local catalog and artwork, so you can browse while the NAS sleeps. Videos stream from the NAS when you press Play.

![Desktop TV library filtered to Sci-Fi and Fantasy, with Andor selected](docs/screenshots/shows.png)

## Quick start

1. Create `movies/` and `tv/` at the root of your share. Give each show its own folder.
2. Run `cp share.conf.example share.conf` and fill in your NAS details. For posters and episode summaries, put a TMDB API key in `tmdb.key`.
3. Install the app on your device.
   - **Linux** — Open the share in GNOME Files and run `./desktop/install.sh`.
   - **Android** — Enable guest read access and [build the APK](docs/guide.md#build). Keep it private because it contains your settings and key.

## Enable offline browsing

From a Linux computer with the share mounted, Python 3.11+, Gio and write access to the share root, run the publisher.

```sh
/usr/bin/python3 desktop/publish.py
```

This publishes a SQLite catalog and artwork packs. Devices check for updates at startup or when you select **Refresh**. Run the command again after manual library changes.

To generate missing artwork, use [prefill](docs/guide.md#previews-and-metadata). Both prefill and the [download importer](docs/guide.md#importing-downloads) publish automatically.

![Firefly episode list with a preview and synopsis for Serenity](docs/screenshots/episodes.png)

[Setup and controls](docs/guide.md) · [How sync works](docs/guide.md#how-sync-works) · [Benchmarks](BENCHMARK.md) · [MIT licence](LICENSE)

<img src="desktop/tmdb.svg" alt="TMDB" width="110">

This application uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.

The TMDB logo, artwork and video stills belong to their respective owners.
