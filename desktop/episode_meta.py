"""Enrich numbered TV videos during publication. Clients need no TMDB access."""
import json
import re
import sys
import unicodedata
from functools import lru_cache

from episodes import code, sxe
import prefill


def identify(folder, name):
    parts = folder.split("/")
    if parts[0] != "tv" or len(parts) not in (2, 3):
        return None
    expected = None
    if len(parts) == 3:
        match = re.fullmatch(r"season[ ._-]*(\d{1,2})|specials", parts[-1], re.I)
        if not match:
            return None
        expected = int(match[1] or 0)
    stem = prefill.stem(name)
    parsed = sxe(stem)
    if not parsed:
        return None
    season, nums, end = parsed
    if expected is not None and expected != season:
        return None
    if re.match(r"(?i)[ ._-]*(?:extras?|deleted scenes?|featurette|trailer|sample)\b", stem[end:]):
        return None
    return season, nums


def normalize(title):
    plain = unicodedata.normalize("NFKD", title.casefold().replace("&", "and"))
    return "".join(c for c in plain if c.isalnum())


def file_title(name):
    stem = prefill.stem(name)
    tail = stem[sxe(stem)[2]:].strip(" .-_")
    tail = re.split(r"(?i)\[|\b(?:480p|720p|1080p|2160p|bluray|webrip|web-dl|x264|x265)\b", tail)[0]
    return tail.strip(" .-_")


def select(entries, nums, title):
    # Disc and broadcast numbering can disagree. A combined premiere may also
    # have one TMDB entry even when the filename carries two numbers.
    numbered = [entries[n] for n in nums if n in entries]
    key = normalize(title)
    if len(numbered) == len(nums):
        joined = " & ".join(row.get("name") or "" for row in numbered)
        if not key or normalize(joined) == key:
            return numbered
    if not key:
        return []
    by_name = [e for e in entries.values() if normalize(e.get("name") or "") == key]
    if len(by_name) == 1:
        return by_name
    if len(nums) > 1:
        for first in entries:
            group = [entries.get(first + i) for i in range(len(nums))]
            if all(group) and normalize(" & ".join(e.get("name") or "" for e in group)) == key:
                return group
    return []


def describe(show, season, nums, rows):
    label = code(season, nums)
    titles = [e.get("name") or f"Episode {e['episode_number']}" for e in rows]
    overview = []
    for title, row in zip(titles, rows):
        text = (row.get("overview") or "").strip()
        if text:
            overview.append(text if len(rows) == 1 else f"{title}\n{text}")
    return {"showId": show, "episodeCode": label, "matchedByTitle": True, "title": label + " — " + " & ".join(titles),
            "overview": "\n\n".join(overview),
            "runtime": sum(e["runtime"] for e in rows) if all(e.get("runtime") for e in rows) else 0}


class Episodes:
    def __init__(self):
        self.shows = {}
        self.previous = {}
        self.season = lru_cache(maxsize=None)(self._fetch)
        self.matched = self.described = self.requests = self.errors = 0

    def restore(self, db):
        for (rows,) in db.execute("SELECT items FROM folders WHERE path LIKE 'tv/%'"):
            for row in json.loads(rows):
                meta = row[4]
                if meta.get("showId") and meta.get("matchedByTitle"):
                    self.previous[meta["showId"], row[0]] = meta

    def _fetch(self, show, season):
        if not prefill.KEY:
            return {}
        self.requests += 1
        try:
            data = json.loads(prefill.fetch(f"https://api.themoviedb.org/3/tv/{show}/season/{season}?language=en-US"))
            # Discard large cast and crew lists before caching a season.
            fields = ("episode_number", "name", "overview", "runtime")
            return {e["episode_number"]: {field: e.get(field) for field in fields}
                    for e in data.get("episodes") or []}
        except (OSError, ValueError, KeyError) as exc:
            self.errors += 1
            print(f"TMDB show {show} season {season}: {type(exc).__name__}", file=sys.stderr)
            return {}

    def enrich(self, folder, items):
        if folder == "tv":
            self.shows = {i.name: i.meta.get("tmdb") for i in items if i.is_folder}
        if not folder.startswith("tv/"):
            return
        show = self.shows.get(folder.split("/")[1])
        if not isinstance(show, int) or show <= 0:
            return
        for item in items:
            match = None if item.is_folder else identify(folder, item.name)
            if not match or item.meta:
                continue
            season, nums = match
            self.matched += 1
            meta = self.previous.get((show, item.name))
            if not meta or not meta.get("overview"):
                title = file_title(item.name)
                rows = select(self.season(show, season), nums, title)
                if not rows and season and normalize(title):
                    # Some unaired episodes are filed under specials.
                    rows = select(self.season(show, 0), [], title)
                if rows:
                    meta = describe(show, season, nums, rows)
                elif not meta:
                    label = code(season, nums)
                    meta = {"title": label + (" — " + title if title else ""), "episodeCode": label}
            item.meta = meta
            self.described += bool(meta.get("overview"))
