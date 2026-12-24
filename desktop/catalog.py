"""What Media Shelf shows: folders, titles and saved artwork on the share. No GTK. Writes only to the local cache.

The share is read through the GNOME mount, a named login. The TV app and prefill.py write .mediashelf as
guest, and guest can't write into anything the named login creates there, so the desktop app only reads it.
The rules (what counts as a video, titles, lengths, sort orders) are those of Shelf.java and Library.java."""
from contextlib import closing, contextmanager
import json
import os
import re
import sqlite3
import sys
import threading
import time
import unicodedata
from pathlib import Path

if __package__:
    from . import replica
else:
    import replica

from gi.repository import Gio, GLib

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nas  # noqa: E402  (share.conf, which the TV app and prefill.py use too)

LIBRARIES = {"movies": "Movies", "tv": "TV shows"}
ORDERS = ["Title A–Z", "Title Z–A", "Newest first", "Oldest first", "Largest first", "Smallest first"]
VIDEO = re.compile(r".*\.(mkv|mp4|m4v|avi|mov|wmv|ts|m2ts|mts|webm|mpg|mpeg|vob|flv|3gp|ogm|ogv)$", re.I | re.S)
IMAGES = (".jpg", ".jpeg", ".png", ".webp")


class NotSet(Exception):
    """share.conf doesn't say which NAS to use."""


class NotMounted(Exception):
    """The share isn't there at all, as opposed to one folder missing from it."""


def share():
    return nas.folder()


def stem(name):
    dot = name.rfind(".")
    return name[:dot] if dot > 0 else name


def parent(path):
    """'tv/Firefly' -> 'tv'; None for a library itself."""
    return path.rpartition("/")[0] or None


def valid(path):
    parts = path.split("/") if isinstance(path, str) else [""]
    return parts[0] in LIBRARIES and not any(p in ("", ".", "..") for p in parts)


def cache_dir(path):
    """The mirror folder holding the previews and index.json for the entries of path."""
    library, slash, rest = path.partition("/")
    return f"{library}/.mediashelf{slash}{rest}"


def natural(text):
    """Sort key that ignores case and accents and puts 'Alien 3' before 'Alien 10'."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p) for p in re.split(r"(\d+)", plain) if p], text


def entries(path):
    """(name, is_folder, size, modified) for everything in a folder. Gio gets this in one request per folder;
    os.scandir needs another round trip to the NAS for each entry (0.6 s for Movies rather than 0.02)."""
    listing = Gio.File.new_for_path(os.path.join(share(), path)).enumerate_children(
        "standard::name,standard::type,standard::size,time::modified", Gio.FileQueryInfoFlags.NONE, None)
    try:
        return [(i.get_name(), i.get_file_type() == Gio.FileType.DIRECTORY, i.get_size(),
                 i.get_attribute_uint64("time::modified")) for i in listing]
    finally:
        listing.close(None)


class Item:
    """One folder or video. preview and poster are paths below the share, or None."""

    def __init__(self, folder, name, is_folder, size=0, modified=0, meta=None, preview=None, poster=None):
        self.name, self.path, self.is_folder = name, f"{folder}/{name}", is_folder
        self.size, self.modified = 0 if is_folder else size, modified
        self.meta = meta if isinstance(meta, dict) and meta.get("title") else {}
        self.preview, self.poster = preview, poster

    @property
    def file(self):
        return os.path.join(share(), self.path)

    @property
    def title(self):
        if not self.meta:
            return self.name if self.is_folder else stem(self.name)
        year = self.meta.get("year")
        return self.meta["title"] + (f" ({year})" if year else "")

    @property
    def genres(self):
        return self.meta.get("genres") or []

    @property
    def rating(self):
        score = self.meta.get("rating") or 0
        return f"★ {score:.1f}" if score > 0 else ""

    @property
    def overview(self):
        return self.meta.get("overview") or ""

    @property
    def tags(self):
        """What the cleaned-up title drops: ['2160p', "Director's Cut"]. Tells copies of a film apart."""
        return re.findall(r"\[([^\]]+)\]", self.name) if self.meta else []

    @property
    def date(self):
        return time.strftime("%b %-d, %Y", time.localtime(self.modified))

    @property
    def size_text(self):
        return "Folder" if self.is_folder else GLib.format_size(self.size)

    def length(self, full=False):
        """TMDB runtime ("2h 12m"); a show gives its seasons, and with full its episode length too."""
        run, seasons = self.meta.get("runtime") or 0, self.meta.get("seasons") or 0
        hours, minutes = divmod(run, 60)
        text = " ".join(([f"{hours}h"] if hours else []) + ([f"{minutes}m"] if minutes else []))
        if not seasons:
            return text
        count = f"{seasons} season" + ("" if seasons == 1 else "s")
        return f"{count}   ·   {text} episodes" if full and text else count


def load(path, *, strict=False):
    """The items in a folder, unsorted. Raises NotSet, NotMounted, or GLib.Error when only this folder can't be read."""
    if not valid(path):
        raise ValueError(path)
    if not (os.environ.get("SHARE") or nas.is_set()):
        raise NotSet
    try:
        listing = entries(path)
    except GLib.Error:
        if not os.path.isdir(share()):
            raise NotMounted from None
        raise
    cache = cache_dir(path)
    try:
        saved = {name for name, *_ in entries(cache)}
    except GLib.Error as error:
        if strict and not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_FOUND):
            raise
        saved = set()  # nothing catalogued here yet
    index = {}
    if "index.json" in saved:
        try:
            with open(os.path.join(share(), cache, "index.json"), encoding="utf-8") as f:
                index = json.load(f)
        except (OSError, ValueError) as e:
            if strict:
                raise
            print(f"media-shelf: unreadable {cache}/index.json: {e}", flush=True)
    if not isinstance(index, dict):
        if strict:
            raise ValueError("Invalid metadata index in " + cache)
        index = {}
    images = {name.lower(): name for name, is_folder, *_ in listing if not is_folder and name.lower().endswith(IMAGES)}

    def beside(base):
        for suffix in ("-thumb", "-poster", ""):
            for ext in IMAGES:
                if found := images.get((base + suffix + ext).lower()):
                    return f"{path}/{found}"

    items = []
    for name, is_folder, size, modified in listing:
        if name.startswith(".") or not (is_folder or VIDEO.match(name)):
            continue
        preview = f"{cache}/{name}.jpg" if name + ".jpg" in saved else beside(name if is_folder else stem(name))
        poster = f"{cache}/{name}.poster.jpg" if name + ".poster.jpg" in saved else None
        items.append(Item(path, name, is_folder, size, modified, index.get(name), preview, poster))
    return items


def only_video(item):
    """The one video directly inside a folder, as for nearly every movie; None when there are more, or none."""
    found = packed(item.path)
    if found:
        videos = [i for i in found[0] if not i.is_folder]
        return videos[0] if len(videos) == 1 else None
    videos = [e for e in entries(item.path) if not e[1] and not e[0].startswith(".") and VIDEO.match(e[0])]
    return Item(item.path, *videos[0]) if len(videos) == 1 else None


def arrange(items, query="", genre=None, order=0):
    """The items to show: those matching the search and genre, folders first, in one of ORDERS."""
    query = query.strip().lower()
    found = [i for i in items if (not genre or genre in i.genres) and (query in i.name.lower() or query in i.title.lower())]
    found.sort(key=lambda i: natural(i.title), reverse=order == 1)
    if order in (2, 3):
        found.sort(key=lambda i: i.modified, reverse=order == 2)
    elif order in (4, 5):
        found.sort(key=lambda i: i.size, reverse=order == 4)
    found.sort(key=lambda i: not i.is_folder)
    return found


def genre_counts(items):
    counts = {}
    for item in items:
        for genre in item.genres:
            counts[genre] = counts.get(genre, 0) + 1
    return sorted(counts.items(), key=lambda c: natural(c[0]))


# Cache whole folders, the unit of browsing. Each refresh gets a new artwork
# namespace so an in-flight read cannot reintroduce an old image.
@contextmanager
def database():
    root = os.path.join(os.getenv("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "media-shelf")
    os.makedirs(root, mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(os.path.join(root, "catalog.db"), timeout=2)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("CREATE TABLE IF NOT EXISTS folders (source TEXT PRIMARY KEY, stamp INTEGER, items TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS pictures (stamp INTEGER, path TEXT, data BLOB, PRIMARY KEY(stamp,path))")
        yield db


def snapshot(path, refresh=False):
    if not valid(path):
        raise ValueError(path)
    if not (os.environ.get("SHARE") or nas.is_set()):
        raise NotSet
    if refresh:
        synchronize()
    found = packed(path)
    if found:
        return found
    source = os.path.join(os.path.abspath(share()), path)
    if not refresh:
        try:
            with database() as db:
                row = db.execute("SELECT stamp,items FROM folders WHERE source=?", (source,)).fetchone()
            if row and 0 <= time.time_ns() - row[0] < 86400 * 10**9:
                return [Item(path, *args) for args in json.loads(row[1])], row[0]
        except (OSError, sqlite3.Error, ValueError, TypeError):
            pass
    stamp = time.time_ns()
    items = load(path)
    data = json.dumps([[i.name, i.is_folder, i.size, i.modified, i.meta, i.preview, i.poster] for i in items])
    try:
        with database() as db:
            db.execute("INSERT OR REPLACE INTO folders VALUES (?,?,?)", (source, stamp, data))
            db.execute("DELETE FROM pictures WHERE stamp NOT IN (SELECT stamp FROM folders)")
    except (OSError, sqlite3.Error):
        pass
    return items, stamp


def picture(path, stamp):
    if isinstance(stamp, replica.Folder):
        return stamp.picture(path)
    try:
        with database() as db:
            row = db.execute("SELECT data FROM pictures WHERE stamp=? AND path=?", (stamp, path)).fetchone()
            if row:
                return row[0]
    except (OSError, sqlite3.Error):
        pass
    with open(os.path.join(share(), path), "rb") as f:
        data = f.read()
    if data and len(data) <= 2 << 20:
        try:
            with database() as db:
                db.execute("INSERT OR REPLACE INTO pictures VALUES (?,?,?)", (stamp, path, data))
                if db.execute("SELECT sum(length(data)) FROM pictures").fetchone()[0] > 256 << 20:
                    db.execute("DELETE FROM pictures WHERE rowid IN (SELECT rowid FROM pictures ORDER BY rowid LIMIT 64)")
        except (OSError, sqlite3.Error):
            pass
    return data


_sync_lock = threading.Lock()


def synchronize():
    """Runs on a worker. A failed update leaves the last usable snapshot selected."""
    with _sync_lock:
        try:
            root = share()
            return replica.sync(Path(root) / replica.DIRECTORY, replica.cache(root))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as e:
            print(f"media-shelf: snapshot sync failed: {e}", file=sys.stderr)
            return None


def packed(path):
    try:
        return replica.read(replica.cache(share()), path, Item)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as e:
        print(f"media-shelf: local snapshot unavailable: {e}", file=sys.stderr)
