"""
crests.py — a crest for a club the feed sends without one.

ESPN has no crest at all for the small clubs of the Copa del Rey: 76 of them in
the match cache, Zamora CF among them, whose reel against Real Betis went out
with "ZAM" in a circle beside Betis's crest. Its CDN has nothing under their ids
either. TheSportsDB has them — every one of the twenty looked up — and its free
key needs no card, so a club ESPN leaves bare is looked up there by name.

Best-effort like the rest of the data layer: no answer, or no club that is
clearly the one asked for, leaves the crest empty and the reel draws the
initials badge as before. A wrong crest is worse than none, so a search that
finds several clubs that could all be it gives up rather than pick one.
"""

import os
import re
import time
import unicodedata

import requests

# The leagues a slug belongs to, as TheSportsDB writes the country. A slug not
# listed here gets no lookup: a name alone, with no country to hold it to, is
# too loose to trust.
_COUNTRY = {"esp": "Spain", "eng": "England", "ita": "Italy", "ger": "Germany",
            "fra": "France", "por": "Portugal", "ned": "Netherlands"}

# Club-type words that one source writes and another leaves out: "Zamora CF" is
# "Zamora", "UB Lebrijana" is "Lebrijana", "Sporting Hortaleza" is "Sporting de
# Hortaleza".
_FILLER = {"cf", "fc", "cd", "ud", "sd", "ad", "ae", "ce", "cp", "cs", "ub", "rc",
           "rcd", "sad", "uds", "club", "de", "del", "la", "el", "futbol", "football"}

# A side that is not the first team: never the crest for a name without it.
_OTHER_SIDE = re.compile(r"\b(b|c|ii|femenino|women|ladies|juvenil|youth|u\d\d)\b")

_FOUND_TTL = 60 * 60 * 24 * 30    # a crest seldom changes
_MISSING_TTL = 60 * 60 * 24 * 2   # a club not there yet may be added


def _words(name: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", plain)


def _core(name: str) -> tuple[str, ...]:
    return tuple(w for w in _words(name) if w not in _FILLER)


def _names(team: dict) -> list[str]:
    """Every name TheSportsDB files a club under: "Zamora", and in its alternate
    field "Zamora CF" or "Utebo Fútbol Club, Utebo FC"."""
    alt = [a.strip() for a in (team.get("strTeamAlternate") or "").split(",")]
    return [n for n in [team.get("strTeam") or "", *alt] if n]


def _pick(asked: str, teams: list[dict], country: str) -> str:
    """The badge of the one club in `teams` that is `asked`, or "".

    A club whose name, stripped of its club-type words, is the name asked for
    wins outright. Failing that, one whose name holds every word asked for
    ("Sestao" → "Sestao River"), but only when no other club does too."""
    want = _core(asked)
    if not want:
        return ""
    other_side = bool(_OTHER_SIDE.search(" ".join(_words(asked))))
    exact, partial = [], []
    for t in teams:
        if (t.get("strSport") != "Soccer" or t.get("strCountry") != country
                or not t.get("strBadge")):
            continue
        cores = [_core(n) for n in _names(t)]
        if not other_side and _OTHER_SIDE.search(" ".join(_words(t.get("strTeam") or ""))):
            continue
        if want in cores:
            exact.append(t)
        elif any(set(want) <= set(c) for c in cores):
            partial.append(t)
    if len(exact) == 1:
        return exact[0]["strBadge"]
    if not exact and len(partial) == 1:
        return partial[0]["strBadge"]
    return ""


def _search(name: str, key: str) -> list[dict] | None:
    """TheSportsDB's clubs by that name; None when it did not answer.

    The free key allows about thirty calls a minute and answers 429 with a
    retry-after of under a minute past that, which is worth waiting out once:
    a reel rendered without its crest stays that way."""
    url = f"https://www.thesportsdb.com/api/v1/json/{key}/searchteams.php"
    for attempt in range(2):
        try:
            r = requests.get(url, params={"t": name}, timeout=20)
        except requests.RequestException:
            return None
        if r.status_code == 429 and attempt == 0:
            try:
                wait = float(r.headers.get("retry-after", ""))
            except ValueError:
                return None
            if wait > 60:
                return None
            time.sleep(wait + 1)
            continue
        if not r.ok:
            return None
        try:
            return (r.json() or {}).get("teams") or []
        except ValueError:
            return None
    return None


def crest_for(team: str, slug: str, key: str | None = None) -> str:
    """A crest URL for `team` of the league `slug` ("esp.copa_del_rey"), or ""."""
    country = _COUNTRY.get(slug.split(".")[0])
    if not team or not country:
        return ""
    from . import cache
    ck = ("crest", "thesportsdb", country, team)
    hit = cache.get(ck, max_age=_FOUND_TTL)
    if hit is not None and (hit["url"] or cache.get(ck, max_age=_MISSING_TTL) is not None):
        return hit["url"]
    key = key or os.getenv("THESPORTSDB_KEY") or "123"
    # The name as ESPN writes it, then without its club-type words: "Zamora CF"
    # is not found as such, "Zamora" is.
    queries = [team]
    bare = " ".join(w for w in team.split() if w.lower().strip(".") not in _FILLER)
    if bare and bare != team:
        queries.append(bare)
    for q in queries:
        teams = _search(q, key)
        if teams is None:
            return ""   # no answer is not "no crest": ask again next time
        url = _pick(team, teams, country)
        if url:
            cache.put(ck, {"url": url})
            return url
    cache.put(ck, {"url": ""})
    return ""
