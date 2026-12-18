"""The words a fan searches for a match: "resumen" and the two clubs, and
"penaltis" when it went to a shoot-out ("resumen cartagena sevilla", "sevilla
cartagena penaltis" in YouTube's own suggestions)."""

from pipeline import narrator
from pipeline.match_monitor import Match


def _match(**kw):
    return Match(**{**dict(fixture_id="copadelrey-401938086", status="FT", home="CE Europa",
                           away="Málaga", home_goals=1, away_goals=0,
                           competition="Spanish Copa del Rey"), **kw})


def test_resumen_is_the_last_hashtag():
    tags = narrator.build_tags(_match())
    assert tags[0] == "#Shorts" and tags[-1] == "#Resumen" and len(tags) == 5


def test_the_description_opens_on_resumen_and_the_match(monkeypatch):
    monkeypatch.setattr(narrator, "call_llm", lambda *a, **k:
                        '{"title": "Duelo intenso, CE Europa 1-0 Málaga", '
                        '"description": "El CE Europa ganó con un gol de cabeza."}')
    meta = narrator.youtube_metadata(_match())
    assert meta["description"].startswith("Resumen del CE Europa 1-0 Málaga · ")
    assert meta["description"].endswith("El CE Europa ganó con un gol de cabeza.")


def test_a_shootout_is_spelt_out():
    m = _match(status="PEN", home="FC Cartagena", away="Sevilla", home_goals=1, away_goals=1,
               home_pens=0, away_pens=2)
    assert narrator._summary_lead(m).startswith(
        "Resumen del FC Cartagena 1-1 Sevilla (0-2 en penaltis)")


def test_the_call_to_action_says_subscribe(monkeypatch):
    """On YouTube the button says "Suscribirse"; "follow" is another platform's word.
    The goodbye is written from the data, and the narrator is asked for none."""
    from pipeline.closing_speech import _INVITE
    assert all("suscríbete" in said.lower() and "síguenos" not in said.lower()
               for said in _INVITE)
    asked = {}
    monkeypatch.setattr(narrator, "call_llm",
                        lambda messages, **k: asked.setdefault("m", messages) and "ok")
    narrator.narrate(_match())
    system = asked["m"][0]["content"]
    assert "NO call to action" in system and "síguenos" not in system
