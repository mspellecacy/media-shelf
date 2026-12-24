# Local catalog benchmark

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
