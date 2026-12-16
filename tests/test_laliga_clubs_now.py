"""A promoted club's cup tie gets its video.

The Spanish half of CLUBES_GRANDES was last season's LaLiga, so CE Europa 1-0
Málaga — Málaga promoted — was marked "round-up only" and never filmed.
"""

import pipeline.data_sources.espn as espn
from pipeline.data_sources.multi import LALIGA_NOW, Leg
from pipeline.match_monitor import Match
from core.competitions import CLUBES_GRANDES


def _leg():
    return Leg("copadelrey", source=None, video_teams=CLUBES_GRANDES)


def test_this_seasons_laliga_clubs_are_filmed(monkeypatch):
    monkeypatch.setattr(espn, "league_teams", lambda slug="esp.1": ["Málaga", "Deportivo"])
    assert LALIGA_NOW in CLUBES_GRANDES
    assert _leg().wants_own_video(Match(1, "FT", "CE Europa", "Málaga", 1, 0))
    assert _leg().wants_own_video(Match(2, "FT", "Mirandés", "Deportivo", 1, 2))
    assert not _leg().wants_own_video(Match(3, "FT", "Cádiz", "Sporting Gijón", 1, 0))


def test_the_listed_clubs_still_count_when_the_table_cannot_be_read(monkeypatch):
    def broken(slug="esp.1"):
        raise RuntimeError("ESPN down")
    monkeypatch.setattr(espn, "league_teams", broken)
    assert _leg().wants_own_video(Match(4, "FT", "Arosa", "Atlético Madrid", 0, 3))
    assert not _leg().wants_own_video(Match(5, "FT", "CE Europa", "Málaga", 1, 0))
