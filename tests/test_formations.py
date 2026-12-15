"""Every formation a side can be reported in.

The promise is that no formation is ever missing: the ones the feeds send are on
record place by place, the rest are drawn from their digits, and an eleven that
comes without one is drawn from its positions.
"""

from itertools import product

import pytest

import pipeline.match_scenes as ms
from pipeline.formations import _CATALOGUE, _SHAPES, digits_of, places_of, shapes_of
from pipeline.lineup_speech import elevens_text
from pipeline.lineups import (
    formation_from,
    formation_label,
    keeper_of,
    rows_by_formation,
    sides_known,
)
from pipeline.match_monitor import Lineup, Match, Player
from pipeline.scene_timeline import Scene

# The position ESPN prints at each place, 1 to 11, of the formations in the cache.
ESPN = {
    "4-4-2": "G RB LB CM-R CD-R CD-L RM CM-L CF-L CF-R LM",
    "4-3-3": "G RB LB CM CD-R CD-L RM LM F RF LF",
    "4-2-3-1": "G RB LB LM CD-R CD-L AM-R RM F AM AM-L",
    "4-1-4-1": "G RB LB DM CD-R CD-L RM CM-R F CM-L LM",
    "4-4-1-1": "G RB LB CM-R CD-R CD-L RM CM-L F RCF LM",
    "4-5-1": "G RB LB CM-R CD-R CD-L RM CM-L F AM LM",
    "4-3-1-2": "G RB LB CM CD-R CD-L RM AM CF-R M LM",
    "4-3-2-1": "G RB LB CM CD-R CD-L CM-L CM-R F CF-R CF-L",
    "4-2-2-2": "G RB LB CM-R CD-R CD-L AM-R CM-L CF-L CF-R AM-L",
    "4-1-3-2": "G RB LB SW CD-R CD-L RM CM CF-R CF-L LM",
    "4-1-2-1-2": "G RB LB DM CD-R CD-L RM AM CF-L CF-R LM",
    "5-3-2": "G RB LB CD-L CD CD-R CM-R CM CF-L CF-R CM-L",
    "5-4-1": "G RB LB CD-L CD CD-R RM CM-R F CM-L LM",
    "3-4-3": "G RM LM CD-L CD CD-R CM-R CM-L F CF-R CF-L",
    "3-4-2-1": "G RM LM CD-L CD CD-R CM-R CM-L F CF-R CF-L",
    "3-4-1-2": "G RM LM CD-L CD CD-R CM-R CM-L AM CF-R CF-L",
    "3-5-2": "G RM LM CD-L CD CD-R CM-R CM-L CF-L CF-R AM",
    "3-5-1-1": "G RM LM CD-L CD CD-R CM-R CM-L F RCF AM",
    "3-1-4-2": "G RM LM CD CD-R CD-L CM-R SW CF-R CF-L CM-L",
    "3-2-4-1": "G CM-R CM-L LB CD RB AM-R AM-L F RM LM",
    "3-4-3-d": "G RM LM CD-L CD DM AM SW F RF LF",
}
NAMES = ["Courtois", "Alexander-Arnold", "Aubameyang", "Bruno Guimarães", "Vestergaard",
         "Kolasinac", "Blaszczykowski", "Schweinsteiger", "Lewandowski", "Oxlade-Chamberlain",
         "Mastantuono"]


def _eleven(positions, places=True):
    return [Player(name, name, str(i), position, i if places else 0)
            for i, (name, position) in enumerate(zip(NAMES, positions.split(), strict=True), 1)]


def _numbers(rows):
    return [[int(p.number) for p in row] for row in rows]


def _written(key):
    return "-".join(key)


def _compositions():
    """Every way of writing ten players in two to five lines of one to six."""
    for n in range(2, 6):
        for sizes in product(range(1, 7), repeat=n):
            if sum(sizes) == 10:
                yield "-".join(map(str, sizes))


def test_the_catalogue_adds_up():
    for key, entry in _CATALOGUE.items():
        lines = [line.split() for line in entry.split(" / ")]
        assert sum(len(_SHAPES[shape]) for shape, *_ in lines) == 10, key
        assert all(len(places) in (0, len(_SHAPES[shape])) for shape, *places in lines), key
        places = [int(p) for _, *numbers in lines for p in numbers]
        assert sorted(places) in ([], list(range(2, 12))), key
    for shape, spots in _SHAPES.items():
        assert [x for x, _ in spots] == sorted(-x for x, _ in spots), shape     # symmetric


@pytest.mark.parametrize("formation", ESPN)
def test_places_and_positions_tell_the_same_rows(formation):
    """The two ways of placing a player agree on every formation in the cache
    but two, where ESPN prints the wrong position at a place: "DM" for the third
    centre back of a diamond, and "M" for the second striker of a 4-3-1-2 (Dan
    Ndoye beside Embolo, for Switzerland)."""
    by_place = rows_by_formation(_eleven(ESPN[formation]), formation)
    by_position = rows_by_formation(_eleven(ESPN[formation], places=False), formation)
    assert len(places_of(formation)) >= 3
    assert (_numbers(by_position) == _numbers(by_place)) == (
        formation not in ("3-4-3-d", "4-3-1-2"))


def test_the_place_wins_over_the_printed_position():
    """Napoli, 3-5-1-1: Gilmour holds the midfield at place 11 and ESPN prints
    "F"; by position he was drawn as the striker, ahead of Højlund."""
    eleven = _eleven("G RM LM CD-L CD CD-R CM-R CM-L RCF AM F")
    assert _numbers(rows_by_formation(eleven, "3-5-1-1")) == [
        [1], [4, 5, 6], [3, 8, 11, 7, 2], [10], [9]]


def test_a_diamond_is_drawn_as_one_and_keeps_its_centre_back():
    rows = rows_by_formation(_eleven(ESPN["3-4-3-d"]), "3-4-3-d")
    assert _numbers(rows) == [[1], [4, 5, 6], [8], [3, 2], [7], [11, 9, 10]]
    assert formation_label("3-4-3-d") == "1-3-4-3"


@pytest.mark.parametrize("written, label", [
    ("4-2-4-0", "1-4-2-4"), ("4-6-0", "1-4-6-0"), ("4231", "1-4-2-3-1"),
    ("4-4-2 (diamond)", "1-4-4-2"), ("4 - 3 - 3", "1-4-3-3"), ("4-3-2", ""), ("10", ""),
    ("", ""), (None, ""),
])
def test_a_formation_is_read_however_it_is_written(written, label):
    assert formation_label(written) == label


@pytest.fixture(scope="module")
def renderer():
    m = Match(1, "FT", "Rōnin FC", "San Lorenzo", 1, 0)
    return ms.ReelRenderer(m, [Scene("hook", 0.0, 5.0)], 1080, 1920, 5.0)


def _boxes(renderer, xi):
    """What each player takes on the screen: his shirt and, below, his name."""
    w, h = int(renderer.X(0.955) - renderer.X(0.045)) - 20, 900
    _, pitch, _ = renderer._xi_pitch((w, h))
    slots, shirt, size = renderer._xi_slots(xi, pitch, w, h)
    out = []
    for p, x, y, room in slots:
        label, fits = ms._fit_name(p.label, "cond", size, room)
        plate = ms._pill_sprite(label, "cond", fits, ms.WHITE, (8, 12, 24, 178), pad_x=11, pad_y=2)
        out.append((p, (x - shirt * .5, y - shirt * .5, x + shirt * .5, y + shirt * .5),
                    (x - plate.width / 2, y + shirt * .5 + 2,
                     x + plate.width / 2, y + shirt * .5 + 2 + plate.height)))
    return out, w, h


def _overlap(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) > 1 and min(a[3], b[3]) - max(a[1], b[1]) > 1


@pytest.mark.parametrize("formation", [_written(k) for k in _CATALOGUE] + ["3-4-3-d", "4-4-2-d"])
def test_nobody_stands_on_anybody_in_any_formation(formation, renderer):
    """With the longest names in football, at the size of the video."""
    places = _eleven(" ".join(["G"] + ["CM"] * 10))
    xi = Lineup("Rōnin FC", rows_by_formation(places, formation), formation)
    assert keeper_of(xi).number == "1" and len(xi.players) == 11
    boxes, w, h = _boxes(renderer, xi)
    renderer._pitch_cache.pop(f"xi-{id(xi)}")
    for i, (p, shirt, name) in enumerate(boxes):
        assert shirt[0] >= 0 and shirt[2] <= w and shirt[1] >= 0 and name[3] <= h, p.name
        for q, shirt2, name2 in boxes[i + 1:]:
            assert not _overlap(shirt, shirt2), (p.name, q.name)
            assert not _overlap(name, shirt2) and not _overlap(shirt, name2), (p.name, q.name)


def test_any_way_of_lining_up_ten_players_is_drawn_and_said(renderer):
    """Not only the usual ones: whatever a side invents, as long as it is ten."""
    eleven = _eleven("G LB CD-L CD-R RB LM CM-L CM-R RM CF-L CF-R", places=False)
    total = 0
    for formation in _compositions():
        rows = rows_by_formation(eleven, formation)
        assert [len(r) for r in rows] == [1, *digits_of(formation)]
        assert len(shapes_of(formation, [len(r) for r in rows[1:]])) == len(rows) - 1
        xi = Lineup("Rōnin FC", rows, formation)
        boxes, w, _ = _boxes(renderer, xi)
        assert all(s[0] >= 0 and s[2] <= w for _, s, _ in boxes)
        text = elevens_text(Match(1, "FT", "Rōnin FC", "X", 1, 0, home_lineup=xi))
        assert all(name in text for name in NAMES) and text.endswith(".")
        renderer._pitch_cache.pop(f"xi-{id(xi)}")
        total += 1
    assert total == 236


def test_a_name_too_long_for_its_place_is_shortened_the_way_people_say_it():
    wide = ms._font("cond", 20).getlength
    assert ms._fit_name("Oxlade-Chamberlain", "cond", 36, 400) == ("Oxlade-Chamberlain", 36)
    assert ms._fit_name("Oxlade-Chamberlain", "cond", 36, wide("Chamberlain")) == (
        "Chamberlain", 20)
    assert ms._fit_name("Bruno Guimarães", "cond", 36, wide("Guimarães"))[0] == "Guimarães"
    cut, _ = ms._fit_name("Blaszczykowski", "cond", 36, wide("Blaszczyk."))
    assert cut == "Blaszczyk."
    assert ms._fit_name("Player 10", "cond", 36, wide("Play."))[0] == "Play."


def test_an_eleven_without_a_formation_is_drawn_from_its_positions():
    assert formation_from(_eleven(ESPN["4-3-3"], places=False)) == "4-3-3"
    assert formation_from(_eleven(ESPN["5-3-2"], places=False)) == "5-3-2"
    assert formation_from(_eleven("G D D D D M M M M F F")) == "4-4-2"
    # Positions missing, or ones no side ever lined up in: nothing is claimed.
    assert formation_from([Player("X") for _ in range(11)]) == ""
    assert formation_from(_eleven("G D D D D D D D D F F")) == ""


def test_plain_positions_do_not_claim_a_left_and_a_right():
    plain = _eleven("G D D D D M M M M F F", places=False)
    assert not sides_known(Lineup("X", rows_by_formation(plain, "4-4-2"), "4-4-2"))
    full = _eleven(ESPN["4-4-2"], places=False)
    assert sides_known(Lineup("X", rows_by_formation(full, "4-4-2"), "4-4-2"))
    assert not sides_known(Lineup("X", [[p] for p in full]))


def test_a_side_with_no_striker_is_said_without_one():
    xi = Lineup("Rōnin FC", rows_by_formation(
        _eleven("G LB CD-L CD-R RB LM CM-L CM CM-R AM RM", places=False), "4-6-0"), "4-6-0")
    text = elevens_text(Match(1, "FT", "Rōnin FC", "X", 1, 0, home_lineup=xi))
    assert "; y en el centro del campo, " in text and "arriba" not in text
