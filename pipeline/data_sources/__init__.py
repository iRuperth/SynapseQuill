"""
data_sources — switchable football data providers.

All providers return the same `Match`/`Goal` dataclasses (from match_monitor),
so the rest of the pipeline never depends on which API is configured.

DATA_PROVIDER (env / profile):
    espn          ESPN public API — CURRENT-season La Liga 2025/26 and World Cup
                  2026 with final scores AND scorers+minutes, free, no key.
                  This is the default so content is always recent.
    apifootball   API-Football — full scorers, but the free plan only covers
                  seasons 2021-2024 (no current season).
    thesportsdb   TheSportsDB — current scores (free key 123) but no scorers.
    fcf           Federació Catalana de Futbol — Catalan amateur leagues
                  (Tercera Catalana), for a club ESPN does not cover. Reads the
                  federation acta, so it DOES carry scorers, minutes and cards.
    ronindigital  The same club's community site: score, crests, kickoff and
                  scorers, but no names on the cards. Its value is that it is
                  kept current: it is the backup that stops a match going
                  unnoticed when the acta source falls behind. See
                  ronin_digital.py.
    multi         SEVERAL of the above merged into one feed, each leg optionally
                  narrowed to one club. This is what lets a channel cover all of
                  LaLiga AND one amateur club, from two unrelated providers.

A leg may also name a `fallback` provider. That is a DIFFERENT relationship from
a leg: both report the same club, so they are paired by fallback.FallbackSource
(preferred source wins) instead of merged, or the club would appear twice.

`get_data_source(cfg)` returns the provider selected for a profile.
"""

import os

from .apifootball import ApiFootballSource
from .espn import EspnSource
from .thesportsdb import TheSportsDbSource

_SOURCES = {
    "espn": EspnSource,
    "apifootball": ApiFootballSource,
    "thesportsdb": TheSportsDbSource,
}


def _source_class(name: str):
    """Resolve a provider name to its class, importing the optional ones lazily
    so a missing dependency in a rarely-used source can't break the common path."""
    if name == "fcf":
        from .fcf import FcfSource
        return FcfSource
    if name == "ronindigital":
        from .ronin_digital import RoninDigitalSource
        return RoninDigitalSource
    return _SOURCES.get(name)


class _LegConfig:
    """A per-leg view of the profile.

    Each leg of a merged feed needs its OWN competition ids (one is ESPN's
    esp.1, another is an FCF group) while still sharing the profile's secrets,
    language and output dirs. This wraps the real BrandProfile and shadows only
    the id fields the leg overrides; everything else falls through untouched.
    """

    def __init__(self, cfg, spec: dict):
        self._cfg = cfg
        self.ESPN_SLUG = spec.get("espn_slug") or getattr(cfg, "ESPN_SLUG", "esp.1")
        self.FCF_COMPETITION = spec.get("fcf_competition") or ""
        self.FCF_GROUP = spec.get("fcf_group") or ""
        self.FCF_SEASON = spec.get("fcf_season") or ""
        self.FCF_TEAM = spec.get("team") or ""

    def __getattr__(self, key):
        # Only reached for attributes NOT set above — delegate to the profile.
        return getattr(self._cfg, key)

    def get_secret(self, key, default=None):
        return self._cfg.get_secret(key, default)


def _filmed_in(cfg, leg_key: str):
    """Whether a fixture id of this leg already has a content record on disk —
    the evidence the scheduler seeds its processed-set from, under the same
    "match_<leg>-<id>.json" name. None when the profile has no content dir."""
    content = getattr(cfg, "CONTENT_DIR", None)
    if content is None:
        return None
    return lambda fixture_id: (content / f"match_{leg_key}-{fixture_id}.json").exists()


def get_data_source(cfg):
    """Return the configured data source for a BrandProfile."""
    name = (getattr(cfg, "DATA_PROVIDER", None)
            or os.getenv("DATA_PROVIDER", "espn")).lower()

    if name == "multi":
        from .multi import Leg, MultiSource
        specs = getattr(cfg, "COMPETITION_LEGS", None) or []
        if not specs:
            raise ValueError("DATA_PROVIDER 'multi' needs a 'legs' list in the "
                             "competition preset (core/competitions.py).")
        legs = []
        for spec in specs:
            sub = (spec.get("provider") or "espn").lower()
            cls = _source_class(sub)
            if cls is None:
                raise ValueError(f"Unknown provider '{sub}' in competition leg "
                                 f"'{spec.get('key')}'.")
            source = cls(_LegConfig(cfg, spec))
            # A second provider for the SAME club, used only when the preferred
            # one has nothing for that day. Paired rather than added as its own
            # leg: two legs would put the club in the feed twice.
            backup_name = (spec.get("fallback") or "").lower()
            if backup_name:
                backup_cls = _source_class(backup_name)
                if backup_cls is None:
                    raise ValueError(f"Unknown fallback provider '{backup_name}' "
                                     f"in competition leg '{spec.get('key')}'.")
                from .fallback import FallbackSource
                source = FallbackSource(source, backup_cls(_LegConfig(cfg, spec)),
                                        filmed=_filmed_in(cfg, spec["key"]))
            # "teams" (a list) is the general form; "team" (a single club) is
            # kept because a one-club leg reads better that way in the preset.
            legs.append(Leg(spec["key"], source,
                            spec.get("teams") or spec.get("team", ""),
                            video_teams=spec.get("video_teams", ""),
                            per_match=spec.get("per_match", True),
                            always_rounds=spec.get("always_rounds"),
                            since=spec.get("since", "")))
        return MultiSource(legs)

    cls = _source_class(name)
    if cls is None:
        raise ValueError(f"Unknown DATA_PROVIDER '{name}'. "
                         f"Choose {[*_SOURCES, 'fcf', 'multi']}.")
    return cls(cfg)
