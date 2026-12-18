"""The elevens, read out line by line.

Twenty-two names, so nothing here is left to the model: the passage is built
from the data, joins the script after it has been checked, and the reel lights
each shirt on its player's name.
"""

import pytest

from agents.guardrail import facts_check
from pipeline import narrator
from pipeline.data_sources.espn import _shirt_name
from pipeline.lineup_speech import _of_team, elevens_text, said_name, with_elevens
from pipeline.lineups import rows_by_formation
from pipeline.match_monitor import Card, Goal, Lineup, Match, Player
from pipeline.scene_timeline import build


def _xi(team, formation, squad):
    """A squad written "Name/POS", the surname as the shirt's label."""
    players = []
    for i, entry in enumerate(squad.split(", "), 1):
        name, position = entry.split("/")
        players.append(Player(name, name.split()[-1], str(i), position))
    return Lineup(team, rows_by_formation(players, formation), formation)


MADRID = _xi("Real Madrid", "4-3-3", "Thibaut Courtois/G, Dani Carvajal/RB, Álvaro Carreras/LB, "
             "Aurélien Tchouaméni/CM, Dean Huijsen/CD-L, Éder Militão/CD-R, Fede Valverde/RM, "
             "Jude Bellingham/LM, Kylian Mbappé/F, Franco Mastantuono/RF, Vinícius Júnior/LF")
REAL = _xi("Real Sociedad", "4-2-3-1", "Álex Remiro/G, Jon Aramburu/RB, Sergio Gómez/LB, "
           "Beñat Turrientes/LM, Igor Zubeldia/CD-R, Duje Caleta-Car/CD-L, Takefusa Kubo/AM-R, "
           "Jon Gorrotxategi/RM, Mikel Oyarzabal/F, Brais Méndez/AM, Ander Barrenetxea/AM-L")


def _match(**kw):
    return Match(1, "FT", "Real Madrid", "Real Sociedad", 1, 0, **{**dict(
        goals=[Goal("Kylian Mbappé", "Real Madrid", "20", "Normal Goal")],
        cards=[Card("Igor Zubeldia", "Real Sociedad", "33", "Yellow")],
        home_lineup=MADRID, away_lineup=REAL), **kw})


HOOK = "¡Noche grande en el Bernabéu entre el Real Madrid y la Real Sociedad!"
BODY = ("Al minuto 20, Kylian Mbappé la cruza con la derecha, ¡GOOOL! En el 33, amarilla para "
        "Igor Zubeldia. Termina 1-0, un triunfo muy trabajado. ¿Qué les pareció el partidazo? "
        "¡Comenten y síguenos!")


def test_the_elevens_are_told_by_lines_and_without_numbers():
    text = elevens_text(_match())
    assert text.startswith(
        "Este es el once inicial del Real Madrid: en la portería, Courtois; en defensa, Carreras, "
        "Huijsen, Militão y Carvajal; en el centro del campo, Bellingham, Tchouaméni y "
        "Valverde; y arriba, Júnior, Mbappé y Mastantuono. Y este es el once inicial de la Real Sociedad:")
    assert "en el centro del campo, Turrientes y Gorrotxategi; en la mediapunta, " \
           "Barrenetxea, Méndez y Kubo; y arriba, Oyarzabal." in text
    assert not any(c.isdigit() for c in text)


def test_the_lines_the_screen_names_are_the_ones_the_voice_tells():
    from pipeline.lineup_speech import LINE_SHOWN, lines_of
    assert [(line, len(who)) for line, who in lines_of(MADRID)] == [
        ("G", 1), ("D", 4), ("M", 3), ("F", 3)]
    assert [LINE_SHOWN[line] for line, _ in lines_of(REAL)] == [
        "PORTERÍA", "DEFENSA", "CENTRO DEL CAMPO", "MEDIAPUNTA", "ATAQUE"]
    assert [p.label for p in dict(lines_of(REAL))["A"]] == ["Barrenetxea", "Méndez", "Kubo"]
    plain = Lineup("Real Madrid", MADRID.rows)                  # no formation reported
    assert lines_of(plain) == []


def test_a_side_without_a_formation_is_a_plain_list():
    """The Catalan sources give eleven names. "En defensa" would be a guess."""
    xi = Lineup("Rōnin FC", [[Player(n, n)] for n in (
        "V. Rodríguez", "Cárdenas", "D. Ares", "Josimar Quintero", "S. Louah", "N. Louah")])
    text = elevens_text(Match(1, "FT", "Rōnin FC", "San Lorenzo", 1, 0, home_lineup=xi))
    assert text == ("Este es el once inicial del Rōnin FC: Rodríguez, Cárdenas, Ares, Josimar Quintero, "
                    "S Louah y N Louah.")


def test_an_initial_is_never_read_out_when_there_is_a_name():
    marcos = Player("Marcos Fernández", "M. Fernández")
    assert said_name(marcos, [marcos]) == "Marcos Fernández"


@pytest.mark.parametrize("team, said", [
    ("Espanyol", "del Espanyol"), ("Celta Vigo", "del Celta de Vigo"), ("Spain", "de España"),
    ("Real Sociedad", "de la Real Sociedad"), ("Las Palmas", "de Las Palmas"),
])
def test_a_team_takes_the_article_a_commentator_gives_it(team, said):
    assert _of_team(team) == said


@pytest.mark.parametrize("athlete, shirt", [
    ({"displayName": "Thibaut Courtois", "lastName": "Courtois"}, "Courtois"),
    ({"displayName": "Luiz Júnior", "lastName": "Júnior"}, "Luiz Júnior"),
    ({"displayName": "Vinícius Júnior"}, "Vinícius Júnior"),
    ({"displayName": "Pedro Felipe ", "lastName": ""}, "Pedro Felipe"),
    ({"displayName": "Peque", "lastName": "Fernández"}, "Peque"),
    ({"displayName": "Frenkie de Jong", "lastName": "de Jong"}, "de Jong"),
])
def test_a_player_goes_by_the_name_he_is_known_by(athlete, shirt):
    assert _shirt_name(athlete) == shirt


def test_the_passage_follows_the_line_that_presents_the_match():
    """Whatever the narrator says before the first event comes after the elevens."""
    told = with_elevens(f"{HOOK} Había ganas de fútbol. {BODY}", _match())
    before, after = told.split(elevens_text(_match()))
    assert before.strip() == HOOK
    assert after.strip() == f"Había ganas de fútbol. {BODY}"


def test_an_opening_that_names_the_star_still_comes_first():
    hook = "¡Kylian Mbappé decide en el Bernabéu!"
    assert with_elevens(f"{hook} {BODY}", _match()).startswith(f"{hook}\n\nEste es el once")


def test_an_initial_does_not_split_a_sentence():
    m = _match(goals=[Goal("G. Nolla", "Real Madrid", "12", "Normal Goal")], cards=[])
    told = with_elevens("¡Goleada! El delantero G. Nolla abre el marcador. Termina 1-0.", m)
    assert told.endswith("El delantero G. Nolla abre el marcador. Termina 1-0.")


def test_without_elevens_the_script_is_left_alone():
    assert with_elevens(BODY, _match(home_lineup=None, away_lineup=None)) == BODY


def _cues(text, words_per_second=3.2):
    out, t = [], 0.0
    for w in text.split():
        out.append({"start": t, "end": t + 1 / words_per_second, "text": w})
        t = out[-1]["end"]
    return [{"start": 0.0, "end": t, "text": text, "words": out}], t


def test_each_shirt_lights_up_on_its_name_and_the_match_starts_after():
    """The passage names the scorer and the man booked. Neither scene may open
    there: the goal comes when the voice tells the goal."""
    told = with_elevens(f"{HOOK} {BODY}", _match())
    subs, total = _cues(told)
    words = subs[0]["words"]
    when = {w["text"].strip(".,;:"): w["start"] for w in reversed(words)}
    scenes = build(_match(), subs, total)
    assert [s.kind for s in scenes] == ["hook", "lineup", "lineup", "goal", "card", "final",
                                        "outro"]
    home, away = scenes[1:3]
    assert len(home.named) == len(away.named) == 11 and None not in home.named + away.named
    assert home.named == sorted(home.named) and away.named == sorted(away.named)
    assert home.named[0] == when["Courtois"] and away.named[0] == when["Remiro"]
    assert away.named[-1] == when["Oyarzabal"] < away.end
    shout = next(w["start"] for w in words if "GOOOL" in w["text"])
    assert scenes[3].start > away.named[-1] and scenes[3].impact == shout


def test_a_name_the_engine_splits_in_two_does_not_lose_the_rest():
    told = with_elevens(f"{HOOK} {BODY}", _match()).replace("Caleta-Car", "Caleta Car")
    subs, total = _cues(told)
    away = build(_match(), subs, total)[2]
    assert len(away.named) == 11 and away.named == sorted(away.named)


def test_the_narrator_leaves_the_elevens_and_the_statistics_alone(monkeypatch):
    stats = {t: {"possession": 60.0, "shots": 15, "shots_on": 4, "corners": 6}
             for t in ("Real Madrid", "Real Sociedad")}
    asked = {}
    monkeypatch.setattr(narrator, "call_llm",
                        lambda messages, **k: asked.setdefault("m", messages) and "ok")
    narrator.narrate(_match(stats=stats))
    system, user = (m["content"] for m in asked["m"])
    assert "Do NOT mention line-ups" in system and "Do NOT recite any statistic" in system
    assert "possession" not in user and "Courtois" not in user
    # The judge and the written texts still have them.
    assert "60% possession" in narrator._facts_block(_match(stats=stats))


def test_the_final_card_stays_up_long_enough_to_read_its_statistics():
    stats = {t: {"possession": 50.0, "shots": 9} for t in ("Real Madrid", "Real Sociedad")}
    told = with_elevens(f"{HOOK} {BODY}", _match())

    def closing(match, text):
        return [round(s.end - s.start, 2) for s in build(match, *_cues(text))[-2:]]
    longer = told + " Y si lo viviste con nosotros, deja tu like para más resúmenes."
    assert closing(_match(stats=stats), longer)[0] == 5.0 > closing(_match(), longer)[0]
    # With a short goodbye the question keeps its own three seconds or so.
    assert closing(_match(stats=stats), told)[0] < 5.0


def test_the_stored_narration_passes_the_check_on_its_own():
    """The passage is added after the check, and the record keeps the script
    without it, so a later re-check reads what the model wrote."""
    assert facts_check(_match(venue="Bernabéu"), f"{HOOK} {BODY}") == {"ok": True, "issues": []}


@pytest.fixture
def generate(monkeypatch, tmp_path):
    """run_match with every service replaced: returns what was sent to the
    voice, given how long the voice takes with and without the elevens."""
    from types import SimpleNamespace

    import agents.guardrail as guardrail
    import pipeline.runner as runner
    import pipeline.text_polish as text_polish
    import pipeline.video_assembler as assembler
    import pipeline.voice_generator as voice

    def run(with_xi, without, language="es", squeezed=None, squeezed_secs=None, secs=None):
        cfg = SimpleNamespace(LANGUAGE=language, system_preamble="", LLM_PROVIDER="x",
                              JUDGE_PROVIDER="x", JUDGE_MODEL="x", AUTO_UPLOAD=False,
                              CONTENT_DIR=tmp_path, IMAGE_DIR=tmp_path, YOUTUBE_PRIVACY="private",
                              get_secret=lambda *a: None)
        spoken, drafts = [], []
        ok = {"passed": True, "ok": True, "issues": [], "facts": {"ok": True, "issues": []}}
        monkeypatch.setattr(runner, "BrandProfile", lambda _id: cfg)
        monkeypatch.setattr(runner, "narrate",
                            lambda *a, **k: drafts.append(1) or (
                                f"{HOOK} {squeezed}" if squeezed and len(drafts) > 1
                                else f"{HOOK} {BODY}"))
        monkeypatch.setattr(runner, "youtube_metadata",
                            lambda *a, **k: {"title": "Real Madrid 1-0 Real Sociedad",
                                             "description": ""})
        monkeypatch.setattr(guardrail, "verify", lambda *a, **k: ok)
        monkeypatch.setattr(text_polish, "polish", lambda text, **k: text)
        monkeypatch.setattr(assembler, "reel_background", lambda cfg: "brand")
        monkeypatch.setattr(assembler, "assemble", lambda *a, **k: tmp_path / "v.mp4")
        monkeypatch.setattr(voice, "synthesize",
                            lambda cfg, text, **k: spoken.append(text) or (tmp_path / "a", []))
        monkeypatch.setattr(runner, "_audio_seconds",
                            lambda _p: secs(spoken[-1]) if secs
                            else squeezed_secs if squeezed and squeezed[:20] in spoken[-1]
                            else with_xi if "Este es el once" in spoken[-1] else without)
        return runner.run_match("x", _match()), spoken, len(drafts)
    return run


def test_the_elevens_are_read_out_and_not_stored_as_the_models_words(generate):
    result, spoken, _ = generate(125.0, 106.0)
    assert len(spoken) == 1 and "en la portería, Courtois" in spoken[0]
    assert result["elevens_read_out"] and result["audio_seconds"] == 125.0
    assert result["narration"] == f"{HOOK} {BODY}"


def test_a_voice_that_runs_over_is_squeezed_before_the_elevens_go(generate):
    """FC Cartagena 1-1 Sevilla went out without its elevens, dropped at 217 s
    in front of a 142-second script. The script is squeezed first."""
    result, spoken, drafts = generate(190.0, 171.0, squeezed="Al 20, gol de Mbappé. "
                                      "Termina 1-0.", squeezed_secs=150.0)
    assert all("Este es el once" in s for s in spoken)
    assert result["elevens_read_out"] and result["audio_seconds"] == 150.0
    assert drafts == 2


def test_the_elevens_are_never_dropped(generate):
    """Even when no squeeze brings the voice under 2:59, the elevens are read."""
    import pipeline.runner as runner
    result, spoken, drafts = generate(190.0, 171.0)
    assert all("Este es el once" in s for s in spoken)
    assert result["elevens_read_out"]
    assert drafts == 1 + runner._DURATION_MAX_ATTEMPTS


def test_the_passage_is_spanish_so_another_language_goes_without(generate):
    _, spoken, _ = generate(125.0, 106.0, language="en")
    assert spoken == [f"{HOOK} {BODY}"]



def test_the_goodbye_is_the_reels_own_and_a_booking_is_told_once(generate):
    """The narrator here tells the booking and says goodbye itself, as it did
    before both were written from the data: neither is heard twice, and what is
    stored is still what the model wrote."""
    from pipeline.closing_speech import goodbye
    result, spoken, _ = generate(125.0, 106.0)
    assert spoken[0].count("Zubeldia") == 2                 # in his eleven, and booked
    assert "síguenos" not in spoken[0] and spoken[0].endswith(goodbye(_match()))
    assert result["narration"] == f"{HOOK} {BODY}"


def test_a_booking_the_narrator_left_out_is_read_from_the_data(generate, monkeypatch):
    monkeypatch.setitem(globals(), "BODY", "Al 20, gol de Mbappé. Termina 1-0.")
    result, spoken, _ = generate(125.0, 106.0)
    told = spoken[0]
    assert result["yellow_cards_read_out"]
    assert told.index("gol de Mbappé") < told.index("Igor Zubeldia") < told.index("Termina 1-0")
    assert "amarilla" in told[told.index("gol de Mbappé"):told.index("Termina 1-0")].lower()


def test_a_voice_that_runs_over_stops_reading_the_yellow_cards_before_any_goal_is_cut(
        generate, monkeypatch):
    """The yellow cards are counted on the opening card, so they are what a
    long reel gives up — after the changes and the MVP, before the script is
    rewritten shorter and the goals lose how they came."""
    monkeypatch.setitem(globals(), "BODY", "Al 20, gol de Mbappé. Termina 1-0.")
    result, spoken, drafts = generate(
        0, 0, secs=lambda text: 190.0 if "amarilla" in text.lower() else 170.0)
    assert drafts == 1 and result["audio_seconds"] == 170.0
    assert "gol de Mbappé" in spoken[-1] and "amarilla" not in spoken[-1].lower()
    assert result["cards_read_out"] and not result["yellow_cards_read_out"]


def test_a_sending_off_is_told_however_long_the_voice_runs(generate, monkeypatch):
    import pipeline.runner as runner
    monkeypatch.setitem(globals(), "BODY", "Al 20, gol de Mbappé. Termina 1-0.")
    sent_off = _match(cards=[Card("Igor Zubeldia", "Real Sociedad", "33", "Red")])
    monkeypatch.setitem(globals(), "_match", lambda **kw: sent_off)
    _, spoken, drafts = generate(0, 0, secs=lambda text: 190.0)
    assert drafts == 1 + runner._DURATION_MAX_ATTEMPTS
    assert all("expulsado Igor Zubeldia" in s for s in spoken)
