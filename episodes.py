"""Episode numbering shared by import and snapshot publication."""
import re

SXE = re.compile(r"(?i)(?<![a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,3})((?:[-_]?e\d{1,3}|-\d{1,3}(?![\dp]))*)")
NXE = re.compile(r"(?<![\dx])(\d{1,2})x(\d{2,3})(?!\d)")


def sxe(stem):
    """(season, [episodes], end of the match) or None."""
    m = SXE.search(stem)
    if m:
        return int(m.group(1)), [int(m.group(2))] + [int(x) for x in re.findall(r"\d+", m.group(3) or "")], m.end()
    m = NXE.search(stem)
    return (int(m.group(1)), [int(m.group(2))], m.end()) if m else None


def code(season, eps):
    width = 3 if max(eps) > 99 else 2
    return f"S{season:02d}" + "-".join(f"E{e:0{width}d}" for e in eps)
