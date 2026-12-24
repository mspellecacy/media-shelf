#!/usr/bin/env python3
"""Imports downloaded movies and shows into the share's movies/ and tv/ for Media Shelf.

Each DIR (a download folder, or a single video file) becomes one title, unless it is a collection: a folder
whose videos name different films, each with its year ("The Snowman (1982).mp4", "The Bear (1998).mp4"),
becomes one movie per film, and videos there without a year are left out and listed. Videos with SxxEyy in
the name make it a show, anything else a movie; with --tv, "Show - 05" will do for an episode, in the season
its name ("Show S2 - 05") or folder ("Season 02") gives, else season 1. The title and year come from TMDB, so
a file name like "Night.of.the.Living.Dead.1968.1080p.mkv" becomes

  movies/Night of the Living Dead (1968) [1080p]/Night of the Living Dead (1968) [1080p].mkv
  tv/Show (Year)/Season 01/Show - S01E02 - Episode Title.mkv   (merged into the show's folder if you have it)

Subtitles follow their video. Other videos in a movie folder go to Featurettes/, and samples, .txt, .nfo
and images stay behind. Files are COPIED: the downloads stay where they are unless you ask for --unsafe.
Nothing is overwritten. A folder still downloading, an episode or movie already on the share, and an episode
with no number are skipped and listed. Then the new titles are catalogued as prefill.py would: TMDB entry,
poster and preview in the library's .mediashelf/index.json, plus previews for the files inside, uploaded as
GUEST. A successful batch publishes one library snapshot unless you pass --no-publish.

  ./tools/shelf_import.py ~/Downloads/Some.Movie.2023.1080p.WEB ...   # a checklist of the titles; Enter copies
  ./tools/shelf_import.py --unsafe DIR ...                             # ... then delete the downloads copied
  ./tools/shelf_import.py --dry-run DIR ...                            # only print what would happen
  ./tools/shelf_import.py --go DIR ...                                 # copy everything without asking
  ./tools/shelf_import.py --tv DIR / --movie DIR                       # force the kind
  ./tools/shelf_import.py --tmdb 12345 --movie DIR                     # force the match (one DIR, kept as one title)
  ./tools/shelf_import.py --undo imports/log-...jsonl                  # delete what that run copied

Outside a terminal (piped, cron) it is a dry run unless you say --go.

--unsafe (or u in the checklist) deletes the copied files from the downloads after everything is copied and
catalogued, and only for a title whose every copy reads back from the share byte for byte the same. A folder
then left with nothing but samples, .txt, .nfo, images and such goes too; one with anything else in it stays,
and is listed. The checklist asks once more before that; --go --unsafe does not, but keeps the download of
a title whose TMDB match looks doubtful. It can't be undone: --undo keeps the share's copy of any file whose
download is gone, however it went.

Each copying run appends its steps to imports/log-<time>.jsonl. Close Media Shelf while it catalogs, as for
prefill.py. Run ./build.sh once first (for the guest upload).
"""
import argparse, curses, functools, json, locale, os, re, subprocess, sys, time, unicodedata, urllib.error

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import nas  # noqa: E402
from episodes import SXE, code, sxe  # noqa: E402
import prefill  # noqa: E402  (TMDB lookup, previews and the guest upload, shared with prefill.py)

SHARE = prefill.SHARE
LOGS = os.path.join(HERE, "imports")
SUBTITLE = re.compile(r"\.(srt|ass|ssa|sub|idx|vtt|sup)$", re.I)
DASHED = re.compile(r"(?i)\s-\s+(?:(?:episode|ep|e)[ .]?)?(\d{1,3})(?:v\d)?(?=\s*(?:$|[\[(]|-\s))")
SEASON = re.compile(r"(?i)(?<![a-z0-9])(?:season[ ._-]*|s)(\d{1,2})(?![a-z0-9])")
SAMPLE = re.compile(r"(?i)(^|[.\-_ ])sample$")
# What --unsafe may delete along with the files it copied, when nothing else is left in the folder (samples too).
LEFTOVER = re.compile(r"(?i)\.(nfo|txt|jpe?g|png|gif|webp|sfv|md5|srr|url)$|^RARBG_DO_NOT_MIRROR\.exe$")
SITE = re.compile(r"(?i)^\s*(?:www\.)?[\w-]+\.(?:org|com|net|to|mx|se|cc|me|info|xyz)\s+-\s+")
BONUS = re.compile(r"(?i)^sample\b|\b(sample|trailer|featurette)s?$|\b(making of|behind the scenes|deleted scenes)\b")
BONUS_DIR = re.compile(r"(?i)^(featurettes?|extras?|bonus.*|behind the scenes|deleted scenes|trailers?)$")
PART = re.compile(r"(?i)\b(?:cd|dis[ck]|part|pt)[ ._-]?\d+\b")
MINI = re.compile(r"(?i)\((?:tv\s+)?(?:mini[- ]?)?series\s+((?:19|20)\d\d)\)")
RES = [(re.compile(r"(?i)(?<![a-z0-9])(?:2160p|4k|uhd)(?![a-z0-9])"), "2160p"),
       (re.compile(r"(?i)(?<![0-9])1080p"), "1080p"), (re.compile(r"(?i)(?<![0-9])720p"), "720p"),
       (re.compile(r"(?i)(?<![0-9])576p"), "576p"), (re.compile(r"(?i)(?<![0-9])480p"), "480p")]
EDITIONS = [(r"director'?s[ ._-]?cut", "Director's Cut"), (r"extended", "Extended"), (r"unrated", "Unrated"),
            (r"remastered", "Remastered"), (r"special[ ._-]edition", "Special Edition"), (r"final[ ._-]cut", "Final Cut"),
            (r"theatrical", "Theatrical"), (r"imax", "IMAX"), (r"criterion", "Criterion")]
JUNK = re.compile(r"(?i)\b(\d{3,4}p|4k|uhd|hdr\d*|web(-?dl|rip)?|blu-?ray|bdrip|brrip|dvdrip|hdtv|x26[45]|h\.?26[45]"
                  r"|hevc|avc|aac\d?|ac3|ddp?\d|dts|10bit|repack|proper|internal|amzn|nf|hulu|dsnp|atvp|hmax)\b")


def clean(name):
    """Safe on SMB and in every player: no : ? * " < > | / \\, no trailing dot or space."""
    name = name.replace(": ", " - ").replace(":", "-").replace("/", "-").replace("\\", "-")
    name = re.sub(r'[?*"<>|]', "", name)
    return re.sub(r"\s+", " ", name).strip().rstrip(". ")


def normalize(name):
    """A release name made readable for prefill.parse: no [tags], site prefix or "(TV Mini Series 1997)"."""
    s = SITE.sub("", re.sub(r"\[[^\]]*\]", " ", name)).strip()
    s = MINI.sub(r"(\1)", s)
    return s.replace(".", " ").replace("_", " ") if " " not in s else s


def numbered(stem, folders):
    """sxe() for a file known to be a show's, with only an episode number ("[Group] Show - 05 (1080p)", the usual
    anime naming). The season is what its name ("Show S2 - 05") or else the nearest of its folders says, or 1."""
    m = DASHED.search(stem.replace("_", " "))
    if not m or any(BONUS_DIR.match(d) for d in folders):
        return None
    season = 1
    for name in [stem[:m.start()], *reversed(folders)]:
        s = SEASON.search(name)
        if s or name.lower() == "specials":
            season = int(s.group(1)) if s else 0
            break
    return season, [int(m.group(1))], m.end()


def own_title(stem, end):
    """The episode title a file name carries after its number, if any."""
    rest = stem[end:]
    if rest.count(".") > rest.count(" "):
        rest = rest.replace(".", " ")
    rest = re.sub(r"[\[(].*$", "", rest.replace("_", " "))
    j = JUNK.search(rest)
    rest = (rest[:j.start()] if j else rest).strip(" -.")
    return rest if len(re.findall(r"[A-Za-z]", rest)) >= 2 else ""


def size_mb(n):
    return f"{n / 1048576:,.0f} MB"


@functools.cache
def size(path):
    """A download's size for display, as it was when first asked."""
    return os.path.getsize(path)


def unfinished(path):
    """Why a download looks unfinished, or None. Sparse files (blocks not yet written) are the tell."""
    st = os.stat(path)
    if re.search(r"\.(!qb|part|crdownload|aria2)$", path, re.I):
        return "partial-download name"
    if time.time() - st.st_mtime < 120:
        return "written to in the last 2 minutes"
    if st.st_blocks and st.st_blocks * 512 < st.st_size * 0.98:
        return f"{size_mb(st.st_blocks * 512)} of {size_mb(st.st_size)} on disk"
    return None


def resolution(names, video):
    for name in names:
        for pattern, label in RES:
            if pattern.search(name):
                return label
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                              "-of", "csv=p=0", video], capture_output=True, text=True, timeout=60).stdout.strip()
        w, h = (int(x) for x in out.split(",")[:2])
    except (ValueError, subprocess.TimeoutExpired):
        return ""
    # Either side will do: widescreen films are cropped in height (1920x800), 4:3 ones in width (1440x1080).
    return ("2160p" if w >= 3000 or h >= 2000 else "1080p" if w >= 1700 or h >= 1000 else
            "720p" if w >= 1100 or h >= 700 else "576p" if h >= 560 else "480p")


def listing(path):
    """A share folder's names, lower-cased (the share is case-insensitive) -> as listed; empty if it isn't there."""
    try:
        return {n.lower(): n for n in os.listdir(path) if not n.startswith(".")}
    except FileNotFoundError:
        return {}


ROOTS = {}  # lib -> its root .mediashelf/index.json, read once (catalog() reads it again after copying)


def root_index(lib):
    if lib not in ROOTS:
        p = os.path.join(SHARE, lib, ".mediashelf", "index.json")
        ROOTS[lib] = json.load(open(p)) if os.path.exists(p) else {}
    return ROOTS[lib]


def season_titles(show, season, cache={}):
    if (show, season) not in cache:
        try:
            d = json.loads(prefill.fetch(f"https://api.themoviedb.org/3/tv/{show}/season/{season}?language=en-US"))
        except urllib.error.HTTPError:
            d = {}
        cache[show, season] = {e["episode_number"]: e.get("name") or "" for e in d.get("episodes") or []}
    return cache[show, season]


def gather(src):
    """(videos, subtitles) under src as paths relative to it, samples left out. A file src is its own video."""
    if os.path.isfile(src):
        return ([""] if prefill.VIDEO.match(src) else []), []
    videos, subs = [], []
    for dp, dn, fn in os.walk(src):
        dn[:] = sorted(d for d in dn if d.lower() not in ("sample", "samples") and not d.startswith("."))
        for f in sorted(fn):
            rel = os.path.relpath(os.path.join(dp, f), src)
            if prefill.VIDEO.match(f) and not SAMPLE.search(prefill.stem(f)):
                videos.append(rel)
            elif SUBTITLE.search(f):
                subs.append(rel)
    return videos, subs


def match(names, tv, tmdb_id):
    if tmdb_id:
        d = json.loads(prefill.fetch(f"https://api.themoviedb.org/3/{'tv' if tv else 'movie'}/{tmdb_id}?language=en-US"))
        date = d.get("first_air_date" if tv else "release_date") or ""
        found = {"tmdb": d["id"], "type": "tv" if tv else "movie", "title": d.get("name" if tv else "title") or "",
                 "year": date[:4], "overview": d.get("overview") or "", "rating": d.get("vote_average") or 0,
                 "poster": d.get("poster_path") or "", "backdrop": d.get("backdrop_path") or ""}
        found.update(prefill.details(tv, d["id"]))
        return found
    first = None
    for name in names:
        # A later name counts over a loose match on the first only when TMDB has exactly that title: the file
        # "Batman.The.Dark.Knight.2008" finds a documentary, its folder "The Dark Knight (2008)" the film. Its year
        # has to agree too, as the folder may be about something else ("Christmas 2024").
        if first and asked_year(name) != asked_year(names[0]):
            continue
        found = prefill.lookup(tv, normalize(name))
        if found and same_title(found, [name]):
            return found
        first = first or found
    return first


def asked_year(name):
    return prefill.parse(normalize(name))[1]


def same_title(found, names):
    """Whether one of the names has the title TMDB gave, punctuation and case aside."""
    plain = lambda t: re.sub(r"[\W_]+", "", t.lower())
    return plain(found["title"]) in [plain(prefill.parse(normalize(n))[0]) for n in names]


def film(rel):
    """Which film a video in a folder says it is, as (title, year) to compare: from its own name, else its
    subfolder's. None without a year, or for bonus material."""
    dirs = rel.split(os.sep)[:-1]
    if any(BONUS_DIR.match(d) for d in dirs):
        return None
    for name in [prefill.stem(os.path.basename(rel)), *reversed(dirs)]:
        title, year = prefill.parse(normalize(name))
        if BONUS.search(title):
            return None
        if year and title:
            return re.sub(r"[\W_]+", "", PART.sub("", title).lower()), year
    return None


def plans(src, kind, tmdb_id):
    """[(path to show, plan)] for one DIR: one title, or one per film when its videos name different films.
    The folder's own name says nothing useful then ("Christmas Movies"), so only the files' names are used."""
    src = os.path.abspath(os.path.expanduser(src.rstrip("/")))
    videos, subs = gather(src) if os.path.isdir(src) else ([], [])
    films = {}
    for v in videos:
        films.setdefault(film(v), []).append(v)
    rest = films.pop(None, [])
    shows = kind == "tv" or (kind is None and any(sxe(prefill.stem(os.path.basename(v))) for v in videos))
    if tmdb_id or shows or len(films) < 2:
        return [(src, plan(src, kind, tmdb_id))]
    subs_of = {key: [] for key in films}
    for s in subs:
        # The video it is named after ("Aliens.en.srt" is Aliens', not Alien's), else the film it shares a subfolder with.
        named = [(len(prefill.stem(os.path.basename(v))), key) for key, vs in films.items() for v in vs
                 if os.path.basename(s).startswith(prefill.stem(os.path.basename(v)))]
        near = {key for key, vs in films.items() for v in vs if os.path.dirname(v) and s.startswith(os.path.dirname(v) + os.sep)}
        if named:
            subs_of[max(named)[1]].append(s)
        elif len(near) == 1:
            subs_of[near.pop()].append(s)
        else:
            rest.append(s)
    out = []
    for key, vs in films.items():
        label = os.path.join(src, max(vs, key=lambda v: os.path.getsize(os.path.join(src, v))))
        out.append((label, plan(src, "movie", None, (vs, subs_of[key]))))
    if rest:
        out.append((src, {"skip": "a collection, and these don't say which film they are (title and year): " + ", ".join(rest)}))
    return out


def plan(src, kind, tmdb_id, files=None):
    """One title's plan: {"root": DIR, "lib", "folder", "match", "copies": [(src, share path)], "notes": [...],
    "doubt": whether TMDB's title isn't the download's} or {"skip": why}. files: the (videos, subtitles) of one
    film in a collection, instead of everything under src."""
    src = os.path.abspath(os.path.expanduser(src.rstrip("/")))
    base = os.path.basename(src)
    if not os.path.exists(src):
        return {"skip": "not found"}
    videos, subs = files or gather(src)
    if not videos:
        return {"skip": "no videos"}
    full = lambda rel: os.path.join(src, rel) if rel else src
    for v in videos:
        why = unfinished(full(v))
        if why:
            return {"skip": f"still downloading? {v or base}: {why}"}
    sizes = {v: os.path.getsize(full(v)) for v in videos}
    episodes = {v: sxe(prefill.stem(os.path.basename(v) or base)) for v in videos}
    tv = kind == "tv" or (kind is None and any(episodes.values()))
    if tv:  # only now: in a movie's name, "- 05" needn't be an episode
        top = os.path.basename(src if os.path.isdir(src) else os.path.dirname(src))
        for v in videos:
            episodes[v] = episodes[v] or numbered(prefill.stem(os.path.basename(v) or base), [top, *v.split(os.sep)[:-1]])
    main = max(videos, key=sizes.get)
    if files:  # the collection's name isn't this film's; a subfolder's may be
        base = next((d for d in reversed(main.split(os.sep)[:-1]) if asked_year(d)), "")
    own = prefill.stem(os.path.basename(main) or base)
    names = [n for n in (base, own) if n]
    if not tv and asked_year(own):  # the file names its film; the folder may not ("Christmas Movies", "Christmas 2024")
        names.reverse()
    found = match(names, tv, tmdb_id)
    if files and found and abs(int(found["year"] or 0) - int(asked_year(names[0]) or 0)) > 1:
        found = None  # a same-ish title from another year: a bonus video, or a film TMDB doesn't have
    if not found:
        return {"skip": f"no TMDB {'show' if tv else 'movie'} found; rerun with --tmdb ID --{'tv' if tv else 'movie'}"}
    title, year = clean(found["title"]), found["year"]
    copies, notes = [], []
    doubt = not tmdb_id and not same_title(found, names)
    if doubt:
        notes.append(f'check the match: the download is called "{prefill.parse(normalize(names[0]))[0]}" (--tmdb ID sets another)')

    def add(rel, dest, have):
        if os.path.basename(dest).lower() in have or any(d.lower() == dest.lower() for _, d in copies):
            notes.append(f"already there, skipped: {dest}")
        else:
            copies.append((full(rel), dest))

    def subs_for(video, new_stem, folder, have, rest=False):
        """Subtitles named after video keep their tail ("Movie.en.srt" -> NEW.en.srt); with rest, a lone
        movie also takes the others ("Subs/2_English.srt" -> NEW.2_English.srt)."""
        v = prefill.stem(os.path.basename(video or base))
        mine = [s for s in subs if prefill.stem(os.path.basename(s)).startswith(v)]
        if not mine and rest:
            mine = list(subs)
        for s in mine:
            sstem, ext = os.path.splitext(os.path.basename(s))
            tag = sstem[len(v):].strip(" ._-") if sstem.startswith(v) else sstem if len(mine) > 1 else ""
            add(s, f"{folder}/{new_stem}{'.' + tag if tag else ''}{ext.lower()}", have)

    if tv:
        index = root_index("tv")
        folder = next((n for n, e in index.items() if e.get("tmdb") == found["tmdb"] and os.path.isdir(os.path.join(SHARE, "tv", n))), None)
        notes.append(f"into your existing tv/{folder}" if folder else "new show")
        folder = folder or clean(f"{found['title']} ({year})" if year else found["title"])
        for v in videos:
            ep = episodes[v]
            if not ep:
                notes.append(f"no episode number, left out: {v}")
                continue
            season, eps, end = ep
            known = season_titles(found["tmdb"], season)
            titles = [t for t in dict.fromkeys(known.get(e, "") for e in eps) if t]
            if any(e not in known for e in eps):
                notes.append(f"{code(season, eps)} is not on TMDB; named from the file: {os.path.basename(v)}")
            name = clean(" & ".join(titles))[:120] or own_title(prefill.stem(os.path.basename(v)), end)
            new_stem = f"{title} - {code(season, eps)}" + (f" - {clean(name)}" if name else "")
            sdir = f"tv/{folder}/" + ("Specials" if season == 0 else f"Season {season:02d}")
            have = listing(os.path.join(SHARE, sdir))
            taken = next((n for n in have.values() if prefill.VIDEO.match(n) and (x := sxe(prefill.stem(n)))
                          and x[0] == season and set(x[1]) & set(eps)), None)
            if taken:
                notes.append(f"{code(season, eps)} already there, skipped: {sdir}/{taken}")
                continue
            add(v, f"{sdir}/{new_stem}{os.path.splitext(v or base)[1].lower()}", have)
            subs_for(v, new_stem, sdir, have)
        return {"root": src, "lib": "tv", "folder": folder, "match": found, "copies": copies, "notes": notes, "doubt": doubt}

    names = [base, os.path.basename(main)]
    res = resolution(names, full(main))
    editions = list(dict.fromkeys(label for pattern, label in EDITIONS for n in names if re.search(pattern, n, re.I)))
    name = clean(f"{found['title']} ({year})" if year else found["title"]) + (f" [{res}]" if res else "") + "".join(f" [{e}]" for e in editions)
    index = root_index("movies")
    others = sorted(n for n, e in index.items() if e.get("tmdb") == found["tmdb"] and os.path.isdir(os.path.join(SHARE, "movies", n)))
    if others:
        notes.append("you also have: " + ", ".join(others))
    folder = f"movies/{name}"
    have = listing(os.path.join(SHARE, folder))  # usually empty; after a stopped run, what already landed
    if have:
        notes.append(f"{folder} exists; only files not in it are copied")
    parts = sorted(v for v in videos if sizes[v] >= 0.4 * sizes[main])
    for i, v in enumerate(parts, 1):
        new_stem = name + (f" - pt{i}" if len(parts) > 1 else "")
        add(v, f"{folder}/{new_stem}{os.path.splitext(v or base)[1].lower()}", have)
        subs_for(v, new_stem, folder, have, rest=len(parts) == 1)
    extras = listing(os.path.join(SHARE, folder, "Featurettes"))
    for v in videos:
        if v not in parts:
            extra = re.sub(r"\s+", " ", prefill.stem(os.path.basename(v)).replace(".", " ").replace("_", " ")).strip()
            add(v, f"{folder}/Featurettes/{clean(extra)}{os.path.splitext(v)[1].lower()}", extras)
    return {"root": src, "lib": "movies", "folder": name, "match": found, "copies": copies, "notes": notes, "doubt": doubt}


def details(p):
    """A plan as lines of text, for the printed plan and the checklist's lower half."""
    if "skip" in p:
        return [f"SKIP  {p['skip']}"]
    m = p["match"]
    facts = [f"TMDB {m['tmdb']} {m['title']} ({m['year']})"]
    if m.get("runtime"):
        facts.append(f"{m['runtime']} min")
    lines = [f"{'movie' if p['lib'] == 'movies' else 'show'}: " + ", ".join(facts + (m.get("genres") or []))]
    lines += [f"note  {note}" for note in p["notes"]]
    for s, d in p["copies"]:
        lines += [f"copy  {os.path.basename(s)} ({size_mb(size(s))})", f"   -> {d}"]
    return lines if p["copies"] else lines + ["nothing to copy"]


def show(src, p):
    print(f"\n{src}")
    for line in details(p):
        print("  " + line)


def importable(planned):
    """Rows with files to copy, or copied by an earlier run that stopped before cataloguing them."""
    return [i for i, (_, p) in enumerate(planned)
            if "skip" not in p and (p["copies"] or p["folder"] not in root_index(p["lib"]))]


def settle(planned, chosen):
    """{row: its copies} for the chosen rows. Two downloads of one title: the first one chosen keeps the name."""
    taken, out = set(), {}
    for i in sorted(chosen):
        out[i] = [(s, d) for s, d in planned[i][1]["copies"] if d.lower() not in taken]
        taken.update(d.lower() for _, d in out[i])
    return out


def first_choice(planned):
    """What starts out checked: everything importable, except a doubtful match, and a download whose every file
    another one already brings."""
    can = [i for i in importable(planned) if not planned[i][1]["doubt"]]
    copies = settle(planned, can)
    return [i for i in can if copies[i] or not planned[i][1]["copies"]]


def chosen_plans(planned, chosen):
    """The chosen rows as [(path to show, plan)], with the files another chosen download brings taken out."""
    out = []
    for i, copies in settle(planned, chosen).items():
        label, p = planned[i]
        lost = [s for s, d in p["copies"] if (s, d) not in copies]
        p = dict(p, copies=copies, notes=p["notes"] + [f"another download in this run already gets this name, skipped: {s}" for s in lost])
        if lost and not copies:
            p["skip"] = f"another download in this run is already going to {p['lib']}/{p['folder']}"
        out.append((label, p))
    return out


class Checklist:
    """The checklist's state: importable titles first, then the others, which can be looked at but not checked."""

    def __init__(self, planned, unsafe=False):
        self.planned, self.unsafe, self.at, self.top = planned, unsafe, 0, 0
        self.can = importable(planned)
        self.rows = self.can + [i for i in range(len(planned)) if i not in self.can]
        self.on = set(first_choice(planned))

    def press(self, key):
        """Acts on one key. True: copy what is checked; False: quit; None: carry on."""
        row = self.rows[self.at]
        step = {curses.KEY_UP: -1, ord("k"): -1, curses.KEY_DOWN: 1, ord("j"): 1, curses.KEY_PPAGE: -10,
                curses.KEY_NPAGE: 10, curses.KEY_HOME: -len(self.rows), curses.KEY_END: len(self.rows)}.get(key)
        if step:
            self.at = min(max(self.at + step, 0), len(self.rows) - 1)
        elif key == ord(" ") and row in self.can:
            self.on ^= {row}
        elif key == ord("a"):
            self.on = set() if self.on == set(self.can) else set(self.can)
        elif key == ord("u"):
            self.unsafe = not self.unsafe
        elif key in (10, 13, curses.KEY_ENTER) and self.on:
            return True
        elif key in (ord("q"), 27):
            return False
        return None

    def row(self, i, copies):
        """(checkbox and title, what it amounts to) for one row; copies: settle() of what is checked."""
        label, p = self.planned[i]
        if i not in self.can:
            name = p["folder"] if "folder" in p else os.path.basename(label.rstrip("/"))
            return f" -  {name}", "skipped" if "skip" in p else "nothing to copy"
        seasons = sorted({d.split("/")[2] for _, d in p["copies"]}) if p["lib"] == "tv" else []
        name = p["folder"] + (f", {seasons[0]}" if len(seasons) == 1 else f", {len(seasons)} seasons" if seasons else "")
        mine = copies.get(i, p["copies"])
        if mine:
            what = f"{len(mine)} file{'s' * (len(mine) > 1)}  {size_mb(sum(size(s) for s, _ in mine)):>10}"
        else:
            what = "same as one above" if p["copies"] else "only to catalog"
        return f"[{'x' if i in self.on else ' '}] {name}", ("check match   " if p["doubt"] else "") + what

    def draw(self, win):
        height, width = win.getmaxyx()
        red = curses.color_pair(1) if curses.has_colors() else 0

        def put(y, text, attr=0, x=0):
            if 0 <= y < height:
                try:
                    win.addstr(y, x, fit(text, width - 1 - x), attr)
                except curses.error:  # a window too small to hold it
                    pass

        win.erase()
        copies = settle(self.planned, self.on)
        files = [s for mine in copies.values() for s, _ in mine]
        put(0, f"Import to Media Shelf: {len(self.on)} of {len(self.can)} titles checked, {len(files)} files, "
               f"{size_mb(sum(map(size, files)))} to copy", curses.A_BOLD)
        room = max(1, min(len(self.rows), (height - 5) // 2))
        self.top = min(max(self.top, self.at - room + 1), self.at, max(0, len(self.rows) - room))
        for y, at in enumerate(range(self.top, min(self.top + room, len(self.rows))), 2):
            name, what = self.row(self.rows[at], copies)
            attr = (curses.A_REVERSE if at == self.at else 0) | (0 if self.rows[at] in self.can else curses.A_DIM)
            left = max(width - 3 - len(what), 10)
            name = fit(name, left)
            put(y, name + " " * (left - cells(name)) + " " + what, attr)
        y = 2 + room
        more = len(self.rows) - room
        put(y, f"--- {self.at + 1} of {len(self.rows)} " + "-" * (width - 25) if more > 0 else "-" * (width - 1), curses.A_DIM)
        label, p = self.planned[self.rows[self.at]]
        lines = [label] + ["  " + line for line in details(p)]
        space = max(0, height - 2 - (y + 1))
        if len(lines) > space:
            lines = lines[:max(0, space - 1)] + [f"  ... {len(lines) - max(0, space - 1)} more lines (--dry-run prints them all)"]
        for n, line in enumerate(lines[:space], y + 1):
            put(n, line)
        put(height - 2, "UNSAFE: the downloads you copy are DELETED afterwards" if self.unsafe else "The downloads are kept",
            red | curses.A_BOLD if self.unsafe else curses.A_DIM)
        put(height - 1, "enter copy   q quit   space check   a all/none   u delete downloads after copying: "
            + ("ON" if self.unsafe else "off"))


def cells(text):
    """Columns text takes on screen (Japanese titles take two a letter, combining accents none)."""
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def fit(text, width):
    """text cut to width columns, with whatever a terminal can't show replaced."""
    text = "".join(c if c.isprintable() else "?" for c in text)
    if cells(text) <= width:
        return text
    while text and cells(text) > width - 3:
        text = text[:-1]
    return (text + "...")[:max(width, 0)]


def pick(planned, unsafe):
    """Shows the checklist. (rows chosen, delete the downloads?), or None if the user quit."""
    state = Checklist(planned, unsafe)

    def loop(win):
        if curses.has_colors():
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_RED, -1)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        done = None
        while done is None:
            state.draw(win)
            done = state.press(win.getch())
        return done

    locale.setlocale(locale.LC_ALL, "")
    curses.set_escdelay(25)
    try:
        return (sorted(state.on), state.unsafe) if curses.wrapper(loop) else None
    except KeyboardInterrupt:
        return None


def discard(path):
    try:
        os.remove(path)
    except OSError:
        pass


def progress(done, total, start, name):
    print(f"\r  {done * 100 // max(total, 1):3d}%  {done / 1048576 / max(time.time() - start, 0.1):5.0f} MB/s  {name[:70]}", end="", flush=True)


def copy(src, dest, note):
    """Copies to a hidden temp name beside dest, then renames it, so nothing reads a half-written file."""
    target = os.path.join(SHARE, dest)
    parent = os.path.dirname(target)
    made = []
    while not os.path.isdir(parent):
        made.append(parent)
        parent = os.path.dirname(parent)
    for d in reversed(made):
        os.mkdir(d)
        note(op="mkdir", path=os.path.relpath(d, SHARE))
    tmp = os.path.join(os.path.dirname(target), "." + os.path.basename(target) + ".importing")
    total, done, start = os.path.getsize(src), 0, time.time()
    try:
        with open(src, "rb") as a, open(tmp, "wb") as b:
            while chunk := a.read(8 << 20):
                b.write(chunk)
                done += len(chunk)
                progress(done, total, start, os.path.basename(dest))
    except OSError:
        if not (os.path.exists(tmp) and os.path.getsize(tmp) == total):  # gvfs can report EIO on a write that landed
            discard(tmp)
            raise
    except BaseException:  # Ctrl-C: leave nothing half-written behind
        discard(tmp)
        raise
    print()
    if os.path.getsize(tmp) != total:
        raise OSError(f"size mismatch after copying {dest}")
    os.rename(tmp, target)
    note(op="copy", src=src, dst=dest, size=total)


def same(src, target):
    """Whether the share's copy reads back exactly as the download."""
    total, done, start = os.path.getsize(src), 0, time.time()
    if os.path.getsize(target) != total:
        return False
    with open(src, "rb") as a, open(target, "rb") as b:
        while chunk := a.read(8 << 20):
            if b.read(len(chunk)) != chunk:
                print()
                return False
            done += len(chunk)
            progress(done, total, start, "checking " + os.path.basename(target))
    print()
    return done == total


def everything(folder):
    """Every file under folder, hidden ones and links included. Raises if part of it can't be read."""
    def fail(e):
        raise e
    for dp, dn, fn in os.walk(folder, onerror=fail):
        yield from (os.path.join(dp, n) for n in fn + [d for d in dn if os.path.islink(os.path.join(dp, d))])


def cleanup(copied):
    """What --unsafe deletes besides the files themselves, given [(file copied, its DIR)]: (leftovers, folders, kept).
    A folder goes when only leftovers remain in it, from the file's own up to DIR and never above. kept: {folder:
    the files it stays for}. Home, the folders right in it (~/Downloads) and mount points always stay."""
    gone = {s for s, _ in copied}
    junk, folders, kept = [], [], {}

    def leftover(f, root):
        parts = os.path.relpath(f, root).split(os.sep)
        sample = SAMPLE.search(prefill.stem(parts[-1])) or {"sample", "samples"} & {d.lower() for d in parts[:-1]}
        return not os.path.islink(f) and bool(LEFTOVER.search(parts[-1]) or (prefill.VIDEO.match(parts[-1]) and sample))

    def stays(d):
        home, real = os.path.realpath(os.path.expanduser("~")), os.path.realpath(d)
        return real == home or os.path.dirname(real) == home or os.path.ismount(d) or os.path.islink(d)

    for s, root in copied:
        d = os.path.dirname(s)
        while (d == root or d.startswith(root + os.sep)) and d not in folders and d not in kept:
            rest = [f for f in everything(d) if f not in gone]
            others = [f for f in rest if not leftover(f, root)]
            if others or stays(d):
                kept[d] = others
                break
            folders.append(d)
            junk += [f for f in rest if f not in junk]
            d = os.path.dirname(d)
    return junk, folders, kept


def show_cleanup(plans_):
    """Prints what --unsafe would delete for these plans."""
    copied = [(s, p["root"]) for p in plans_ for s, _ in p["copies"]]
    junk, folders, kept = cleanup(copied)
    print("\nUNSAFE: once copied and checked, these downloads are deleted for good:")
    for s, _ in copied:
        print(f"  {s} ({size_mb(size(s))})")
    for f in junk:
        print(f"  {f} (left over)")
    for d in folders:
        if os.path.dirname(d) not in folders:
            print(f"  {d}/ (the folder)")
    show_kept(kept)


def show_kept(kept):
    for d, others in kept.items():
        if others:
            print(f"  staying: {d}/ still has " + ", ".join(os.path.relpath(f, d) for f in others[:5])
                  + (f" and {len(others) - 5} more" if len(others) > 5 else ""))


def remove_sources(done, note):
    """--unsafe, after the copying: deletes the downloads of each title whose every copy reads back the same.
    Only files this run copied and the leftovers cleanup() names are unlinked, and folders go by rmdir, which
    refuses one that isn't empty."""
    print("\nchecking the copies, then deleting the downloads ...", flush=True)
    removed = []

    def remove(f, act, **more):
        try:
            act(f)
        except OSError as e:
            print(f"  KEPT  {f}: {e.strerror or e}")
            return False
        note(op="remove", src=f, **more)
        return True

    for p in done:
        try:
            bad = next((d for s, d in p["copies"] if not same(s, os.path.join(SHARE, d))), None)
        except OSError as e:
            bad = repr(e)
        if bad:
            print(f"  KEPT the download of {p['lib']}/{p['folder']}: its copy does not check out ({bad})")
            note(op="kept", folder=p["folder"], why=bad)
            continue
        removed += [(s, p["root"]) for s, d in p["copies"] if remove(s, os.remove, dst=d)]
    try:
        junk, folders, kept = cleanup(removed)
    except OSError as e:
        return print(f"  leftover files and folders stay: {e}")
    for f in junk:
        remove(f, os.remove)
    for d in folders:
        for dp, _, _ in os.walk(d, topdown=False):
            remove(dp, os.rmdir)
    print(f"  deleted {len(removed)} downloaded files")
    show_kept(kept)


def build_sync():
    """Compiles the guest uploader (as prefill.py does), before any copying, so a missing JDK fails early."""
    os.makedirs(f"{HERE}/.build/tools", exist_ok=True)
    subprocess.run(["javac", "-nowarn", "-cp", f"{HERE}/.build/lib/*", "-d", f"{HERE}/.build/tools",
                    f"{HERE}/tools/ShareSync.java"], check=True)


def catalog(done):
    """What prefill.py does for these titles only: the root index.json entry (the match the names came from),
    poster and preview, then previews inside each folder. All uploaded as guest at the end."""
    ROOTS.clear()  # the copies took a while; start from the share's current index.json
    changed = set()
    for p in done:
        lib, name = p["lib"], p["folder"]
        index = root_index(lib)
        cache = os.path.join(SHARE, lib, ".mediashelf")
        have = set(os.listdir(cache)) if os.path.isdir(cache) else set()
        if "tmdb" not in index.get(name, {}):
            prefill.enrich(lib, name, True, None, index, have, found=p["match"])
            changed.add(lib)
        if name + ".jpg" not in have and not index[name].get("nothumb"):
            src, image = prefill.folder_source(os.path.join(SHARE, lib, name))
            out = prefill.staged(lib, "", name + ".jpg")
            if not (src and prefill.thumb(src, out, image)):
                if os.path.exists(out):
                    os.remove(out)
                index[name]["nothumb"] = True
            changed.add(lib)
        prefill.walk(lib, name)
    for lib in changed:
        with open(prefill.staged(lib, "", "index.json"), "w") as f:
            json.dump(root_index(lib), f, indent=1)
    prefill.sync()


def undo(log_path):
    entries = [json.loads(line) for line in open(log_path)]
    kept = 0
    for e in reversed(entries):
        if e["op"] == "copy":
            target = os.path.join(SHARE, e["dst"])
            if not (os.path.isfile(e["src"]) and os.path.getsize(e["src"]) == e["size"]):
                print(f"KEPT {e['dst']}: its download is gone, so this may be the only copy ({e['src']})")
                kept += 1
            elif os.path.exists(target) and os.path.getsize(target) == e["size"]:
                os.remove(target)
                print("removed", e["dst"])
        elif e["op"] == "mkdir":
            folder = os.path.join(SHARE, e["path"])
            for n in os.listdir(folder) if os.path.isdir(folder) else []:
                if n.startswith(".") and n.endswith(".importing"):
                    discard(os.path.join(folder, n))
            try:
                os.rmdir(folder)
            except OSError:
                pass
    print((f"{kept} files kept, the rest undone. " if kept else "undone. ") + "Run ./prefill.py movies tv to drop their previews and index entries.")


def arguments(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False, usage="shelf_import.py [options] DIR ...")
    ap.add_argument("dirs", nargs="*", metavar="DIR", help="a download folder, or one video file")
    how = ap.add_mutually_exclusive_group()
    how.add_argument("--go", action="store_true", help="copy everything importable without asking")
    how.add_argument("--dry-run", action="store_true", help="only print what would happen")
    ap.add_argument("--no-publish", action="store_true", help="defer publishing the library snapshot")
    ap.add_argument("--unsafe", action="store_true", help="delete the downloads once copied and checked")
    kind = ap.add_mutually_exclusive_group()
    kind.add_argument("--tv", dest="kind", action="store_const", const="tv", help="every DIR is a show")
    kind.add_argument("--movie", dest="kind", action="store_const", const="movie", help="every DIR is a movie")
    ap.add_argument("--tmdb", metavar="ID", help="the TMDB match, for exactly one DIR")
    ap.add_argument("--undo", metavar="LOG", help="delete what that run copied")
    args = ap.parse_intermixed_args(argv)
    if args.tmdb and len(args.dirs) != 1:
        ap.error("--tmdb goes with exactly one DIR")
    return args


def main(argv):
    args = arguments(argv)
    if not (args.undo or args.dirs):
        sys.exit(__doc__)
    if not nas.is_set():
        sys.exit(nas.UNSET)
    if args.undo:
        return undo(args.undo)
    if not os.path.isdir(os.path.join(SHARE, "movies")):
        sys.exit(f"share not mounted at {SHARE} (open it in Files once, or set SHARE=)")
    asking = not (args.go or args.dry_run) and sys.stdin.isatty() and sys.stdout.isatty()
    planned = []
    for d in args.dirs:
        if asking:
            print("looking up", os.path.basename(d.rstrip("/")), flush=True)
        planned += plans(d, args.kind, args.tmdb)
    can, unsafe = importable(planned), args.unsafe
    if asking and can:
        picked = pick(planned, unsafe)
        if not picked:
            print("nothing copied.")
            return
        chosen, unsafe = picked
        shown = chosen_plans(planned, chosen)
    else:
        settled = dict(zip(can, chosen_plans(planned, can)))
        shown = [settled.get(i, row) for i, row in enumerate(planned)]
    for d, p in shown:
        show(d, p)
    todo = [p for _, p in shown if "skip" not in p and (p["copies"] or p["folder"] not in root_index(p["lib"]))]
    total = sum(os.path.getsize(s) for p in todo for s, _ in p["copies"])
    files = sum(len(p["copies"]) for p in todo)
    skipped = sum("skip" in p for _, p in shown)
    print(f"\n{files} files, {size_mb(total)} to copy" + (f"; {skipped} skipped" if skipped or not asking else ""))
    unsafe = unsafe and files > 0
    sure_of = [p for p in todo if asking or not p["doubt"]]  # --go: nobody has looked at a doubtful match
    if unsafe:
        show_cleanup(sure_of)
        for p in todo:
            if p not in sure_of:
                print(f"  staying: the download of {p['lib']}/{p['folder']}, until you have checked the match")
    if not todo:
        return
    if not (asking or args.go):
        print("dry run: nothing copied. Run it in a terminal to choose, or add --go to copy all of it.")
        return
    if unsafe and asking:
        print("Any program still using these downloads will lose them.")
        try:
            sure = input("Copy, then delete these downloads? [y/N] ").strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            sure = False
            print()
        if not sure:
            print("nothing copied, nothing deleted.")
            return
    build_sync()
    os.makedirs(LOGS, exist_ok=True)
    log_path = os.path.join(LOGS, time.strftime("log-%Y%m%d-%H%M%S.jsonl"))
    log = open(log_path, "a", buffering=1)
    note = lambda **e: log.write(json.dumps(dict(e, t=round(time.time(), 1)), ensure_ascii=False) + "\n")
    print("log:", log_path)
    copied, failed = [], None
    for p in todo:
        try:
            for s, d in p["copies"]:
                copy(s, d, note)
        except Exception as e:  # catalog what did copy; a rerun picks up the rest
            failed = e
            note(op="error", why=repr(e))
            print(f"\nSTOPPED copying {p['lib']}/{p['folder']}: {e!r}", flush=True)
            break
        copied.append(p)
    if copied:
        print("\ncataloguing (close Media Shelf if it's open) ...", flush=True)
        catalog(copied)
        if failed is None and not args.no_publish:
            prefill.publish_snapshot()
        if unsafe:  # last: planning a rerun needs the downloads, should the cataloguing fail
            remove_sources([p for p in copied if p in sure_of], note)
    print(("stopped; run the same command again to finish. " if failed else "done. ") +
          ("" if unsafe else "Undo with: ./tools/shelf_import.py --undo " + os.path.relpath(log_path, HERE)))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
