#!/usr/bin/env python3
"""Tests for nas.py, which reads share.conf. Run: python3 test/test_nas.py"""
import os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import nas  # noqa: E402


class Conf(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.object(nas, "FILE", os.path.join(folder.name, "share.conf")),
                      mock.patch.dict(os.environ)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("SHARE", None)

    def conf(self, text):
        with open(nas.FILE, "w", encoding="utf-8") as f:
            f.write(text)

    def test_values(self):
        self.conf("# host = old.local\nhost=nas.local\n  share =  My Media \nother = 1\n\naddress = \n")
        self.assertEqual(nas.settings(), {"host": "nas.local", "share": "My Media", "address": ""})
        self.assertTrue(nas.is_set())
        self.assertEqual(nas.uri(), "smb://nas.local/My%20Media")

    def test_gnome_mount_folder(self):
        self.conf("host = NAS.local\nshare = My Media\n")
        mounts = f"/run/user/{os.getuid()}/gvfs/"
        self.assertEqual(nas.folder(), mounts + "smb-share:server=nas.local,share=my%20media")
        os.environ["SHARE"] = "/mnt/nas"
        self.assertEqual(nas.folder(), "/mnt/nas")

    def test_unset(self):
        self.assertFalse(nas.is_set())
        self.conf("host = nas.local\nshare =\n")
        self.assertFalse(nas.is_set())

    def test_the_example_is_valid(self):
        shutil.copy(os.path.join(ROOT, "share.conf.example"), nas.FILE)
        self.assertEqual(nas.settings(), {"host": "nas.local", "share": "media", "address": ""})


class Java(unittest.TestCase):
    def test_source_for_the_tv_app(self):
        with tempfile.TemporaryDirectory() as folder:
            script = shutil.copy(os.path.join(ROOT, "nas.py"), folder)
            run = lambda: subprocess.run([sys.executable, script], capture_output=True, text=True)
            self.assertNotEqual(run().returncode, 0)
            self.assertIn("share.conf.example", run().stderr)
            with open(os.path.join(folder, "share.conf"), "w") as f:
                f.write('host = nas.local\nshare = The "Good" Films\naddress = 192.0.2.7\n')
            java = run().stdout
            for line in ('HOST = "nas.local";', r'SHARE = "The \"Good\" Films";', 'ADDRESS = "192.0.2.7";'):
                self.assertIn("static final String " + line, java)


if __name__ == "__main__":
    unittest.main()
