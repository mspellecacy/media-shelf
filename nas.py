#!/usr/bin/env python3
"""Which NAS the movies and shows are on, as set in share.conf beside this file.

The scripts and the desktop app read it each time. The TV app has it compiled in: build.sh makes Nas.java from
what this prints."""
import json, os, re
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "share.conf")
UNSET = "No NAS is set yet: copy share.conf.example to share.conf and put yours in it."


def settings():
    """{"host", "share", "address"}, each "" when share.conf doesn't say."""
    found = {"host": "", "share": "", "address": ""}
    if os.path.exists(FILE):
        with open(FILE, encoding="utf-8") as f:
            for line in f:
                key, _, value = line.partition("=")
                if key.strip() in found:
                    found[key.strip()] = value.strip()
    return found


def is_set():
    found = settings()
    return bool(found["host"] and found["share"])


def uri():
    found = settings()
    return f"smb://{found['host']}/{quote(found['share'])}"


def folder():
    """The folder the share is mounted at: SHARE from the environment, else where GNOME mounts it."""
    if os.environ.get("SHARE"):
        return os.environ["SHARE"]
    # GNOME names the folder in lower case, with spaces and most punctuation percent-escaped.
    host, share = (re.sub(r"[^\w.~$&'()*+-]", lambda c: quote(c[0]), found.lower()) for found in (settings()["host"], settings()["share"]))
    return f"/run/user/{os.getuid()}/gvfs/smb-share:server={host},share={share}"


if __name__ == "__main__":
    if not is_set():
        raise SystemExit(UNSET)
    # JSON's quoting is also Java's.
    print("package local.mediashelf;\nfinal class Nas {")
    for key, value in settings().items():
        print(f"    static final String {key.upper()} = {json.dumps(value)};")
    print("}")
