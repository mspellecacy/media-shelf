# Versioned library snapshots

Run the publisher from a Linux desktop after updating the library or running
prefill. It uses the same GNOME mount and SHARE override as the desktop app.
Use one publisher at a time with a stable source tree and a trusted share.
The publishing account needs write access at the share root and Android's
guest account needs read access to the resulting files.

```sh
/usr/bin/python3 desktop/publish.py
```

This writes to `.mediashelf/snapshots/` at the share root. It leaves the original
media and per-library mirrors intact. The publisher scans all folders and hashes
the referenced artwork each run. It builds SQLite locally, checks uploaded
components, then replaces manifest.json last. Run again after library changes.
Refresh on the clients checks for a publication. It cannot publish new titles.

The manifest has a generation number and independent SHA-256 versions for the
catalog and three packs. SQLite stores folder rows and image ranges. The packs
contain unmodified image bytes, deduplicated within each pack. Movies and TV
hold the top-level images. Episodes holds all nested previews, including movies.
The publisher uploads a whole new file for each changed pack. It leaves older
generations on the NAS so concurrent readers can finish. Allow space for those
files. Use `--compact` to rebuild active packs without obsolete bytes. This
doesn't remove historical files.

Desktop and Android check on startup and Refresh. With a local snapshot,
startup reads it immediately while the check runs in the background. Downloaded
components are checked before the local manifest switches. Clients with the
matching previous pack copy that prefix locally and download only the tail.
Skipped pack revisions or compaction can require a full pack download. A
metadata change downloads the catalog. Clients retain the previous generation
for in-flight reads. Without a published or installed snapshot the earlier
folder cache below still works. Playback requires the NAS.

## Desktop measurements over SMB

The full fixture held 1,105 folders, 6,577 artwork references and 6,148 distinct
images across packs. All references were verified against the stored hashes.
Measurements use a temporary NAS directory and an isolated local cache.

| Operation | Component payload | Time |
|---|---:|---:|
| First sync | 114,278,972 bytes | 1.905 s |
| Unchanged check | 456-byte manifest only | 4.94 ms |
| Simulated new movie | 3,407,872-byte catalog + 30,746-byte JPEG | 127.31 ms |

| Browse operation | Live SMB | Local snapshot |
|---|---:|---:|
| Movies, 481 titles | 98.39 ms | 2.24 ms |
| TV, 72 titles | 31.05 ms | 0.50 ms |
| 24 movie images | 108.97 ms | 1.46 ms |
| 24 TV images | 70.25 ms | 1.41 ms |

Medians of seven runs except single initial and incremental syncs. Transfer
counts exclude SMB overhead. Times exclude publishing, disk spin-up, decoding
and UI rendering. The incremental fixture adds a synthetic movie and a modified
copy of an existing JPEG. The original share contents are unchanged.

A separate test kept one remote pack handle open. The first 24 seeks took
21.67 ms for Movies and 33.89 ms for TV. Seven-run medians fell to 0.36 and
0.18 ms. A single range read after those seeks measured 0.18 and 0.82 ms
respectively. These repeated reads benefit from filesystem caching. They do
not measure uncached network latency. Both individual JPEGs and local client
reads used six workers, while pack seeks and range reads used one open handle.

To reproduce without publishing a live manifest, choose an empty local staging
directory. The second command stages a disposable copy on the mounted share.
Omit `--nas` for local sync testing. Live SMB comparisons still need the share.

```sh
stage=$(mktemp -d)
/usr/bin/python3 desktop/publish.py --dest "$stage"
/usr/bin/python3 desktop/bench_replica.py "$stage" --nas
```

## Earlier per-folder cache benchmark (unpublished libraries)

Run from the checkout in a GNOME desktop session with the share mounted.

```sh
/usr/bin/python3 desktop/benchmark.py movies
/usr/bin/python3 desktop/benchmark.py tv
```

The harness uses an empty temporary cache, checks item fields and artwork bytes,
and leaves the NAS unchanged. Artwork means the first 24 available posters or
previews in title order with six readers. Times are milliseconds, medians of
seven reads except for the single initial fill. The NAS and OS caches were
warm. These measurements exclude GTK rendering, image decoding and disk spin-up.

| Desktop operation | SMB | SMB plus first fill | Local SQLite |
|---|---:|---:|---:|
| Movies, 481 entries | 77.30 | 87.36 | 2.30 |
| Movies artwork | 77.04 | 92.31 | 4.73 |
| TV, 72 entries | 18.02 | 33.07 | 0.86 |
| TV artwork | 75.06 | 94.12 | 4.71 |

Run outside a sandbox that blocks the desktop session bus. Gio falling back
to the FUSE path increased Movies enumeration to roughly 1.9 seconds here.

## Cache behavior

Each client stores a folder snapshot for 24 hours from the last live scan.
Refresh (F5 on desktop) rescans the current folder and resets its artwork.
The share remains authoritative. New titles and changes from other devices
may take until expiry or Refresh to appear. An uncached picture still needs
the NAS. Android uses live scans for TMDB enrichment and still generation,
so use Refresh to generate missing previews while browsing a cached folder.

Desktop uses XDG_CACHE_HOME/media-shelf/catalog.db (normally under ~/.cache).
Android uses the private application database catalog.db. Pictures are evicted
in batches above 256 MiB on desktop or 128 MiB on Android, measured as encoded
image bytes. Individual files above 2 MiB or 1 MiB respectively bypass storage.
SQLite may keep freed pages for reuse.
