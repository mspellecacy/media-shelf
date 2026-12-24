"""Run with /usr/bin/python3 desktop/benchmark.py [movies|tv] [runs]."""
import os
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import catalog


def measure(label, fn, runs):
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        result = fn()
        times.append(round((time.perf_counter() - start) * 1000, 2))
    print(f"{label}: median {statistics.median(times):.2f} ms {times}", flush=True)
    return result


def main(folder, runs):
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(6) as pool:
        os.environ["XDG_CACHE_HOME"] = tmp
        items = measure("SMB catalog", lambda: catalog.load(folder), runs)
        paths = [i.poster or i.preview for i in catalog.arrange(items) if i.poster or i.preview][:24]
        print(len(items), "titles,", len(paths), "pictures")
        def pictures(read):
            return list(pool.map(read, paths))
        def remote(path):
            return Path(catalog.share(), path).read_bytes()
        expected = measure("SMB artwork", lambda: pictures(remote), runs)
        if not hasattr(catalog, "snapshot"):
            return
        fresh = measure("SMB + populate catalog", lambda: catalog.snapshot(folder, True), 1)
        def cached():
            return pictures(lambda path: catalog.picture(path, fresh[1]))
        assert measure("populate artwork", cached, 1) == expected
        local = measure("SQLite catalog", lambda: catalog.snapshot(folder), runs)
        assert [vars(i) for i in local[0]] == [vars(i) for i in fresh[0]]
        assert local[1] == fresh[1]
        assert measure("SQLite artwork", cached, runs) == expected


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "movies", int(sys.argv[2]) if len(sys.argv) > 2 else 7)
