"""Measure an isolated replica. --nas stages temporary files on the mounted share."""
import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import tempfile

import catalog
from benchmark import measure
import replica as r


def update(source, remote, tmp):
    """Simulate adding a title and a distinct JPEG with a comment marker."""
    m = r.manifest(source)
    m["version"] += 1
    dbfile = tmp / "new.sqlite"
    shutil.copyfile(source / r.filename("catalog", m["catalog"]), dbfile)
    old = m["movies"]
    pack = tmp / "new.pack"
    shutil.copyfile(source / r.filename("movies", old), pack)
    with closing(sqlite3.connect(dbfile)) as db:
        rows = json.loads(db.execute("SELECT items FROM folders WHERE path='movies'").fetchone()[0])
        _, _, start, size = next(i[-1] for i in rows if i[-1])
        with pack.open("ab+") as f:
            f.seek(start)
            data = f.read(size)
            assert data.startswith(b"\xff\xd8")
            data = data[:2] + b"\xff\xfe\x00\x06test" + data[2:]
            size = len(data)
            f.write(data)
        db.execute("INSERT INTO artwork VALUES (?,?,?,?)",
                   ("movies", hashlib.sha256(data).hexdigest(), old["size"], size))
        rows.append(["Example.mp4", False, 1, 0, {}, None, ["Example.jpg", "movies", old["size"], size]])
        db.execute("UPDATE folders SET items=? WHERE path='movies'", (json.dumps(rows, separators=(",", ":")),))
        db.commit()
    for key, path in (("movies", pack), ("catalog", dbfile)):
        m[key] = {"sha256": r.digest(path), "size": path.stat().st_size}
        shutil.copyfile(path, remote / r.filename(key, m[key]))
    m["movies"]["base"] = old["sha256"]
    r.publish_manifest(remote, m)
    print("delta", size, "catalog", m["catalog"]["size"])
    return size + m["catalog"]["size"]


def remote_pictures(f, spans, batch):
    if batch:
        start = min(s for s, _ in spans)
        end = max(s + length for s, length in spans)
        f.seek(start)
        data = f.read(end - start)
        return [data[s - start:s - start + size] for s, size in spans]
    data = []
    for start, size in spans:
        f.seek(start)
        data.append(f.read(size))
    return data


def run(source, remote, tmp):
    m = r.manifest(source)
    for file in [source / r.MANIFEST, *(source / r.filename(k, m[k]) for k in r.PARTS)]:
        shutil.copyfile(file, remote / file.name)
    local = tmp / "client"
    def sync():
        return r.sync(remote, local)
    print("initial bytes", measure("Initial sync", sync, 1))
    assert measure("Unchanged sync", sync, 7) == 0
    with ThreadPoolExecutor(6) as pool:
        for folder in catalog.LIBRARIES:
            live = measure(folder + " SMB", lambda: catalog.load(folder), 7)
            items, reader = measure(folder + " local", lambda: r.read(local, folder, catalog.Item), 7)
            assert sorted(i.name for i in live) == sorted(i.name for i in items)
            paths = [i.poster or i.preview for i in catalog.arrange(items) if i.poster or i.preview][:24]
            def pictures(fn):
                return list(pool.map(fn, paths))
            root = Path(catalog.share())
            expected = measure("24 SMB", lambda: pictures(lambda p: (root / p).read_bytes()), 7)
            refs = [reader.refs[p] for p in paths]
            spans = [(s, length) for _, s, length in refs]
            with (remote / refs[0][0].name).open("rb", buffering=0) as f:
                for batch in (False, True):
                    result = measure("24 SMB pack " + ("batch" if batch else "seeks"),
                                     lambda: remote_pictures(f, spans, batch), 7)
                    assert result == expected
            assert measure("24 local", lambda: pictures(reader.picture), 7) == expected
    expected = update(source, remote, tmp)
    assert measure("Incremental sync", sync, 1) == expected
    items, reader = r.read(local, "movies", catalog.Item)
    assert items[-1].name == "Example.mp4" and reader.picture(items[-1].poster)
    print("Checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--nas", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory(
            dir=catalog.share() if args.nas else None, prefix=".shelf-bench-") as remote:
        run(args.source, Path(remote), Path(tmp))
