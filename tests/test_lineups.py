"""The starting elevens and the changes, as the reel shows them.

ESPN reports a formation and each starter's position in it; the Catalan sources
report eleven names and numbers. Both end up on a pitch, so the two failures to
guard against are a player drawn in the wrong row of a real formation, and a
formation claimed for a side nobody reported one for.
"""

from pipeline.lineups import (
    changes,
    formation_in_words,
    keeper_of,
    rows_by_formation,
    rows_by_number,
)
from pipeline.match_monitor import Lineup, Match, Player, Sub


def _eleven(*positions):
    return [Player(name=p, position=p, number=str(i + 1)) for i, p in enumerate(positions)]


def _positions(rows):
    return [[p.position for p in row] for row in rows]


def test_a_double_pivot_filed_as_wide_midfielders_stays_behind_the_three():
    """ESPN files the two holding midfielders of a 4-2-3-1 as "LM" and "RM": on
    466 elevens in the cache, read as wingers they would join the line of three."""
    rows = rows_by_formation(_eleven("G", "RB", "LB", "LM", "CD-R", "CD-L", "AM-R", "RM",
                                     "F", "AM", "AM-L"), "4-2-3-1")
    assert _positions(rows) == [["G"], ["LB", "CD-L", "CD-R", "RB"], ["LM", "RM"],
                                ["AM-L", "AM", "AM-R"], ["F"]]


def test_the_lone_striker_stands_ahead_of_the_two_behind_him():
    rows = rows_by_formation(_eleven("G", "RM", "LM", "CD-L", "CD", "CD-R", "CM-R", "CM-L",
                                     "F", "CF-R", "CF-L"), "3-4-2-1")
    assert _positions(rows)[-2:] == [["CF-L", "CF-R"], ["F"]]
    assert _positions(rows)[2] == ["LM", "CM-L", "CM-R", "RM"]


def test_no_formation_is_made_up_from_data_that_does_not_add_up():
    eleven = _eleven("G", "RB", "LB", "CM", "CD-R", "CD-L", "RM", "LM", "F", "RF", "LF")
    assert rows_by_formation(eleven, "4-3-3") is not None
    assert rows_by_formation(eleven, "4-3-2") is None             # nine outfield players
    assert rows_by_formation(eleven, "") is None
    assert rows_by_formation(eleven[:10], "4-3-3") is None
    assert rows_by_formation(_eleven(*["CM"] * 11), "4-3-3") is None   # nobody in goal


def _shirts(*numbers, position=""):
    return [Player(name=f"J{n}", number=str(n), position=position) for n in numbers]


def test_an_eleven_with_numbers_only_is_laid_out_around_the_keepers_shirt():
    """San Lorenzo's sheet names eleven players and no position. The 25 is in
    goal: 1, 13 and 25 are the numbers Spanish football keeps for keepers."""
    rows = rows_by_number(_shirts(15, 9, 12, 10, 3, 11, 6, 18, 5, 14, 25))
    assert [[int(p.number) for p in row] for row in rows] == \
        [[25], [3, 5, 6], [9, 10, 11, 12], [14, 15, 18]]
    assert keeper_of(Lineup("San Lorenzo", rows)).number == "25"


def test_nobody_is_put_in_goal_when_the_sheet_does_not_say():
    rows = rows_by_number(_shirts(2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12))
    assert [len(r) for r in rows] == [4, 4, 3]
    assert keeper_of(Lineup("X", rows)) is None


def test_squad_positions_make_the_lines_when_the_source_files_them():
    rows = rows_by_number([*_shirts(21, 5, 3, position="Defensa"),
                           *_shirts(7, 30, 10, 8, 14, 2, position="Centro del campo"),
                           *_shirts(20, position="Sin posición"),
                           *_shirts(31, position="Portería")])
    assert [[int(p.number) for p in row] for row in rows] == \
        [[31], [21, 5, 3], [7, 30, 10], [8, 14, 2], [20]]


def test_the_changes_of_one_minute_are_one_moment():
    m = Match(1, "FT", "Rōnin FC", "San Lorenzo", 10, 0, subs=[
        Sub("E. Alvarez", "J. Merino", "San Lorenzo", "45"),
        Sub("S. Louah", "G. Nolla", "Rōnin FC", "45"),
        Sub("Josemi González", "Óscar Coll", "Rōnin FC", "57")])
    got = changes(m)
    assert [(c.minute, len(c.subs)) for c in got] == [("45", 2), ("57", 1)]
    assert got[0].subs[0].team == "Rōnin FC"                  # home side first
    assert got[0].names == ["S. Louah", "G. Nolla", "E. Alvarez", "J. Merino"]


def test_a_formation_is_said_in_words():
    """"4-3-3" is read aloud, and by the fact check, as a 4-3."""
    assert formation_in_words("4-2-3-1") == "cuatro dos tres uno"
    assert formation_in_words("") == ""
