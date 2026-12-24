"""Snapshot format shared by the publisher, GTK client and Android client."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import closing, contextmanager

PACKS = ("movies", "tv", "episodes")
PARTS = (*PACKS, "catalog")
DIRECTORY = ".mediashelf/snapshots"
MANIFEST = "manifest.json"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def filename(key, part):
    if key not in PARTS or not re.fullmatch("[a-f0-9]{64}", part["sha256"]):
        raise ValueError("Invalid component")
    return key + "-" + part["sha256"] + (".sqlite" if key == "catalog" else ".pack")


def manifest(root):
    try:
        raw = (root / MANIFEST).read_bytes()
    except FileNotFoundError:
        return None
    m = json.loads(raw)
    if m["format"] != 1 or not isinstance(m["version"], int):
        raise ValueError("Unsupported snapshot")
    for key in PARTS:
        part = m[key]
        filename(key, part)
        if not isinstance(part["size"], int) or not 0 <= part["size"] <= 8 << 30:
            raise ValueError("Invalid component size")
    return m


@contextmanager
def staged(target):
    # Create with ordinary share permissions so read-only clients can fetch it.
    tmp = target.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as out:
            yield out
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def publish_manifest(root, m):
    with staged(root / MANIFEST) as tmp:
        tmp.write(json.dumps(m, sort_keys=True).encode())


def database(path):
    return closing(sqlite3.connect(path.as_uri() + "?immutable=1&mode=ro", uri=True))


def cache(share):
    base = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base.absolute() / "media-shelf" / hashlib.sha256(os.fsencode(os.path.abspath(share))).hexdigest()


def sync(remote, local):
    """Return transferred component bytes, excluding the manifest. None means unpublished."""
    m = manifest(remote)
    if not m:
        return None
    local.mkdir(parents=True, mode=0o700, exist_ok=True)
    old = manifest(local)
    transferred = 0
    for key in PARTS:
        part = m[key]
        name = filename(key, part)
        dest = local / name
        if dest.exists() and dest.stat().st_size == part["size"] and old and old[key] == part:
            continue
        with tempfile.TemporaryDirectory(dir=local) as tmp:
            stage = Path(tmp) / name
            offset = 0
            if old and key in PACKS and part.get("base") == old[key]["sha256"]:
                base = local / filename(key, old[key])
                if base.exists() and digest(base) == part["base"]:
                    shutil.copyfile(base, stage)
                    offset = stage.stat().st_size
            with (remote / name).open("rb") as src, stage.open("ab") as out:
                src.seek(offset)
                remaining = part["size"] - offset
                while remaining > 0:
                    chunk = src.read(min(remaining, 256 * 1024))
                    if not chunk:
                        raise ValueError("Truncated " + key)
                    out.write(chunk)
                    remaining -= len(chunk)
                if src.read(1):
                    raise ValueError("Oversized " + key)
            if stage.stat().st_size != part["size"] or digest(stage) != part["sha256"]:
                raise ValueError("Invalid snapshot component " + key)
            stage.replace(dest)
            transferred += part["size"] - offset
    if old != m:
        publish_manifest(local, m)
        # Keep the previous generation for readers already displaying a folder.
        keep = {filename(k, v[k]) for v in (old, m) if v for k in PARTS}
        for path in local.iterdir():
            if path.name not in keep and re.fullmatch(r"(movies|tv|episodes|catalog)-[a-f0-9]{64}\.(pack|sqlite)", path.name):
                try:
                    path.unlink()
                except OSError:
                    pass
    return transferred


class Folder:
    """An artwork request retains the exact pack versions its offsets refer to."""
    def __init__(self, local, m):
        self.version = (local, m["version"], m["catalog"]["sha256"])
        self.packs = {k: local / filename(k, m[k]) for k in PACKS}
        self.refs = {}

    def __hash__(self):
        return hash(self.version)

    def __eq__(self, other):
        return isinstance(other, Folder) and self.version == other.version

    def register(self, ref):
        if ref:
            path, pack, start, length = ref
            self.refs[path] = (self.packs[pack], start, length)
            return path

    def picture(self, path):
        file, start, length = self.refs[path]
        if start < 0 or length < 0 or length > 32 << 20:
            raise OSError("Invalid artwork range")
        with file.open("rb") as f:
            f.seek(start)
            data = f.read(length)
            if len(data) != length:
                raise OSError("Incomplete artwork")
            return data


def read(local, path, item):
    m = manifest(local)
    if not m:
        return None
    folder = Folder(local, m)
    with database(local / filename("catalog", m["catalog"])) as db:
        row = db.execute("SELECT items FROM folders WHERE path=?", (path,)).fetchone()
    if not row:
        return [], folder
    items = []
    for name, is_dir, size, modified, meta, preview, poster in json.loads(row[0]):
        if not name or name.startswith(".") or "/" in name or "\x00" in name:
            raise ValueError("Invalid media name")
        items.append(item(path, name, is_dir, size, modified, meta, folder.register(preview), folder.register(poster)))
    return items, folder
