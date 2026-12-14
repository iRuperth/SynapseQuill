"""Each scene of a reel must come up when the voice gets there.

The narration is generated, so the only clock is the TTS cues. Every goal and
card is anchored on a mention of its player, and the mention that counts is not
always the first: an assist names the next scorer before he scores, and Edge
returned the stats line and the closing question as ONE cue, which put the call
to action over the stats it was meant to follow.
"""

from pipeline.match_monitor import Card, Goal, Match
from pipeline.scene_timeline import build, events_in_order


def _cues(*sentences, words_per_second=3.0):
    out, t = [], 0.0
    for s in sentences:
        d = len(s.split()) / words_per_second
        out.append({"start": t, "end": t + d, "text": s})
        t += d + 0.2
    return out, t


def _match(goals=(), cards=(), hg=0, ag=0):
    return Match(fixture_id=1, status="FT", home="Barcelona", away="Levante",
                 home_goals=hg, away_goals=ag, goals=list(goals), cards=list(cards))


YAMAL = Goal("Lamine Yamal", "Barcelona", "20", "Normal Goal")
RAPHINHA = Goal("Raphinha", "Barcelona", "70", "Normal Goal")


def _scene(scenes, player):
    return next(s for s in scenes if s.event is not None and s.event.player == player)


def test_scenes_cover_the_reel_end_to_end_in_order():
    subs, total = _cues("¡Partidazo del Barcelona ante el Levante!",
                        "En el 20, Lamine Yamal se perfila y ¡GOL!",
                        "Y termina dos a cero.", "¿Qué les pareció? ¡Comenten y síguenos!")
    scenes = build(_match([YAMAL, RAPHINHA], hg=2), subs, total)
    assert [s.kind for s in scenes] == ["hook", "goal", "goal", "final", "outro"]
    assert scenes[0].start == 0.0 and scenes[-1].end == total
    assert all(a.end == b.start and a.start < a.end
               for a, b in zip(scenes, scenes[1:], strict=False))


def test_an_assist_mention_does_not_pull_the_next_goal_forward():
    """Raphinha assists Yamal's goal and scores later himself: his scene must
    start at HIS goal, not at the assist."""
    subs, total = _cues(
        "¡Qué partido!",
        "En el 20, tras la asistencia de Raphinha, Lamine Yamal la clava, ¡GOL!",
        "Pasan los minutos y el partido se calma en el centro del campo sin ocasiones.",
        "Y en el 70 aparece Raphinha, que define cruzado, ¡GOLAZO!",
        "Y termina dos a cero.", "¡Síguenos!")
    scenes = build(_match([YAMAL, RAPHINHA], hg=2), subs, total)
    raph = _scene(scenes, "Raphinha")
    goal_line = subs[3]
    assert goal_line["start"] - 0.5 <= raph.start <= goal_line["end"]


def test_the_ball_lands_on_the_shout():
    subs, total = _cues("Arranca el partido.",
                        "En el 20, Lamine Yamal recibe, recorta, se perfila y ¡GOL!",
                        "Y termina uno a cero.", "¡Síguenos!")
    yamal = _scene(build(_match([YAMAL], hg=1), subs, total), "Lamine Yamal")
    line = subs[1]
    assert line["end"] - 0.6 <= yamal.impact <= line["end"]
    assert yamal.score_before == (0, 0) and yamal.score_after == (1, 0)


def test_the_close_starts_at_the_question_even_inside_the_stats_cue():
    subs, total = _cues(
        "En el 20, Lamine Yamal marca, ¡GOL!",
        "Y termina uno a cero.",
        "Los números lo confirman: el Barcelona tuvo la posesión y disparó doce "
        "veces. ¿Les pareció justa la victoria?",
        "¡Déjanoslo saber en los comentarios y síguenos!")
    scenes = build(_match([YAMAL], hg=1), subs, total)
    final = next(s for s in scenes if s.kind == "final")
    outro = next(s for s in scenes if s.kind == "outro")
    stats = subs[2]
    assert final.start < stats["start"]
    # The question is the last five of the cue's words: the outro waits for it.
    assert outro.start > stats["start"] + (stats["end"] - stats["start"]) * 0.6


def test_an_event_the_voice_never_names_keeps_its_place():
    card = Card("Pepe", "Levante", "50", "Yellow")
    subs, total = _cues("Empieza el partido.", "En el 20, Lamine Yamal marca, ¡GOL!",
                        "Se juega en el centro del campo.",
                        "En el 70, Raphinha anota, ¡GOL!", "Y termina dos a cero.",
                        "¡Síguenos!")
    scenes = build(_match([YAMAL, RAPHINHA], [card], hg=2), subs, total)
    order = [s.event.player for s in scenes if s.event is not None]
    assert order == ["Lamine Yamal", "Pepe", "Raphinha"]


def test_events_follow_the_narrators_order():
    """Goals before cards at the same minute, stoppage time with its half."""
    g = Goal("A", "Barcelona", "45+2", "Normal Goal")
    c1 = Card("B", "Levante", "45", "Yellow")
    c2 = Card("C", "Levante", "46", "Yellow")
    assert [e.player for _, e in events_in_order(_match([g], [c2, c1], hg=1))] == ["A", "B", "C"]


def test_no_words_at_all_still_gives_a_whole_reel():
    """The gTTS fallback can come back without cues; the reel must still play."""
    scenes = build(_match([YAMAL], hg=1), [], 30.0)
    assert [s.kind for s in scenes] == ["hook", "goal", "final", "outro"]
    assert scenes[-1].end == 30.0 and all(s.start < s.end for s in scenes)


def test_a_goal_scene_opens_on_the_pass_the_voice_describes_first():
    """'Alberto Moleiro lanza la contra y Tani Oluwaseyi define': the scene (and
    its drawn assist) starts on the assister, not seconds later on the scorer."""
    goal = Goal("Tani Oluwaseyi", "Levante", "7", "Normal Goal",
                "Goal! Barcelona 0, Levante 1. Tani Oluwaseyi (Levante) left footed shot "
                "from the left side of the box to the high centre of the goal. Assisted "
                "by Alberto Moleiro following a fast break.")
    subs, total = _cues("¡Qué partido entre el Barcelona y el Levante, señoras y señores!",
                        "Alberto Moleiro lanza la contra por la izquierda, corre y corre "
                        "y Tani Oluwaseyi define con la izquierda, ¡GOL!",
                        "Y termina cero a uno.", "¡Síguenos!")
    scene = _scene(build(_match([goal], ag=1), subs, total), "Tani Oluwaseyi")
    assert scene.start <= subs[1]["start"] + 0.1


def test_a_red_card_lands_on_the_word_roja():
    """The sending-off hits (flash, shake, shockwave) as the narrator says it."""
    red = Card("Fermín López", "Barcelona", "75", "Red")
    subs, total = _cues("¡Qué partido entre el Barcelona y el Levante, señoras y señores!",
                        "Pero en el 75, tras una entrada terrible, roja directa para "
                        "Fermín López, ¡a la calle!",
                        "Y termina cero a cero.", "¡Síguenos!")
    scene = _scene(build(_match(cards=[red]), subs, total), "Fermín López")
    line = subs[1]
    words = line["text"].split()
    said = line["start"] + (line["end"] - line["start"]) * words.index("roja") / len(words)
    assert scene.start < scene.impact and abs(scene.impact - said) < 0.6


def test_a_yellow_card_has_no_hit():
    yellow = Card("Pepe", "Levante", "30", "Yellow")
    subs, total = _cues("¡Qué partido entre el Barcelona y el Levante, señoras y señores!",
                        "En el 30, Pepe ve la amarilla.", "Y termina cero a cero.",
                        "¡Síguenos!")
    assert _scene(build(_match(cards=[yellow]), subs, total), "Pepe").impact is None


def _word_cues(*sentences, per_word=0.3):
    """Subtitle lines as word boundaries give them: each with its words' times."""
    out, t = [], 0.0
    for sentence in sentences:
        words = []
        for w in sentence.split():
            words.append({"start": t, "end": t + per_word, "text": w})
            t += per_word
        out.append({"start": words[0]["start"], "end": words[-1]["end"], "text": sentence,
                    "words": words})
        t += 0.3
    return out, t


def test_an_assist_mention_never_starts_the_assisters_own_goal():
    """Real Madrid 5-0 Osasuna: "…tras la asistencia de Arda Güler, y duplica la
    ventaja, ¡GOOOL!" anchored Güler's OWN goal (the 3-0) on that assist, and
    its passes and shot played eleven seconds before the voice got there. Each
    goal must land on its own shout, and the pass leave on its own sentence's
    mention of the assister — not on Güler fouled in the sentence before."""
    rosier = Card("Valentín Rosier", "Osasuna", "27", "Yellow")
    silva = Goal("Bernardo Silva", "Real Madrid", "51", "Normal Goal",
                 "Goal! Real Madrid 2, Osasuna 0. Bernardo Silva (Real Madrid) left footed shot "
                 "from very close range to the high centre of the goal. Assisted by Arda Güler.")
    guler = Goal("Arda Güler", "Real Madrid", "69", "Normal Goal",
                 "Goal! Real Madrid 3, Osasuna 0. Arda Güler (Real Madrid) left footed shot from "
                 "outside the box to the bottom right corner. Assisted by Jude Bellingham with a "
                 "through ball.")
    subs, total = _word_cues(
        "¡Qué noche en el Bernabéu entre el Real Madrid y Osasuna, señoras y señores!",
        "Apenas cuatro minutos después, Valentín Rosier ve la tarjeta amarilla por una falta "
        "sobre Arda Güler.",
        "Al minuto 51, Bernardo Silva, a quemarropa y con la izquierda, remata al alto centro "
        "de la portería tras la asistencia de Arda Güler, y duplica la ventaja, ¡GOOOL!",
        "Al minuto 69 el equipo blanco avanza al límite: Arda Güler, de zurda, dispara desde "
        "fuera del área y besa la esquina derecha, gracias al pase filtrado de Jude Bellingham, "
        "y el marcador se dispara a 3-0, ¡GOOOL!",
        "Y termina dos a cero.", "¡Síguenos!")
    m = Match(fixture_id=1, status="FT", home="Real Madrid", away="Osasuna", home_goals=2,
              away_goals=0, goals=[silva, guler], cards=[rosier])
    scenes = build(m, subs, total)
    shout = [s["words"][-1]["start"] for s in subs[2:4]]
    s_scene, g_scene = _scene(scenes, "Bernardo Silva"), _scene(scenes, "Arda Güler")
    assert s_scene.impact == shout[0] and g_scene.impact == shout[1]
    assert subs[2]["start"] - 0.3 <= s_scene.start and s_scene.pass_at >= subs[2]["start"]
    assert g_scene.start >= subs[3]["start"] - 0.3
