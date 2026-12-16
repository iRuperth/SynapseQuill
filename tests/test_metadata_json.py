"""A reply shaped as more than one JSON value must not cost a match its video.

youtube_metadata read the model's reply with json.loads(repair_json(raw)) and
then called .get() on the result. Handed a reply holding more than one JSON
value, repair_json returns them as a LIST — and the fallback chain's reasoning
model produces exactly that: a <think> block that quotes a brace, two drafts in
a row, the object wrapped in [...]. The AttributeError escaped run_match, so
Getafe 3-1 Sevilla got no video on 1 November because of how one reply was
shaped.

The answer is the LAST object in the reply — the rule the guardrail's judge
already lived by — and a reply holding no object at all means "no metadata",
which falls back to the scoreline rather than taking the match down with it.
"""

import pytest

from core.llm import json_object
from pipeline import narrator
from pipeline.match_monitor import Match

_ANSWER = '{"title": "Remontada, Getafe 3-1 Sevilla", "description": "Ganó el Getafe."}'
_PARSED = {"title": "Remontada, Getafe 3-1 Sevilla", "description": "Ganó el Getafe."}

SHAPES = [
    ("plain", _ANSWER),
    ("think block quoting a brace",
     '<think>Debo responder con {"title": ...} y nada más.</think>\n' + _ANSWER),
    ("two drafts, the last one wins", '{"title": "borrador", "description": "x"}\n' + _ANSWER),
    ("wrapped in a list", f"[{_ANSWER}]"),
    ("fenced", f"```json\n{_ANSWER}\n```"),
    ("prose before it", f"Aquí tienes el JSON:\n{_ANSWER}"),
]


@pytest.mark.parametrize("raw", [s[1] for s in SHAPES], ids=[s[0] for s in SHAPES])
def test_every_shape_yields_the_answer_object(raw):
    assert json_object(raw) == _PARSED


NO_OBJECT = [
    ("prose only", "No puedo ayudar con eso."),
    ("a bare list of strings", '["Getafe", "Sevilla"]'),
    ("thinking cut off by max_tokens", '<think>El título debería ser {"title'),
    ("empty", ""),
    ("none", None),
]


@pytest.mark.parametrize("raw", [s[1] for s in NO_OBJECT], ids=[s[0] for s in NO_OBJECT])
def test_a_reply_without_an_object_is_empty_not_a_crash(raw):
    assert json_object(raw) == {}


def _match():
    return Match(fixture_id="laliga-401882800", status="FT", home="Getafe",
                 away="Sevilla", home_goals=3, away_goals=1)


def test_youtube_metadata_survives_a_list_shaped_reply(monkeypatch):
    """The call that actually failed, end to end."""
    monkeypatch.setattr(narrator, "call_llm", lambda *a, **k: f"[{_ANSWER}]")
    meta = narrator.youtube_metadata(_match())
    assert "Getafe 3-1 Sevilla" in meta["title"]
    assert meta["description"] == "Resumen del Getafe 3-1 Sevilla. Ganó el Getafe."


def test_youtube_metadata_without_an_object_falls_back_to_the_match(monkeypatch):
    monkeypatch.setattr(narrator, "call_llm", lambda *a, **k: '["sin", "objeto"]')
    meta = narrator.youtube_metadata(_match())
    assert "3-1" in meta["title"]
    assert "3-1" in meta["description"]
