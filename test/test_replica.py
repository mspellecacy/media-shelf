"""Exercise the publisher and client using an isolated share and cache."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))
import catalog
import publish
import replica as r


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.root = home / "nas"
        self.remote = self.root / r.DIRECTORY
        env = patch.dict(os.environ, SHARE=str(self.root), XDG_CACHE_HOME=str(home / "cache"))
        env.start()
        self.addCleanup(env.stop)
        self.local = r.cache(self.root)
        (self.root / "tv").mkdir(parents=True)
        (self.root / "movies/A").mkdir(parents=True)
        (self.root / "movies/A/film.mkv").touch()
        self.art = self.root / "movies/.mediashelf"
        self.art.mkdir()
        self.pic = self.art / "A.poster.jpg"
        self.pic.write_bytes(b"one")
        self.m = publish.publish(self.remote)
        self.assertEqual(catalog.synchronize(), sum(self.m[k]["size"] for k in r.PARTS))

    def test_unchanged_offline(self):
        self.assertEqual(publish.publish(self.remote), self.m)
        self.assertEqual(catalog.synchronize(), 0)
        self.root.rename(self.root.parent / "unmounted")
        with patch.object(catalog, "entries", side_effect=AssertionError):
            items, source = catalog.snapshot("movies")
            self.assertEqual(catalog.picture(items[0].poster, source), b"one")
            self.assertEqual(catalog.only_video(items[0]).name, "film.mkv")

    def test_append_metadata_compact(self):
        items, old = catalog.snapshot("movies")
        self.pic.write_bytes(b"replacement")
        m = publish.publish(self.remote)
        self.assertEqual(m["movies"]["base"], self.m["movies"]["sha256"])
        self.assertEqual(catalog.synchronize(), m["catalog"]["size"] + len(b"replacement"))
        self.assertEqual(catalog.picture(items[0].poster, old), b"one")
        (self.art / "index.json").write_text(json.dumps({"A": {"title": "New name"}}))
        m2 = publish.publish(self.remote)
        self.assertEqual(catalog.synchronize(), m2["catalog"]["size"])
        self.assertEqual(catalog.snapshot("movies")[0][0].title, "New name")
        compact = publish.publish(self.remote, compact=True)
        self.assertNotIn("base", compact["movies"])
        self.assertEqual(compact["movies"]["size"], len(b"replacement"))
        self.assertEqual(catalog.synchronize(), compact["catalog"]["size"] + compact["movies"]["size"])
        items, source = catalog.snapshot("movies")
        self.assertEqual(catalog.picture(items[0].poster, source), b"replacement")

    def test_skipped_and_corrupt(self):
        self.pic.write_bytes(b"two")
        publish.publish(self.remote)
        self.pic.write_bytes(b"three")
        m = publish.publish(self.remote)
        file = self.remote / r.filename("catalog", m["catalog"])
        data = file.read_bytes()
        file.write_bytes(b"x" * len(data))
        with self.assertRaises(ValueError):
            r.sync(self.remote, self.local)
        self.assertEqual(r.manifest(self.local), self.m)
        items, source = catalog.snapshot("movies")
        self.assertEqual(catalog.picture(items[0].poster, source), b"one")
        file.write_bytes(data)
        self.assertEqual(catalog.synchronize(), len(data) + m["movies"]["size"])
        self.assertEqual(r.manifest(self.local), m)

    def test_bad_index(self):
        (self.art / "index.json").write_text("{")
        with self.assertRaises(ValueError):
            publish.publish(self.remote)
        self.assertEqual(r.manifest(self.remote), self.m)

    def test_episode_descriptions(self):
        show = self.root / "tv/Show"
        season = show / "Season 01"
        season.mkdir(parents=True)
        (season / "Show S01E01.mkv").touch()
        (season / "Show S01E01-E02.mkv").touch()
        (season / "Show S01E03.mkv").touch()
        mirror = self.root / "tv/.mediashelf"
        mirror.mkdir()
        (mirror / "index.json").write_text(json.dumps({"Show": {"title": "Show", "tmdb": 13}}))
        data = {"episodes": [{"episode_number": 1, "name": "Arrival", "overview": "They land.", "runtime": 20},
                             {"episode_number": 2, "name": "Home", "overview": "They leave.", "runtime": 25}]}
        with patch("prefill.KEY", "test"), patch("prefill.fetch", return_value=json.dumps(data)) as fetch:
            m = publish.publish(self.remote)
            fetch.assert_called_once_with("https://api.themoviedb.org/3/tv/13/season/1?language=en-US")
            self.assertEqual(catalog.synchronize(), m["catalog"]["size"])
            rows, _ = catalog.snapshot("tv/Show/Season 01")
            videos = {i.name: i for i in rows}
            one = videos["Show S01E01.mkv"]
            both = videos["Show S01E01-E02.mkv"]
            missing = videos["Show S01E03.mkv"]
            self.assertEqual(one.title, "S01E01 — Arrival")
            self.assertEqual(one.overview, "They land.")
            self.assertEqual(both.overview, "Arrival\nThey land.\n\nHome\nThey leave.")
            self.assertEqual(both.length(), "45m")
            self.assertFalse(missing.overview)
            (season / missing.name).unlink()
            fetch.side_effect = AssertionError("previous descriptions should be reused")
            publish.publish(self.remote, compact=True)

    def test_episode_numbering(self):
        identify = publish.episode_meta.identify
        self.assertEqual(identify("tv/Show/Specials", "Show.S00E02.mkv"), (0, [2]))
        self.assertEqual(identify("tv/Show", "Show 2x03.mp4"), (2, [3]))
        self.assertIsNone(identify("tv/Show/Season 1", "Show S02E01.mkv"))
        self.assertIsNone(identify("tv/Show/Extras", "Show S02E01.mkv"))
        self.assertIsNone(identify("tv/Show/Season 2/Deleted Scenes", "Show S02E01.mkv"))
        self.assertIsNone(identify("tv/Show/Season 2", "Show S02EX1.mkv"))

    def test_disc_order_and_combined_premiere(self):
        select = publish.episode_meta.select
        entries = {1: {"name": "Pilot"}, 2: {"name": "The Return"}, 3: {"name": "Home"}}
        self.assertEqual(select(entries, [1, 2], "Pilot"), [entries[1]])
        self.assertEqual(select(entries, [3], "The Return"), [entries[2]])
        self.assertEqual(select(entries, [1], "No match"), [])
        self.assertEqual(select(entries, [1, 2], "The Return & Home"), [entries[2], entries[3]])
