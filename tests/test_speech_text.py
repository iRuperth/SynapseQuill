"""Where one spoken sentence ends: what is read out from the data is slipped in
between the narrator's sentences, so everything has to agree on what one is."""

from pipeline import speech_text


def test_taken_apart_and_put_back_it_is_the_same_text():
    text = ("Resumen del partido.\n\nAl 5, G. Nolla marca, ¡GOOOL! y pone el 1-0. \n\n"
            "¿Qué tal? ¡Suscríbete!")
    sentences, gaps = speech_text.split(text)
    assert "".join(s + g for s, g in zip(sentences, gaps, strict=True)) == text


def test_a_shout_does_not_end_a_sentence_that_goes_on():
    sentences, _ = speech_text.split("la manda al fondo, ¡GOOOL! y el marcador queda 0-2. "
                                     "Al minuto 67 cabecea al palo.")
    assert sentences == ["la manda al fondo, ¡GOOOL! y el marcador queda 0-2.",
                         "Al minuto 67 cabecea al palo."]


def test_the_full_stop_of_a_score_is_not_an_initial():
    """"0-1. Al minuto 30" was one sentence, because "1." looked like "G."."""
    assert speech_text.split("pasa a 0-1. Al minuto 30 amarilla.")[0] == [
        "pasa a 0-1.", "Al minuto 30 amarilla."]
    assert speech_text.split("Marca G. Nolla. Y otro de S. Louah.")[0] == [
        "Marca G. Nolla.", "Y otro de S. Louah."]


def test_the_first_sentence_ends_where_the_second_begins():
    text = "Resumen del partido entre el Getafe y el Ajax.\n\nAl 5 marca X."
    assert text[speech_text.first_end(text):] == "Al 5 marca X."
    assert speech_text.first_end("Una sola frase.") == len("Una sola frase.")


def test_a_reserve_side_is_not_an_initial():
    """"…y la Real Sociedad B." ends the opening line; "marca G." does not end
    anything."""
    text = "Resumen del partido entre el Mirandés y la Real Sociedad B. Este es el once."
    assert speech_text.split(text)[0] == [
        "Resumen del partido entre el Mirandés y la Real Sociedad B.", "Este es el once."]
    assert speech_text.split("Entran Josimar Quintero, G. Nolla y N. Louah. Sigue 1-0.")[0] == [
        "Entran Josimar Quintero, G. Nolla y N. Louah.", "Sigue 1-0."]
    assert speech_text.split("G. Nolla marca. J. M. García asiste.")[0] == [
        "G. Nolla marca.", "J. M. García asiste."]
    assert speech_text.split("¡GOOOL! Marca B. Díaz. Entra C. Ballbe por J. Brigido.")[0] == [
        "¡GOOOL!", "Marca B. Díaz.", "Entra C. Ballbe por J. Brigido."]


def test_a_match_keeps_its_seed_and_two_matches_differ():
    assert speech_text.seed_of("laliga-401882772") == speech_text.seed_of("laliga-401882772")
    seeds = {speech_text.seed_of(f"laliga-{n}") % 4 for n in range(401882760, 401882780)}
    assert seeds == {0, 1, 2, 3}
