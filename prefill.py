#!/usr/bin/env python3
"""Pre-fill Media Shelf previews on the share from a fast (wired) machine.

Writes LIB/.mediashelf/<folder>/<entry>.jpg and index.json "nothumb" markers exactly as the
app does, using ffmpeg, so the TV only downloads small JPEGs. Existing previews are kept;
previews and metadata for renamed or removed entries are deleted.
Media is read through the desktop mount (SHARE); results are staged locally and uploaded as GUEST
by tools/ShareSync.java, so the app (which also writes as guest) can update them later. Run
./build.sh once first (it downloads the SMB library). Close the app while this runs so the two
don't overwrite each other's index.json. Publishes one library snapshot after all uploads succeed.

  ./prefill.py                 # all of movies and tv
  ./prefill.py tv/Firefly      # one folder
  ./prefill.py --meta          # only TMDB metadata for top-level titles (no stills, no pruning)
  SHARE=/mnt/share ./prefill.py
"""
import argparse, json, os, re, subprocess, sys, tempfile, urllib.parse, urllib.request

import nas

SHARE = nas.folder()
VIDEO = re.compile(r".*\.(mkv|mp4|m4v|avi|mov|wmv|ts|m2ts|mts|webm|mpg|mpeg|vob|flv|3gp|ogm|ogv)$", re.I)
IMAGES = (".jpg", ".jpeg", ".png", ".webp")
HERE = os.path.dirname(os.path.abspath(__file__))
STAGE = tempfile.mkdtemp(prefix="mediashelf-")
CLASSPATH = f"{HERE}/.build/lib/*:{HERE}/.build/tools"


def staged(lib, rel, name=""):
    path = os.path.join(STAGE, lib, ".mediashelf", rel, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


# TMDB, mirroring Tmdb.java: top-level titles only, looked up once, key from tmdb.key.
KEY = open(f"{HERE}/tmdb.key").read().strip() if os.path.exists(f"{HERE}/tmdb.key") else ""
PAREN_YEAR = re.compile(r"^(.*?)\s*\(((?:19|20)\d\d)\)")
BARE_YEAR = re.compile(r"^(.+)\s+((?:19|20)\d\d)(?=\s|$)")
JUNK = re.compile(r"(?i)\s(s\d\d|season|complete|\d{3,4}p|blu-?ray|brrip|bdrip|web-?dl|webrip|hdtv|dvdrip|tvrip|x26[45]|h\.?26[45]|hevc)\b.*$")


def parse(name):
    s = re.sub(r"\[[^\]]*\]", " ", name)
    if " " not in s:
        s = s.replace(".", " ").replace("_", " ")
    s = JUNK.sub("", " " + s, count=1).strip()
    m = PAREN_YEAR.match(s)
    if not (m and m.group(1).strip()):
        m = BARE_YEAR.match(s)
    year = None
    if m:
        s, year = m.group(1), m.group(2)
    return re.sub(r"\s+", " ", re.sub(r"[\s.\-_(]+$", "", s)).strip(), year


def fetch(url):
    headers = {"User-Agent": "MediaShelf/1.0", "Accept": "application/json"}
    if url.startswith("https://api.") and KEY.startswith("eyJ"):
        headers["Authorization"] = "Bearer " + KEY
    elif url.startswith("https://api."):
        url += "&api_key=" + KEY
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
        return r.read()


def search(tv, query, year):
    if not query:
        return None
    q = urllib.parse.urlencode({"include_adult": "false", "query": query, **({("first_air_date_year" if tv else "year"): year} if year else {})})
    results = json.loads(fetch(f"https://api.themoviedb.org/3/search/{'tv' if tv else 'movie'}?{q}")).get("results") or []
    if not results:
        return None
    # TMDB's year filter also matches re-releases (The Thing 1982 for "The Thing (2011)"). When the top
    # result was first released over a year from the asked year, take the first result with the same title
    # released within a year of it, if any. Festival-year names (The Witch 2015, listed 2016) keep the top
    # result. Same as Tmdb.search.
    same = lambda r: re.sub(r"[^a-z0-9]", "", (r.get("name" if tv else "title") or "").lower()) == re.sub(r"[^a-z0-9]", "", query.lower())
    off = lambda r: abs(int((r.get("first_air_date" if tv else "release_date") or "0")[:4] or 0) - int(year))
    hit = results[0]
    if year and off(hit) > 1:
        hit = next((r for r in results if same(r) and off(r) <= 1), hit)
    date = hit.get("first_air_date" if tv else "release_date") or ""
    return {"tmdb": hit["id"], "type": "tv" if tv else "movie", "title": hit.get("name" if tv else "title") or "",
            "year": date[:4], "overview": hit.get("overview") or "", "rating": hit.get("vote_average") or 0,
            "poster": hit.get("poster_path") or "", "backdrop": hit.get("backdrop_path") or ""}


def details(tv, tmdb):
    """Genre names and runtime in minutes (per episode for a show, which also gets seasons), as Tmdb.details.
    Zero or [] where TMDB has nothing, so the entry isn't asked again."""
    d = json.loads(fetch(f"https://api.themoviedb.org/3/{'tv' if tv else 'movie'}/{tmdb}?language=en-US"))
    m = {"genres": [g["name"] for g in d.get("genres") or [] if g.get("name")]}
    if tv:
        m["runtime"] = (d.get("episode_run_time") or [0])[0] or 0
        m["seasons"] = d.get("number_of_seasons") or 0
    else:
        m["runtime"] = d.get("runtime") or 0
    return m


def lookup(tv, name):
    title, year = parse(name)
    found = search(tv, title, year)
    if not found and " - " in title:  # "RiffTrax - 300 (2006)": the part after the dash, with its year
        found = search(tv, title.split(" - ", 1)[1], year)
    if not found and year:
        found = search(tv, title, None)
    if found:
        found.update(details(tv, found["tmdb"]))
    return found


def enrich(lib, name, is_dir, cover, index, have, found=None):
    """Returns True when the entry's metadata changed. found: a match already made (tools/shelf_import.py)."""
    entry = index.setdefault(name, {})
    if KEY and entry.get("tmdb") and "genres" not in entry:  # matched before genres and runtime were kept
        try:
            entry.update(details(lib == "tv", entry["tmdb"]))
        except Exception as e:
            print(f"tmdb-error {lib}/{name}: {e}", flush=True)
            return False
        print(f"tmdb-details {lib}/{name}: {entry['runtime']} min, {', '.join(entry['genres']) or 'no genres'}", flush=True)
        return True
    if not found and (not KEY or "tmdb" in entry):
        return False
    try:
        match = found or lookup(lib == "tv", name if is_dir else stem(name))
    except Exception as e:  # network trouble: try again next run
        print(f"tmdb-error {lib}/{name}: {e}", flush=True)
        return False
    if not match:
        entry["tmdb"] = 0
        print(f"tmdb-miss {lib}/{name}", flush=True)
        return True
    entry.update(match)
    entry.pop("nothumb", None)
    if match["poster"]:
        with open(staged(lib, "", name + ".poster.jpg"), "wb") as f:
            f.write(fetch("https://image.tmdb.org/t/p/w342" + match["poster"]))
    if match["backdrop"] and not cover:
        raw = staged(lib, "", name + ".backdrop.tmp")
        with open(raw, "wb") as f:
            f.write(fetch("https://image.tmdb.org/t/p/w780" + match["backdrop"]))
        if thumb(raw, staged(lib, "", name + ".jpg"), True):
            have.add(name + ".jpg")
        os.remove(raw)
    print(f"tmdb {lib}/{name} -> {match['title']} ({match['year']})", flush=True)
    return True


def sync():
    to = nas.settings()
    subprocess.run(["java", "-cp", CLASSPATH, "ShareSync", STAGE, to["address"] or to["host"], to["share"]], check=True)


def publish_snapshot():
    """Use the desktop interpreter for Gio even when the importer runs in a venv."""
    print("Publishing library snapshot ...", flush=True)
    try:
        subprocess.run(["/usr/bin/python3", f"{HERE}/desktop/publish.py"], check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cataloguing finished but publication failed ({error}). Retry with /usr/bin/python3 {HERE}/desktop/publish.py")


def art(names, *stems):
    lower = {n.lower(): n for n in names}
    for s in stems:
        for e in IMAGES:
            if (s + e).lower() in lower:
                return lower[(s + e).lower()]


def stem(name):
    dot = name.rfind(".")
    return name[:dot] if dot > 0 else name


def thumb(src, out, image):
    seek = []
    if not image:
        try:
            probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
                                   capture_output=True, text=True, timeout=120).stdout.strip()
            duration = float(probe or 0)
        except (ValueError, subprocess.TimeoutExpired):
            duration = 0
        seek = ["-ss", str(min(300, duration / 8))] if duration > 0 else []
    cmd = ["ffmpeg", "-v", "error", "-y", *seek, "-i", src, "-frames:v", "1",
           "-vf", "scale='min(480,iw)':-2", "-q:v", "4", "-f", "image2", out]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=300).returncode == 0 and os.path.getsize(out) > 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def folder_source(path, levels=1):
    names = sorted((n for n in os.listdir(path) if not n.startswith(".")), key=str.lower)
    title = os.path.basename(path)
    videos = [n for n in names if VIDEO.match(n) and os.path.isfile(os.path.join(path, n))]
    found = art(names, "poster", "folder", "cover", title, title + "-poster", "fanart")
    if not found and videos:
        found = art(names, stem(videos[0]) + "-thumb", stem(videos[0]) + "-poster", stem(videos[0]))
    if found:
        return os.path.join(path, found), True
    if videos:
        return os.path.join(path, videos[0]), False
    dirs = [n for n in names if os.path.isdir(os.path.join(path, n))]
    return folder_source(os.path.join(path, dirs[0]), levels - 1) if dirs and levels > 0 else (None, False)


def meta(lib):
    """--meta: TMDB lookups and details for top-level titles only: LIB/.mediashelf/index.json (plus a poster and
    backdrop for a title not matched before). No stills, no pruning, no subfolders."""
    path = os.path.join(SHARE, lib)
    cache = os.path.join(path, ".mediashelf")
    index_path = os.path.join(cache, "index.json")
    index = json.load(open(index_path)) if os.path.exists(index_path) else {}
    have = set(os.listdir(cache)) if os.path.isdir(cache) else set()
    names = [n for n in os.listdir(path) if not n.startswith(".")]
    changed = False
    for name in sorted(names, key=str.lower):
        is_dir = os.path.isdir(os.path.join(path, name))
        if is_dir or VIDEO.match(name):
            base = name if is_dir else stem(name)
            changed |= enrich(lib, name, is_dir, art(names, base + "-thumb", base + "-poster", base), index, have)
    if changed:
        with open(staged(lib, "", "index.json"), "w") as f:
            json.dump(index, f, indent=1)


def walk(lib, rel=""):
    path = os.path.join(SHARE, lib, rel)
    cache = os.path.join(SHARE, lib, ".mediashelf", rel)
    names = [n for n in os.listdir(path) if not n.startswith(".")]
    index_path = os.path.join(cache, "index.json")
    index = json.load(open(index_path)) if os.path.exists(index_path) else {}
    have = set(os.listdir(cache)) if os.path.isdir(cache) else set()
    changed = False
    # Drop what belongs to entries that were renamed or removed (only inside .mediashelf).
    for f in have - {"index.json"}:
        if os.path.isdir(os.path.join(cache, f)):
            source = f
        else:
            source = f[:-11] if f.endswith(".poster.jpg") else f[:-4] if f.endswith(".jpg") else None
        if source is not None and source not in names:
            open(staged(lib, rel, f + ".__delete__"), "w").close()
            print("prune " + os.path.join(lib, ".mediashelf", rel, f), flush=True)
    for gone in [k for k in index if k not in names]:
        del index[gone]
        changed = True
    for name in sorted(names, key=str.lower):
        full = os.path.join(path, name)
        is_dir = os.path.isdir(full)
        if not is_dir and not VIDEO.match(name):
            continue
        if is_dir:
            walk(lib, os.path.join(rel, name))
        base = name if is_dir else stem(name)
        cover = art(names, base + "-thumb", base + "-poster", base)
        if not rel:
            changed |= enrich(lib, name, is_dir, cover, index, have)
        if name + ".jpg" in have or index.get(name, {}).get("nothumb"):
            continue
        src, image = (os.path.join(path, cover), True) if cover else folder_source(full) if is_dir else (full, False)
        out = staged(lib, rel, name + ".jpg")
        ok = bool(src) and thumb(src, out, image)
        print(("ok   " if ok else "none ") + os.path.join(lib, rel, name), flush=True)
        if not ok:
            if os.path.exists(out):
                os.remove(out)
            index.setdefault(name, {})["nothumb"] = True
            changed = True
    if changed:
        with open(staged(lib, rel, "index.json"), "w") as f:
            json.dump(index, f, indent=1)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument("--meta", action="store_true", help="only update top-level metadata")
    parser.add_argument("--no-publish", action="store_true", help="defer publishing the library snapshot")
    parser.add_argument("targets", nargs="*", metavar="FOLDER")
    args = parser.parse_intermixed_args(argv)
    if not nas.is_set():
        sys.exit(nas.UNSET)
    os.makedirs(f"{HERE}/.build/tools", exist_ok=True)
    subprocess.run(["javac", "-nowarn", "-cp", f"{HERE}/.build/lib/*", "-d", f"{HERE}/.build/tools",
                    f"{HERE}/tools/ShareSync.java"], check=True)
    try:
        for target in args.targets or ["movies", "tv"]:
            lib, _, rel = target.strip("/").partition("/")
            meta(lib) if args.meta else walk(lib, rel)
            sync()  # upload per library so a long run lands in stages
    finally:
        sync()
    if not args.no_publish:
        publish_snapshot()


if __name__ == "__main__":
    main(sys.argv[1:])
