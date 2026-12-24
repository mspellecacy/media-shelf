# Media Shelf

Browse and play the movies and TV shows on your NAS, on an Android TV, an Android
phone or a Linux desktop. There is no server to run: the apps read the SMB share
themselves, and keep posters, previews and synopses in a hidden folder on it.

## What it needs

- An SMB share (SMB 2 or 3) with a `movies` and a `tv` folder at its top. A movie is
  a folder or a single file, and a show is a folder, best with a folder per season.
- Guest access to it. The TV app signs in as guest and has no login screen. If guest
  can write too, previews and titles are saved on the share; if not, the TV app still
  works but makes them again each time.
- A free [TMDB](https://www.themoviedb.org) API key, if you want posters, synopses,
  genres and lengths. Nothing else uses the Internet.

There is no ready-made APK, because the build puts your NAS and your TMDB key in it.

## Setting up

    cp share.conf.example share.conf    # then put your NAS in it
    nano tmdb.key                       # optional: just the key

Then [build the TV app](#build), or run `./desktop/install.sh` for the
[desktop app](#desktop), which needs no build. Git ignores both files.

`share.conf` takes the NAS's name, the share's name, and an IP address for Android TV
to fall back on, since it can't resolve `.local` names.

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

On a TV the list sits beside a detail pane showing the highlighted title's poster
or preview, rating, length, genres and synopsis. The highlighted row has a mint outline; Back
returns to the row you came from.

Top-level titles show their length in the row and pane: TMDB's runtime for a
movie (the theatrical cut, so an extended or director's cut runs longer than
shown) and the season count for a show. The **All genres ▾** button beside
search filters the Movies or TV list to one TMDB genre; it appears wherever
titles have genres, and each folder keeps its own choice for the session.

## Previews and metadata

Previews and metadata are made once and saved on the share in a hidden mirror
tree, `movies/.mediashelf/…` and `tv/.mediashelf/…`: `NAME.jpg` (preview),
`NAME.poster.jpg` (TMDB poster) and `index.json` (metadata and "no preview"
markers). Writing there never changes a media folder's modified date, which the
Newest/Oldest sorts use. Preview order: saved preview, `Title.jpg` /
`Title-thumb.jpg` / `Title-poster.jpg` beside the video, TMDB backdrop
(top-level titles), then `poster/folder/cover.jpg` inside a folder, then a video
still. One worker reads saved previews and another makes stills, so slow stills
never hold up cached rows. To redo a preview, delete its file under `.mediashelf`.

Stills and TMDB lookups are slow on a TV box, so do them on a wired computer
instead. Close the app first, then run `./prefill.py` for everything or
`./prefill.py tv/Show` for one folder. It needs Linux with ffmpeg and a JDK, and
reads media through the GNOME mount, so open the share in Files first (or set
`SHARE=/path` to use another mount). It makes previews with ffmpeg and
fetches TMDB metadata, posters and backdrops for top-level titles. It then
uploads the results as GUEST with `tools/ShareSync.java` (run `./build.sh` once
first). The upload has to be as guest: the app writes as guest, and guest usually
can't write into folders another account created.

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

It opens the share through the GNOME mount, as prefill.py does, and connects it if
it isn't mounted yet (`SHARE=/path` uses another mount). It only ever reads the
share: that mount is often a named login, and guest, which the TV app and prefill.py
write as, can't write into folders it creates. So it makes no previews and looks
nothing up; a title that nothing has catalogued yet shows its folder name until the
TV app or prefill.py gets to it. Its settings are in `~/.config/media-shelf/`.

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

Put a TMDB v3 API key or v4 read-access token in `tmdb.key` (gitignored) and
rebuild. The key is compiled into the APK. Top-level movies and shows are looked
up once, as they first appear on screen. The title and year come from the folder
name, so `Dark City (1998) [1080p]` finds Dark City. The result (with its TMDB
id) is stored in `index.json`, with its genres and runtime (a show's seasons and
episode length). To redo a wrong match, delete its entry there. Entries matched
before genres were kept get them from `./prefill.py --meta`, which only updates
the two top-level `index.json` files (no stills or pruning).

Publication also adds episode names, descriptions and runtimes to the SQLite
catalog using the show's TMDB ID and episode numbers such as `S02E03` or
`2x03`. Put numbered videos directly in the show folder or in `Season 02`
or `Specials`. Bonus folders are skipped. If the filename includes an episode title, the
publisher checks it against TMDB to handle alternate broadcast orders and
combined episodes. The publisher reuses saved descriptions across runs and
retries missing ones. Unmatched files keep their local episode number and title.
These details sync with the catalog and require no client-side TMDB requests.

[TMDB's terms](https://www.themoviedb.org/api-terms-of-use) are between you and them,
as it is your key. Two worth knowing: no commercial use without an agreement, and no
keeping their data for more than six months. Media Shelf doesn't expire what it saved.

## Build

On Linux with Python 3, JDK 17 or 21, curl, zip, Android SDK platform 35 and build
tools 35.0.0 installed, set ANDROID_HOME and run `./build.sh`. The script verifies
the pinned Maven downloads and signs the APK with a local development key
under .build/. Keep that key to install future builds over this one.

Open MediaShelf.apk in the TV's file manager. Android TV may ask you to
allow that file manager to install apps. The launcher entry is **Media Shelf**.
For an authorized ADB device, use `adb -s DEVICE install -r MediaShelf.apk`.

Keep the APK to yourself: anyone who has it can read your TMDB key out of it.

## Tests

`python3 test/test_nas.py`, `test/test_desktop.py` and `test/test_shelf_import.py` run
on made-up settings and a fake share. `test/ReadAheadTest.java` checks the read-ahead on
a plain JVM; the command is in its header.

## Licence

[MIT](LICENSE), except the TMDB logo (`desktop/tmdb.svg`, `res/drawable-nodpi/tmdb.png`),
which is TMDB's. The build downloads [jcifs-ng](https://github.com/AgNO3/jcifs-ng) (LGPL 2.1),
Bouncy Castle and SLF4J, each under its own licence, and puts them in the APK.
