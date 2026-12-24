"""Publish a read-only replica of the current NAS library."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
import hashlib
from pathlib import Path
import shutil
import sqlite3
import tempfile
import json

if __package__:
    from . import catalog, episode_meta, replica as r
else:
    import catalog
    import episode_meta
    import replica as r


def folders():
    pending = list(catalog.LIBRARIES)
    with ThreadPoolExecutor(5) as pool:
        while pending:
            level, pending = sorted(pending), []
            for path, items in zip(level, pool.map(lambda p: catalog.load(p, strict=True), level)):
                items.sort(key=lambda i: catalog.natural(i.title))
                pending.extend(i.path for i in items if i.is_folder)
                yield path, items


def build(stage, dest, old, compact):
    offsets = {}
    episodes = episode_meta.Episodes()
    if old:
        # Never use SQLite directly over the network.
        for key in (("catalog",) if compact else r.PARTS):
            file = dest / r.filename(key, old[key])
            shutil.copyfile(file, stage / key)
            if r.digest(stage / key) != old[key]["sha256"]:
                raise ValueError("Corrupt previous " + key)
        with r.database(stage / "catalog") as prev:
            episodes.restore(prev)
            if not compact:
                for pack, sha, start, size in prev.execute("SELECT * FROM artwork"):
                    offsets[pack, sha] = (start, size)
        (stage / "catalog").unlink()

    with ExitStack() as stack:
        files = {k: stack.enter_context((stage / k).open("ab")) for k in r.PACKS}
        db = stack.enter_context(closing(sqlite3.connect(stage / "catalog")))
        db.execute("CREATE TABLE folders(path TEXT PRIMARY KEY, items TEXT)")
        db.execute("CREATE TABLE artwork(pack TEXT, sha TEXT, start INTEGER, size INTEGER, PRIMARY KEY(pack,sha))")
        pool = stack.enter_context(ThreadPoolExecutor(6))
        root = Path(catalog.share())
        for folder, items in folders():
            episodes.enrich(folder, items)
            pack = folder if folder in catalog.LIBRARIES else "episodes"
            paths = list(dict.fromkeys(p for i in items for p in (i.poster, i.preview) if p))
            refs = {None: None}
            for path, data in zip(paths, pool.map(lambda p: (root / p).read_bytes(), paths)):
                sha = hashlib.sha256(data).hexdigest()
                if (pack, sha) not in offsets:
                    offsets[pack, sha] = (files[pack].tell(), len(data))
                    files[pack].write(data)
                start, size = offsets[pack, sha]
                db.execute("INSERT OR IGNORE INTO artwork VALUES (?,?,?,?)", (pack, sha, start, size))
                refs[path] = [path, pack, start, size]
            rows = [[i.name, i.is_folder, i.size, i.modified, i.meta, refs[i.preview], refs[i.poster]] for i in items]
            db.execute("INSERT INTO folders VALUES (?,?)", (folder, json.dumps(rows, sort_keys=True, separators=(",", ":"))))
        print(db.execute("SELECT count(*) FROM folders").fetchone()[0], "folders",
              db.execute("SELECT count(*) FROM artwork").fetchone()[0], "distinct pictures")
        print(f"Episode descriptions {episodes.described}/{episodes.matched}, {episodes.requests} season requests, {episodes.errors} errors")
        db.commit()


def publish(dest, compact=False):
    dest = dest.absolute()
    old = r.manifest(dest)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        build(stage, dest, old, compact)
        m = {"format": 1, "version": old["version"] + 1 if old else 1}
        dest.mkdir(parents=True, exist_ok=True)
        for key in r.PARTS:
            f = stage / key
            part = {"sha256": r.digest(f), "size": f.stat().st_size}
            if old and old[key]["sha256"] == part["sha256"]:
                m[key] = old[key]
                continue
            if old and key in r.PACKS and not compact:
                part["base"] = old[key]["sha256"]
            m[key] = part
            target = dest / r.filename(key, part)
            with r.staged(target) as out, f.open("rb") as src:
                shutil.copyfileobj(src, out)
                out.close()
                if r.digest(Path(out.name)) != part["sha256"]:
                    raise ValueError("Upload failed verification")
        if old and all(m[k] == old[k] for k in r.PARTS):
            return old
        r.publish_manifest(dest, m)
        return m


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=Path(catalog.share()) / r.DIRECTORY)
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args()
    print(publish(args.dest, args.compact))
