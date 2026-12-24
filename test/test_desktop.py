#!/usr/bin/env python3
"""Tests for the desktop app's catalog and player launching. Run: python3 test/test_desktop.py

Everything happens on a fake share in a temporary folder; no window opens and no player starts."""
import json, os, shutil, sys, tempfile, unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="shelf-desktop-test-")
os.environ["SHARE"] = os.path.join(TMP, "share")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "desktop"))
import catalog, players  # noqa: E402

DUNE = {"tmdb": 1, "title": "Dune", "year": "2021", "rating": 7.79, "genres": ["Science Fiction", "Adventure"], "runtime": 155}
SHOW = {"tmdb": 2, "title": "Firefly", "year": "2002", "rating": 0, "genres": ["Drama"], "runtime": 45, "seasons": 1}


def tearDownModule():
    shutil.rmtree(TMP)


def put(rel, data=b"x", age=0):
    path = os.path.join(catalog.share(), rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    os.utime(path, (1_700_000_000 - age,) * 2)


def names(items):
    return [i.name for i in items]


class Share(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(catalog.share(), ignore_errors=True)
        for library in catalog.LIBRARIES:
            os.makedirs(os.path.join(catalog.share(), library))

    def test_local_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, XDG_CACHE_HOME=tmp):
            put("movies/Dune.mkv")
            put("movies/.mediashelf/Dune.mkv.jpg", b"original")
            put("movies/.mediashelf/index.json", json.dumps({"Dune.mkv": DUNE}).encode())
            first, stamp = catalog.snapshot("movies")
            art = first[0].preview
            self.assertEqual(catalog.picture(art, stamp), b"original")
            put("movies/New.mp4")
            put(art, b"replacement")
            with mock.patch.object(catalog, "entries", side_effect=AssertionError), mock.patch("builtins.open", side_effect=AssertionError):
                cached, same = catalog.snapshot("movies")
                self.assertEqual(stamp, same)
                self.assertEqual([vars(i) for i in first], [vars(i) for i in cached])
                self.assertEqual(catalog.picture(art, same), b"original")
            updated, new = catalog.snapshot("movies", refresh=True)
            self.assertEqual(len(updated), 2)
            self.assertEqual(catalog.picture(art, new), b"replacement")
            put("movies/Third.mkv")
            with mock.patch("time.time_ns", return_value=new + 86400 * 10**9):
                self.assertEqual(len(catalog.snapshot("movies")[0]), 3)

    def test_cache_unavailable(self):
        put("movies/Test.mp4")
        with mock.patch.object(catalog, "database", side_effect=OSError):
            self.assertEqual(names(catalog.snapshot("movies")[0]), ["Test.mp4"])

    def test_paths(self):
        self.assertEqual(catalog.cache_dir("movies"), "movies/.mediashelf")
        self.assertEqual(catalog.cache_dir("tv/Firefly (2002)/Season 01"), "tv/.mediashelf/Firefly (2002)/Season 01")
        self.assertEqual(catalog.parent("tv/Firefly/Season 01"), "tv/Firefly")
        self.assertIsNone(catalog.parent("tv"))
        for bad in ("", "Backups", "tv/../Backups", "tv//x", "/etc", None):
            self.assertFalse(catalog.valid(bad), bad)
            self.assertRaises(ValueError, catalog.load, bad)

    def test_load(self):
        put("movies/Dune (2021) [2160p] [IMAX]/Dune.mkv")
        put("movies/Loose Film.MP4", b"x" * 2000)
        put("movies/loose film-poster.PNG")
        put("movies/notes.txt")
        put("movies/.mediashelf/Dune (2021) [2160p] [IMAX].jpg")
        put("movies/.mediashelf/Dune (2021) [2160p] [IMAX].poster.jpg")
        put("movies/.mediashelf/index.json", json.dumps({"Dune (2021) [2160p] [IMAX]": DUNE, "Loose Film.MP4": {"tmdb": 0}}).encode())
        dune, loose = catalog.arrange(catalog.load("movies"))
        self.assertEqual((dune.title, dune.rating, dune.length(), dune.tags), ("Dune (2021)", "★ 7.8", "2h 35m", ["2160p", "IMAX"]))
        self.assertEqual(dune.poster, "movies/.mediashelf/Dune (2021) [2160p] [IMAX].poster.jpg")
        self.assertEqual((dune.is_folder, dune.size_text), (True, "Folder"))
        self.assertEqual((loose.title, loose.rating, loose.length(), loose.tags), ("Loose Film", "", "", []))
        self.assertEqual((loose.preview, loose.poster, loose.size), ("movies/loose film-poster.PNG", None, 2000))

    def test_damaged_or_missing_index(self):
        put("tv/Firefly/Season 01/Firefly - S01E01.mkv")
        self.assertEqual(names(catalog.load("tv")), ["Firefly"])
        for text in (b"{nope", b"[1, 2]", b'{"Firefly": "text"}'):
            put("tv/.mediashelf/index.json", text)
            self.assertEqual([i.title for i in catalog.load("tv")], ["Firefly"])

    def test_missing_folder_and_missing_share(self):
        self.assertRaises(catalog.GLib.Error, catalog.load, "tv/Gone")
        shutil.rmtree(catalog.share())
        self.assertRaises(catalog.NotMounted, catalog.load, "tv")

    def test_no_nas_set(self):
        with mock.patch.object(catalog.nas, "FILE", os.path.join(TMP, "none")), mock.patch.dict(os.environ):
            self.assertEqual(catalog.load("tv"), [])  # SHARE is enough
            del os.environ["SHARE"]
            self.assertRaises(catalog.NotSet, catalog.load, "tv")

    def test_only_video(self):
        put("movies/One/film.mkv")
        put("movies/One/film.srt")
        put("movies/One/Featurettes/making of.mkv")
        put("movies/Two/a.mkv")
        put("movies/Two/b.mkv")
        put("movies/None/readme.txt")
        one, none, two = [next(i for i in catalog.load("movies") if i.name == n) for n in ("One", "None", "Two")]
        self.assertEqual(catalog.only_video(one).path, "movies/One/film.mkv")
        self.assertIsNone(catalog.only_video(none))
        self.assertIsNone(catalog.only_video(two))

    def test_reading_leaves_the_share_alone(self):
        put("movies/Dune/Dune.mkv")
        put("movies/.mediashelf/index.json", b"{}")
        state = lambda: sorted((r, tuple(d), tuple(f), os.stat(r).st_mtime_ns) for r, d, f in os.walk(catalog.share()))
        before = state()
        for item in catalog.load("movies"):
            catalog.only_video(item)
        catalog.load("movies/Dune")
        self.assertEqual(state(), before)


class Order(unittest.TestCase):
    def setUp(self):
        def item(name, is_folder=True, size=0, modified=0, **meta):
            return catalog.Item("movies", name, is_folder, size, modified, meta)
        self.items = [item("Alien 10", modified=5), item("alien 3", modified=9), item("Éclair", modified=7),
                      item("z.mkv", False, 10, 8), item("a.mkv", False, 30, 1),
                      item("folder x", title="Dune", year="2021", genres=["Drama"], modified=1)]

    def order(self, **how):
        return names(catalog.arrange(self.items, **how))

    def test_sorts(self):
        self.assertEqual(self.order(), ["alien 3", "Alien 10", "folder x", "Éclair", "a.mkv", "z.mkv"])
        self.assertEqual(self.order(order=1), ["Éclair", "folder x", "Alien 10", "alien 3", "z.mkv", "a.mkv"])
        self.assertEqual(self.order(order=2), ["alien 3", "Éclair", "Alien 10", "folder x", "z.mkv", "a.mkv"])
        self.assertEqual(self.order(order=3), ["folder x", "Alien 10", "Éclair", "alien 3", "a.mkv", "z.mkv"])
        self.assertEqual(self.order(order=4)[-2:], ["a.mkv", "z.mkv"])
        self.assertEqual(self.order(order=5)[-2:], ["z.mkv", "a.mkv"])

    def test_search_and_genre(self):
        self.assertEqual(self.order(query=" DUNE "), ["folder x"])
        self.assertEqual(self.order(query="folder"), ["folder x"])
        self.assertEqual(self.order(genre="Drama"), ["folder x"])
        self.assertEqual(self.order(genre="Drama", query="alien"), [])
        self.assertEqual(catalog.genre_counts(self.items), [("Drama", 1)])

    def test_lengths(self):
        length = lambda full=False, **meta: catalog.Item("tv", "x", True, meta={"title": "x", **meta}).length(full)
        self.assertEqual([length(runtime=n) for n in (0, 45, 60, 132)], ["", "45m", "1h", "2h 12m"])
        self.assertEqual((length(**SHOW), length(True, **SHOW)), ("1 season", "1 season   ·   45m episodes"))
        self.assertEqual(length(True, seasons=3, runtime=0), "3 seasons")


class Command(unittest.TestCase):
    PATH = "/run/user/1000/gvfs/smb-share:server=nas,share=s/tv/50% Off #1 - It's.mkv"
    URI = "file:///run/user/1000/gvfs/smb-share:server=nas,share=s/tv/50%25%20Off%20%231%20-%20It's.mkv"

    def test_field_codes(self):
        for line, argv in (("/usr/bin/vlc --started-from-file %U", ["/usr/bin/vlc", "--started-from-file", self.URI]),
                           ("totem %F", ["totem", self.PATH]),
                           ("flatpak run x @@ %f @@", ["flatpak", "run", "x", "@@", self.PATH, "@@"]),
                           ('"/opt/my player/run" --at=50%% %i', ["/opt/my player/run", "--at=50%", self.PATH])):
            self.assertEqual(players.command(line, self.PATH), argv)

    def test_uri_is_the_mounted_file(self):
        self.assertEqual(catalog.Gio.File.new_for_uri(self.URI).get_path(), self.PATH)


if __name__ == "__main__":
    unittest.main()
