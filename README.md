# Media Shelf

Browse movies and TV shows on **Android TV, Android phones and Linux desktops**.
Media Shelf streams videos from your NAS over SMB. There's no media server to
install or keep running.

Publish a library snapshot once and each device gets a local SQLite catalog
and artwork. You can browse posters, filter by genre and read episode summaries
even when the NAS is asleep. Playback needs the share.

![Media Shelf on Linux with the Sci-Fi & Fantasy filter active and Andor selected](docs/screenshots/shows.png)

[Setup](#setting-up) · [Sync](#how-sync-works) · [TV and phone](#tv-and-phone) · [Desktop](#desktop) · [Import downloads](#importing-downloads) · [Benchmarks](BENCHMARK.md)

## Setting up

1. Use an SMB 2 or 3 share with `movies/` and `tv/` at its root. A movie can be
   a file or a folder. Give each show its own folder, ideally with one folder
   per season.
2. Run `cp share.conf.example share.conf` and edit `share.conf` with your NAS
   hostname, share name and fallback IP address for Android TV. For posters,
   synopses and runtimes, put your [TMDB](#tmdb) key in `tmdb.key`. Git ignores
   both files.
3. On Linux, open the share in GNOME Files and run `./desktop/install.sh`
   or launch `./desktop/media_shelf.py` directly. For Android, [build and
   install the APK](#build). Android connects as guest and needs read access
   to the videos and published snapshot.
4. For local browsing, publish from a Linux computer with Python 3.11+,
   Gio and write access to the share root. If you already have artwork or
   just want a basic catalog, run `/usr/bin/python3 desktop/publish.py`.
   To generate missing previews and metadata first, use
   [`./prefill.py`](#previews-and-metadata) instead. It publishes automatically.
5. Open Media Shelf or choose **Refresh** (**F5** on desktop) to sync.

Without a published snapshot, the apps browse the share directly and cache
visited folders for 24 hours. Android can save generated previews and metadata
when guest has write access. The desktop app only reads from the NAS.

## How sync works

The publisher scans the library and writes a versioned snapshot under
`.mediashelf/snapshots/` at the share root. The original videos, JPEGs and
metadata stay in place.

| Component | Contents |
| --- | --- |
| `manifest.json` | Snapshot version, file sizes and SHA-256 checksums |
| `catalog-….sqlite` | Folders, titles, episode details and offsets into artwork packs |
| `movies-….pack`, `tv-….pack` | Top-level posters and previews |
| `episodes-….pack` | Artwork inside movie and TV folders |

On startup, the apps open the last local snapshot and check the NAS in the
background. An unchanged library costs one manifest read. A metadata edit
downloads just the changed catalog. When new artwork is appended, a client
with the matching previous pack downloads only the new bytes. Skipping pack
versions or compacting a pack can require downloading that pack in full.

Clients verify downloads before switching snapshots and keep the previous
generation for open views. Allow room for both on each device. Desktop
replicas live under `~/.cache/media-shelf/` or `$XDG_CACHE_HOME/media-shelf/`.
Android uses private app storage.

**After changing files by hand**, run `/usr/bin/python3 desktop/publish.py`
again. Refresh checks for a new publication. It doesn't rescan the NAS on a
device with a snapshot. Use `--compact` on the publisher to rebuild packs
without obsolete images. Older published files remain on the NAS.

In a [desktop benchmark](BENCHMARK.md) with 481 movies and 72 shows, the
initial 109 MiB sync took 1.9 seconds. Opening Movies took 2.24 ms locally
and 98.39 ms over SMB. Those timings cover catalog reads and exclude rendering.

## TV and phone

Use the remote's arrows and OK to select a tab, open a folder, sort by title,
modified time or file size, or play a video. Back goes up a folder. Search
filters the current folder. Folders are listed first, and size sorting applies
to files.

OK on a video opens the "Play with" picker until you pick a player with
**Always**; from then on OK goes straight to that player for every video type.
Long-press a video for the picker again, to use another player just once or to
change the default (choose **Media Shelf (built-in)** with Always to go back).
A player that can't open a file's type gets the picker for that file instead.
The built-in player uses Android's installed codecs and has no subtitle or
audio-track menus. Every player streams on demand over SMB through the app, so
closing Media Shelf's process stops playback.

Once a player reads a file in order, two background readers keep up to 40 MB
past its position in memory (48 MB at most per open file). A player that pauses
reading and then asks for a burst, as Just Player does, is served from memory
rather than one network round trip per request. Jumps (probing, seeking) read
straight from the share. Each open stream logs under the `MediaShelf` tag: a
per-second summary of requests, service time and idle gaps, plus a line for any
request slower than 50 ms or after more than a second idle
(`adb logcat -s MediaShelf`).

On a TV the detail pane shows the highlighted title's poster or preview,
rating, length, genres and synopsis. Back returns to the highlighted row.
For [numbered episodes](#tmdb), the TV shows the episode summary in the
detail pane and phones show it below the episode title.

Top-level titles show their length in the row and pane: TMDB's runtime for a
movie (the theatrical cut, so an extended or director's cut runs longer than
shown) and the season count for a show. The **All genres ▾** button beside
search filters the Movies or TV list to one TMDB genre; it appears wherever
titles have genres, and each folder keeps its own choice for the session.

## Previews and metadata

The source artwork and metadata live in two hidden mirror trees,
`movies/.mediashelf/…` and `tv/.mediashelf/…`. They contain `NAME.jpg` previews,
`NAME.poster.jpg` posters and `index.json` metadata. Updating them preserves the
media folders' modification dates for sorting. To regenerate a preview,
delete its JPEG in the mirror and run prefill for the folder.

On a wired Linux computer, close the app and run `./prefill.py` for everything or
`./prefill.py tv/Show` for one folder. Prefill needs ffmpeg and a JDK. It
reads media through the GNOME mount, so open the share in Files first (or set
`SHARE=/path` to use another mount). It makes previews with ffmpeg and
fetches TMDB metadata, posters and backdrops for top-level titles. It then
uploads the results as guest with `tools/ShareSync.java`. Run [the Android
build](#build) once first to fetch the Java dependencies. Guest needs write
access to the two mirror trees. The publisher writes the separate snapshot
through your mounted share.

Both `./prefill.py` and `./tools/shelf_import.py` publish a full library snapshot
once after a successful batch, including a targeted prefill or `--meta` run.
The publisher needs Python 3.11+ with Gio and write access to the share root.
Use `--no-publish` to defer this step across batches, then run
`/usr/bin/python3 desktop/publish.py` once. Use the same command to retry a
failed publication. After an undo, run `./prefill.py movies tv` to prune and
republish. Clients check for the new snapshot on startup or Refresh.

## Desktop

`./desktop/install.sh` adds **Media Shelf** to the app launcher of a Linux desktop
(`./desktop/media_shelf.py` runs it without installing). It needs GTK 4 and
libadwaita 1.5 for Python, which Pop!_OS and Ubuntu 24.04 have as packages; there is
nothing to build.

It shows the same titles, posters, details, sorts and genres as the TV app: posters
for Movies and TV shows, rows inside a folder, the highlighted title beside them.
Double-click or Enter opens a folder or plays a video, and plays a movie straight
away when its folder holds just one video (**Open folder** shows the rest).
Arrows move, typing searches, Backspace, Escape, Alt+Left and the mouse's back
button go up a folder, F5 refreshes, Ctrl+1 and Ctrl+2 switch library.

Videos play in the system's default player. The arrow beside **Play**, or a right
click, plays one in another player or picks the one to always use. The player runs
on its own, so closing Media Shelf leaves it playing.

![Desktop episode list for Firefly with the preview, runtime and synopsis for Serenity](docs/screenshots/episodes.png)

The desktop player needs the share mounted for playback. Open it in GNOME
Files or set `SHARE=/path` to use another mount. The browser reads artwork
and descriptions from the replica once synced. Settings live in
`~/.config/media-shelf/`.

## Importing downloads

`./tools/shelf_import.py DIR…` files new downloads into the library (it needs a TMDB
key, and what prefill.py needs): each DIR (a
download folder or one video) is looked up on TMDB and copied to
`movies/Title (Year) [1080p]/Title (Year) [1080p].mkv` or
`tv/Show (Year)/Season 01/Show - S01E02 - Episode.mkv` (into the show's existing
folder when you have it). A collection, meaning a folder whose videos name
different films with their years (`The Snowman (1982).mp4`, `The Bear (1998).mp4`),
becomes one movie per film; videos there without a year are left out and listed.
Episodes are told by `S01E02` or `1x02` in their names. Anime releases often have only
a number (`[Group] Show - 02 (1080p).mkv`): add `--tv` for those, and the season comes
from the name (`Show S2 - 02`) or the folder (`Season 02`), else it is season 1.
Subtitles follow their video, other videos in a movie
folder go to `Featurettes/`, and samples, text files and images stay behind. Folders
still downloading, titles or episodes already on the share and episodes without a
number are skipped and listed.

In a terminal it shows the titles as a checklist, with the highlighted one's match,
files and destinations below: Space checks, `a` checks all or none, Enter copies
what is checked, `q` quits. A match whose title isn't the download's says "check
match" and starts unchecked. It then catalogs the new titles as prefill.py would
(TMDB entry, poster, previews; close the app first). `--dry-run` only prints the
plan, as does running it outside a terminal, and `--go` copies everything without
asking. `--tv`/`--movie` force the kind, `--tmdb ID` forces the match for one DIR
and keeps it as one title, and `--undo imports/log-….jsonl` deletes what a run
copied.

The downloads are copied and stay where they are, unless you turn on `--unsafe`
(or `u` in the checklist). It deletes the files a title was copied from, after
copying and cataloguing, if all of the title's copies read back from the share
byte for byte the same. That reads everything over the network again, so it takes
about as long as the copying. A folder left with only samples, .txt, .nfo, images
and the like goes too; a folder with anything else in it stays and is listed. The
checklist lists what will go and asks once more; `--go --unsafe` doesn't ask, but
keeps the download of a "check match" title. The deletion can't be undone, and
`--undo` leaves a copy on the share when its download is gone, however it went. Any
program still using the downloads loses them.

## TMDB

<img src="desktop/tmdb.svg" alt="TMDB" width="150">

This application uses TMDB and the TMDB APIs but is not endorsed, certified, or
otherwise approved by TMDB.

Put a TMDB v3 API key or v4 read-access token in `tmdb.key`. The publisher
and prefill read the file at runtime. Rebuild Android if you change its
embedded key. Keep the APK private because it contains your NAS settings
and any key supplied at build time.

Prefill looks up movies and shows by title and year, then saves the TMDB ID,
genres and runtime in the library's `index.json`. To correct a match, remove
its entry and rerun prefill. Use `./prefill.py --meta` to fill missing top-level
metadata and publish without generating video stills or pruning files.

Publication also adds episode names, descriptions and runtimes to the SQLite
catalog using the show's TMDB ID and episode numbers such as `S02E03` or
`2x03`. Put numbered videos directly in the show folder or in `Season 02`
or `Specials`. Bonus folders are skipped. If the filename includes an episode
title, the publisher checks it against TMDB to handle alternate broadcast orders and
combined episodes. The publisher reuses saved descriptions across runs and
retries missing ones. Unmatched files keep their local episode number and title.
These details sync with the catalog and require no client-side TMDB requests.

Review [TMDB's terms](https://www.themoviedb.org/api-terms-of-use) before
using or sharing metadata and artwork. Media Shelf doesn't automatically
expire saved metadata.

## Build

On Linux with Python 3, JDK 17 or 21, curl, zip, Android SDK platform 35 and build
tools 35.0.0 installed, set ANDROID_HOME and run `./build.sh`. The script verifies
the pinned Maven downloads and signs the APK with a local development key
under .build/. Keep that key to install future builds over this one.

Open MediaShelf.apk in the TV's file manager. Android TV may ask you to
allow that file manager to install apps. The launcher entry is **Media Shelf**.
For an authorized ADB device, use `adb -s DEVICE install -r MediaShelf.apk`.

## Tests

Run `/usr/bin/python3 -m unittest discover -s test` for the Python suite,
including publication, incremental sync, offline reads and episode matching.
The tests use temporary shares. The header of `test/ReadAheadTest.java`
has the command for the JVM read-ahead test. See [BENCHMARK.md](BENCHMARK.md)
for the optional real-share benchmarks.

## Licence

[MIT](LICENSE), except the TMDB logo (`desktop/tmdb.svg`, `res/drawable-nodpi/tmdb.png`),
which is TMDB's. Screenshot artwork and video stills belong to their respective
owners. The build downloads [jcifs-ng](https://github.com/AgNO3/jcifs-ng) (LGPL 2.1),
Bouncy Castle and SLF4J, each under its own licence, and puts them in the APK.
