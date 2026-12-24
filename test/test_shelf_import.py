#!/usr/bin/env python3
"""Tests for tools/shelf_import.py: episode numbers, the checklist, --unsafe and --undo. Run: python3 test/test_shelf_import.py

Everything happens in a temporary folder with a fake share. TMDB, the cataloguing and the guest upload are
stubbed: the upload (prefill.sync) always goes to the NAS in share.conf, whatever SHARE says. A made-up
share.conf stands in for yours too."""
import contextlib, curses, io, json, os, re, shutil, sys, tempfile, time, unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="shelf-import-test-")
os.environ["SHARE"] = os.path.join(TMP, "share")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
import nas  # noqa: E402
nas.FILE = os.path.join(TMP, "share.conf")
with open(nas.FILE, "w") as conf:
    conf.write("host = nas.invalid\nshare = media\n")
import shelf_import as si  # noqa: E402

SPACE, ENTER = ord(" "), 10
real_match = si.match


def fake_match(names, tv, tmdb_id):
    title, year = si.prefill.parse(si.normalize(si.SXE.sub("", names[0])))
    return {"tmdb": sum(map(ord, title)), "type": "tv" if tv else "movie", "title": title, "year": year or "2001"}


def no_upload(*a, **k):
    raise AssertionError("a test reached the guest upload")


def tearDownModule():
    shutil.rmtree(TMP)
    shutil.rmtree(si.prefill.STAGE, ignore_errors=True)


class Import(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(dir=TMP)
        self.dl = os.path.join(self.home, "stuff", "dl")
        os.makedirs(self.dl)
        shutil.rmtree(si.SHARE, ignore_errors=True)
        for lib in ("movies", "tv"):
            os.makedirs(os.path.join(si.SHARE, lib))
        si.ROOTS.clear()
        si.size.cache_clear()
        self.catalogued = []
        self.publish = mock.Mock()
        for target, name, new in ((si.prefill, "publish_snapshot", self.publish),
                                  (si, "match", fake_match), (si, "season_titles", lambda *a: {}),
                                  (si, "build_sync", lambda: None), (si, "catalog", self.catalogued.extend),
                                  (si, "LOGS", os.path.join(self.home, "logs")), (si.prefill, "sync", no_upload),
                                  (si.prefill, "fetch", no_upload)):
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, HOME=self.home)
        p.start()
        self.addCleanup(p.stop)

    def put(self, rel, data=None):
        path = os.path.join(self.dl, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data or rel.encode() * 500)
        os.utime(path, (time.time() - 3600,) * 2)
        return path

    def run_main(self, *argv, tty=False, keys=None, answer=""):
        """main(argv)'s output. keys: pressed in the checklist, in a pretend terminal."""
        out = io.StringIO()
        out.isatty = lambda: tty

        def pick(planned, unsafe):
            self.state = si.Checklist(planned, unsafe)
            for k in keys:
                done = self.state.press(k)
                if done is not None:
                    return (sorted(self.state.on), self.state.unsafe) if done else None
            raise AssertionError("the keys never left the checklist")

        with contextlib.redirect_stdout(out), mock.patch.object(si, "pick", pick if tty else no_upload), \
                mock.patch.object(sys.stdin, "isatty", lambda: tty, create=True), \
                mock.patch("builtins.input", lambda prompt="": answer):
            si.main([os.path.join(self.dl, a) if not a.startswith("-") and not os.path.isabs(a) else a for a in argv])
        return out.getvalue()

    def test_publish_once_after_import(self):
        self.put("Alien.1979.mkv")
        self.put("Aliens.1986.mkv")
        self.run_main("--dry-run", "Alien.1979.mkv")
        self.publish.assert_not_called()
        self.run_main("--go", "Alien.1979.mkv", "Aliens.1986.mkv")
        self.assertEqual(len(self.catalogued), 2)
        self.publish.assert_called_once_with()

    def test_deferred_import(self):
        self.put("Alien.1979.mkv")
        self.run_main("--go", "--no-publish", "Alien.1979.mkv")
        self.assertTrue(self.catalogued)
        self.publish.assert_not_called()

    def test_publish_failure_preserves_download(self):
        source = self.put("Alien.1979.mkv")
        self.publish.side_effect = SystemExit("publication failed")
        with self.assertRaisesRegex(SystemExit, "publication failed"):
            self.run_main("--go", "--unsafe", "Alien.1979.mkv")
        self.assertTrue(os.path.exists(source))

    def test_prefill_batch(self):
        with mock.patch.object(si.prefill.subprocess, "run"), mock.patch.object(si.prefill, "sync") as sync, \
                mock.patch.object(si.prefill, "meta") as meta, mock.patch.object(si.prefill, "walk") as walk:
            si.prefill.main(["--meta"])
            self.assertEqual(meta.call_args_list, [mock.call("movies"), mock.call("tv")])
            self.publish.assert_called_once_with()
            self.publish.reset_mock()
            si.prefill.main(["tv/Show", "--no-publish"])
            walk.assert_called_once_with("tv", "Show")
            sync.side_effect = OSError("upload failed")
            with self.assertRaises(OSError):
                si.prefill.main(["movies"])
            self.publish.assert_not_called()

    def shared(self):
        return sorted(os.path.relpath(os.path.join(dp, f), si.SHARE) for dp, _, fn in os.walk(si.SHARE) for f in fn)

    def left(self):
        return sorted(os.path.relpath(os.path.join(dp, n), self.dl) for dp, dn, fn in os.walk(self.dl) for n in dn + fn)

    def log(self):
        logs = os.path.join(self.home, "logs")
        return os.path.join(logs, sorted(os.listdir(logs))[-1])

    ALIEN = "movies/Alien (1979) [1080p]/Alien (1979) [1080p].mkv"
    HEAT = "movies/Heat (1995) [720p]/Heat (1995) [720p].mkv"

    def two(self):
        self.put("Alien.1979.1080p.x264-GRP/Alien.1979.1080p.mkv")
        self.put("Alien.1979.1080p.x264-GRP/info.nfo")
        self.put("Heat.1995.720p/Heat.1995.720p.mkv")
        return "Alien.1979.1080p.x264-GRP", "Heat.1995.720p"

    # episode numbers

    def test_anime_names_with_only_a_number(self):
        for n in range(1, 13):
            self.put(f"Ramen Akaneko (2024)/Season 01/[SubsPlease] Ramen Akaneko - {n:02d} (1080p) [2D02F4BE].mkv")
        with mock.patch.object(si, "season_titles", lambda *a: {1: "First", 2: "Second"}):
            self.run_main("--go", "--tv", "Ramen Akaneko (2024)")
        folder = "tv/Ramen Akaneko (2024)/Season 01/Ramen Akaneko - "
        self.assertEqual(self.shared(), [folder + "S01E01 - First.mkv", folder + "S01E02 - Second.mkv"]
                         + [folder + f"S01E{n:02d}.mkv" for n in range(3, 13)])

    def test_the_season_of_a_numbered_episode(self):
        for stem, folders, want in (("[G] Show - 05 (1080p) [0DF11750]", ["Show"], (1, [5])),
                                    ("[G] Show - 05 (1080p)", ["Show", "Season 02"], (2, [5])),
                                    ("[G] Show - 05 (1080p)", ["Show S3"], (3, [5])),
                                    ("[G] Show S2 - 05v2 (1080p)", ["Show", "Season 01"], (2, [5])),
                                    ("[G]_Show_S2_-_05_[720p]", ["Show"], (2, [5])),
                                    ("Show - 03", ["Show", "Specials"], (0, [3])),
                                    ("Mob Psycho 100 - 03 (1080p)", ["x"], (1, [3])),
                                    ("86 - 05 - A Title", ["x"], (1, [5])),
                                    ("Show - 103", ["x"], (1, [103]))):
            self.assertEqual(si.numbered(stem, folders)[:2], want, stem)
        for stem in ("Show - 13.5 (1080p)", "Show - 1080p", "Show - 12 Monkeys", "Show - 01-02", "Show 05", "Show - 2024"):
            self.assertIsNone(si.numbered(stem, ["Show"]), stem)
        self.assertIsNone(si.numbered("Show - 01", ["Show", "Extras"]))
        stem = "[G] Show - 05v2 - A Title (1080p)"
        self.assertEqual(si.own_title(stem, si.numbered(stem, [])[2]), "A Title")

    def test_one_numbered_file_takes_the_season_of_the_folder_it_is_in(self):
        self.put("Show/Season 02/Show - 05 (1080p).mkv")
        with mock.patch.object(si, "match", lambda *a: {"tmdb": 1, "type": "tv", "title": "Show", "year": "2001"}):
            self.run_main("--go", "--tv", "Show/Season 02/Show - 05 (1080p).mkv")
        self.assertEqual(self.shared(), ["tv/Show (2001)/Season 02/Show - S02E05.mkv"])

    def test_a_number_alone_does_not_make_a_show(self):
        self.put("Alien - 05 (1979) [1080p]/Alien - 05 (1979) [1080p].mkv")
        self.run_main("--go", "Alien - 05 (1979) [1080p]")
        self.assertTrue(self.shared()[0].startswith("movies/"), self.shared())

    # the checklist

    def test_no_terminal_is_a_dry_run(self):
        out = self.run_main(*self.two())
        self.assertIn("dry run", out)
        self.assertEqual(self.shared(), [])

    def test_dry_run_in_a_terminal_never_asks(self):
        self.assertIn("dry run", self.run_main("--dry-run", "--unsafe", *self.two(), tty=True, keys=[]))
        self.assertEqual(self.shared(), [])

    def test_only_checked_titles_are_copied(self):
        before = self.left() if self.two() else None
        self.run_main(*self.two(), tty=True, keys=[SPACE, ENTER])
        self.assertEqual(self.shared(), [self.HEAT])
        self.assertEqual([p["folder"] for p in self.catalogued], ["Heat (1995) [720p]"])
        self.assertEqual(self.left(), before)

    def test_quit_copies_nothing(self):
        for key in (ord("q"), 27):
            self.assertIn("nothing copied", self.run_main(*self.two(), tty=True, keys=[key]))
        self.assertEqual(self.shared(), [])

    def test_enter_with_nothing_checked_stays(self):
        self.run_main(*self.two(), tty=True, keys=[ord("a"), ENTER, ord("a"), ENTER])
        self.assertEqual(self.shared(), [self.ALIEN, self.HEAT])

    def test_skipped_titles_come_last_and_cannot_be_checked(self):
        os.makedirs(os.path.join(self.dl, "Empty.2001"))
        self.run_main("Empty.2001", *self.two(), tty=True, keys=[curses.KEY_END, SPACE, curses.KEY_UP, SPACE, ENTER])
        self.assertEqual(self.state.rows, [1, 2, 0])
        self.assertEqual(self.shared(), [self.ALIEN])

    def test_second_download_of_a_title_can_be_chosen_instead(self):
        self.put("Alien.1979.1080p.A/a.mkv", b"first" * 99)
        self.put("Alien.1979.1080p.B/b.mkv", b"second" * 99)
        dirs = ("Alien.1979.1080p.A", "Alien.1979.1080p.B")
        self.run_main(*dirs, tty=True, keys=[SPACE, ord("j"), SPACE, ENTER])
        self.assertEqual(open(os.path.join(si.SHARE, self.ALIEN), "rb").read(), b"second" * 99)

    def test_go_takes_the_first_of_two_downloads_and_unsafe_keeps_the_second(self):
        self.put("Alien.1979.1080p.A/a.mkv", b"first" * 99)
        self.put("Alien.1979.1080p.B/b.mkv", b"second" * 99)
        self.run_main("--go", "--unsafe", "Alien.1979.1080p.A", "Alien.1979.1080p.B")
        self.assertEqual(self.left(), ["Alien.1979.1080p.B", "Alien.1979.1080p.B/b.mkv"])

    def test_doubtful_match_starts_unchecked(self):
        dirs = self.two()
        with mock.patch.object(si, "match", lambda names, *a: dict(fake_match(names, *a), **({"title": "Alien Unmasked"} if "Alien" in names[0] else {}))):
            self.run_main(*dirs, tty=True, keys=[ENTER])
            self.assertEqual(self.shared(), [self.HEAT])
            self.assertIn("check the match", self.run_main("--dry-run", *dirs))
            out = self.run_main("--go", "--unsafe", "Alien.1979.1080p.x264-GRP")
            self.assertIn("until you have checked the match", out)
            self.assertEqual(len(self.shared()), 2)
            self.assertIn("Alien.1979.1080p.x264-GRP/Alien.1979.1080p.mkv", self.left())

    def test_exact_title_beats_a_loose_match_unless_the_year_differs(self):
        tmdb = {"Batman The Dark Knight 2008": "Batman Unmasked", "The Dark Knight (2008)": "The Dark Knight", "Christmas 2024": "Christmas"}
        with mock.patch.object(si.prefill, "lookup", lambda tv, name: {"title": tmdb[name]} if name in tmdb else None):
            for names, title in ((["Batman.The.Dark.Knight.2008", "The Dark Knight (2008)"], "The Dark Knight"),
                                 (["Batman.The.Dark.Knight.2008", "Christmas 2024"], "Batman Unmasked"),
                                 (["Nothing.2008", "Christmas 2024"], "Christmas")):
                self.assertEqual(real_match(names, False, None)["title"], title)

    def test_draws_at_any_size(self):
        self.put("Show/Show.S01E01.mkv")
        self.put("千と千尋の神隠し 2001/千と千尋の神隠し 2001.mkv")
        planned = [x for d in (*self.two(), "Show", "千と千尋の神隠し 2001", "missing") for x in si.plans(os.path.join(self.dl, d), None, None)]
        state = si.Checklist(planned)
        for h, w in ((1, 1), (3, 10), (8, 40), (24, 80), (60, 200)):
            win = mock.Mock()
            win.getmaxyx.return_value = (h, w)
            with mock.patch.object(curses, "has_colors", lambda: False):
                for key in [curses.KEY_DOWN] * 5 + [ord("u")]:
                    state.draw(win)
                    state.press(key)
            for (y, x, text, _), _ in win.addstr.call_args_list:
                self.assertTrue(0 <= y < h and x + si.cells(text) < max(w, 2), (h, w, y, text))

    # --unsafe

    def test_unsafe_deletes_the_download_and_its_leftovers(self):
        dirs = self.two()
        self.put("Alien.1979.1080p.x264-GRP/Sample/alien-sample.mkv")
        self.put("Alien.1979.1080p.x264-GRP/Subs/2_English.srt")
        self.run_main("--unsafe", *dirs, tty=True, keys=[ord("j"), SPACE, ENTER], answer="y")
        self.assertEqual(self.shared(), [self.ALIEN, self.ALIEN[:-3] + "srt"])
        self.assertEqual(self.left(), ["Heat.1995.720p", "Heat.1995.720p/Heat.1995.720p.mkv"])

    def test_unsafe_can_be_switched_on_in_the_checklist_and_declined(self):
        dirs = self.two()
        before = self.left()
        out = self.run_main(*dirs, tty=True, keys=[ord("u"), ENTER], answer="")
        self.assertIn("nothing copied, nothing deleted", out)
        self.assertEqual((self.shared(), self.left()), ([], before))

    def test_unsafe_keeps_a_folder_with_anything_else_in_it(self):
        self.put("Alien.1979.1080p/Alien.1979.1080p.mkv")
        self.put("Alien.1979.1080p/notes.pdf")
        self.put("Alien.1979.1080p/info.nfo")
        out = self.run_main("--go", "--unsafe", "Alien.1979.1080p")
        self.assertIn("notes.pdf", out)
        self.assertEqual(self.left(), ["Alien.1979.1080p", "Alien.1979.1080p/info.nfo", "Alien.1979.1080p/notes.pdf"])

    def test_unsafe_leaves_the_unchecked_films_of_a_collection(self):
        self.put("Christmas/The Snowman (1982).mp4")
        self.put("Christmas/The Bear (1998).mp4")
        self.put("Christmas/cover.jpg")
        self.run_main("--unsafe", "Christmas", tty=True, keys=[SPACE, ENTER], answer="y")
        self.assertEqual(len(self.shared()), 1)
        self.assertEqual(len(self.left()), 3)  # the folder, its cover and the other film
        self.run_main("--go", "--unsafe", "Christmas/" + next(n for n in os.listdir(self.dl + "/Christmas") if n.endswith("mp4")))
        self.assertEqual(self.left(), ["Christmas", "Christmas/cover.jpg"])  # a file DIR: only that file

    def test_unsafe_keeps_episodes_it_did_not_copy(self):
        self.put("Show/Show.S01E01.mkv")
        self.put("Show/Show.S01E02.mkv")
        self.put("Show/interview.mkv")
        os.makedirs(os.path.join(si.SHARE, "tv/Show (2001)/Season 01"))
        open(os.path.join(si.SHARE, "tv/Show (2001)/Season 01/Show - S01E02.mkv"), "w").close()
        self.run_main("--go", "--unsafe", "Show")
        self.assertEqual(self.left(), ["Show", "Show/Show.S01E02.mkv", "Show/interview.mkv"])

    def test_unsafe_never_removes_a_folder_right_in_home(self):
        self.dl = os.path.join(self.home, "Downloads")
        self.put("Alien.1979.1080p.mkv")
        self.put("photo.jpg")
        self.run_main("--go", "--unsafe", self.dl)
        self.assertEqual(self.shared(), [self.ALIEN])
        self.assertEqual(self.left(), ["photo.jpg"])

    def test_unsafe_keeps_a_title_whose_copy_differs(self):
        dirs = self.two()
        before = self.left()
        copy = si.copy

        def bad_copy(src, dest, note):
            copy(src, dest, note)
            with open(os.path.join(si.SHARE, dest), "r+b") as f:  # same size, other bytes
                f.write(b"XX")

        with mock.patch.object(si, "copy", bad_copy):
            out = self.run_main("--go", "--unsafe", *dirs)
        self.assertIn("does not check out", out)
        self.assertEqual(self.left(), before)

    def test_unsafe_after_a_stopped_copy_deletes_only_finished_titles(self):
        dirs = self.two()
        copy = si.copy

        def full(src, dest, note):
            if "Heat" in dest:
                raise OSError("disk full")
            copy(src, dest, note)

        with mock.patch.object(si, "copy", full), self.assertRaises(SystemExit):
            self.run_main("--go", "--unsafe", *dirs)
        self.assertEqual(self.left(), ["Heat.1995.720p", "Heat.1995.720p/Heat.1995.720p.mkv"])

    def test_nothing_is_deleted_when_cataloguing_fails(self):
        dirs = self.two()
        before = self.left()
        with mock.patch.object(si, "catalog", mock.Mock(side_effect=OSError("NAS gone"))), self.assertRaises(OSError):
            self.run_main("--go", "--unsafe", *dirs)
        self.assertEqual(self.left(), before)

    # --undo

    def test_undo_removes_the_copies(self):
        self.run_main("--go", *self.two())
        self.run_main("--undo", self.log())
        self.assertEqual(self.shared(), [])
        self.assertEqual(os.listdir(os.path.join(si.SHARE, "movies")), [])

    def test_undo_keeps_the_only_copy(self):
        self.run_main("--go", "--unsafe", *self.two())
        self.assertEqual(self.left(), [])
        self.assertEqual(sum(json.loads(line)["op"] == "remove" and "dst" in json.loads(line) for line in open(self.log())), 2)
        self.assertIn("2 files kept", self.run_main("--undo", self.log()))
        self.assertEqual(self.shared(), [self.ALIEN, self.HEAT])

    def test_nothing_happens_before_a_nas_is_set(self):
        with mock.patch.object(nas, "FILE", os.path.join(self.home, "none")), self.assertRaises(SystemExit) as stop:
            self.run_main("--go", *self.two())
        self.assertIn("share.conf.example", str(stop.exception))
        self.assertEqual(self.shared(), [])

    def test_a_mistyped_flag_is_refused(self):
        for flag in ("--unsaf", "--undoo"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.run_main(flag, *self.two())


if __name__ == "__main__":
    unittest.main(warnings="ignore")
