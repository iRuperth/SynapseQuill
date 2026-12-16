"""Dora, the channel's voice since 16 December 2026: Kokoro, run on this Mac.

Edge refused again and again that evening, and a voice that lives on the same
machine as the scheduler has no service to refuse. These pin what Kokoro is
handed (espeak reads "0-3" and "GOL" wrong on its own), the shape of what it
gives back (a cue per sentence, where its audio sits), and that a local voice
that fails is not waited for before Google's stands in.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from core.voices import get
from pipeline import voice_generator as vg


def test_what_espeak_would_misread_is_handed_over_in_words():
    assert vg._for_kokoro("Y termina 0-3.") == "Y termina 0 a 3."
    assert vg._for_kokoro("Al 90+4, ¡GOL!") == "Al 90 más 4, ¡gol!"
    assert vg._for_kokoro("El VAR lo anula.") == "El var lo anula."
    assert vg._for_kokoro("Y nuestro embipí es Gabriel Jesus.") == \
        "Y nuestro embipí es Gabriel Jesus."


def test_a_sentence_opening_on_an_r_is_led_in_by_a_pause():
    """Dora opened every reel saying "esumen": cold on the R, it is lost."""
    assert vg._for_kokoro("Resumen del duelo entre el Real Zaragoza y el Barcelona.") == \
        "… Resumen del duelo entre el Real Zaragoza y el Barcelona."
    assert vg._for_kokoro("¡Remontada del Betis!") == "… ¡Remontada del Betis!"
    assert vg._for_kokoro("Barcelona ganó con autoridad.") == "Barcelona ganó con autoridad."
    assert vg._for_kokoro("Entra Fermín López por Raphinha.") == \
        "Entra Fermín López por Raphinha."


class _Kokoro:
    """Stands in for KPipeline: yields (graphemes, phonemes, audio) per chunk,
    half a second of tone per word."""

    def __init__(self):
        self.calls = []

    def __call__(self, text, voice, speed):
        self.calls.append((text, voice, speed))
        n = int(24000 * 0.5 * len(text.split()))
        yield text, "", (0.1 * np.sin(np.arange(n) / 10)).astype(np.float32)


def test_each_sentence_gets_a_cue_where_its_audio_sits(tmp_path, monkeypatch):
    kokoro = _Kokoro()
    monkeypatch.setitem(vg._KOKORO, "pipeline", kokoro)
    audio = tmp_path / "narration.mp3"
    cues = vg._kokoro("Y termina 0-3. Y nuestro embipí es Gabriel Jesus.", "ef_dora",
                      "+16%", audio, style="deportivo")
    assert [c["text"] for c in cues] == ["Y termina 0-3.", "Y nuestro embipí es Gabriel Jesus."]
    # "Y termina 0 a 3." is five words as said: 2.5 s, then a 0.08 s breath.
    assert cues[0]["start"] == 0 and cues[0]["end"] == pytest.approx(2.5)
    assert cues[1]["start"] == pytest.approx(2.58)
    assert {c["granularity"] for c in cues} == {"SentenceBoundary"}
    assert kokoro.calls[0] == ("Y termina 0 a 3.", "ef_dora", pytest.approx(1.16))
    assert audio.stat().st_size > 0


def test_a_local_voice_that_fails_is_not_waited_for(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(vg.time, "sleep", lambda s: calls.append(f"wait {s}"))

    def _broken(*a, **k):
        calls.append("kokoro")
        raise RuntimeError("model missing")
    monkeypatch.setattr(vg, "_kokoro", _broken)
    monkeypatch.setattr(vg, "_gtts", lambda *a, **k: calls.append("gtts") or [
        {"start": 0.0, "end": 1.0, "text": "Hola.", "granularity": "SentenceBoundary"}])
    cfg = SimpleNamespace(IMAGE_DIR=tmp_path / "images", TTS_PROVIDER="kokoro",
                          TTS_VOICE="ef_dora", TTS_RATE="+16%", TTS_PITCH="+0Hz",
                          TTS_STYLE="deportivo", LANGUAGE="es")
    _, subs = vg.synthesize(cfg, "Hola.")
    assert calls == ["kokoro", "gtts"]
    assert subs[0]["text"] == "Hola."


def test_the_kokoro_engine_is_asked_with_the_voice_and_its_style(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(vg, "_kokoro", lambda text, voice, rate, path, style="": seen.update(
        voice=voice, rate=rate, style=style) or [
        {"start": 0.0, "end": 1.0, "text": text, "granularity": "SentenceBoundary"}])
    cfg = SimpleNamespace(IMAGE_DIR=tmp_path / "images", TTS_PROVIDER="kokoro",
                          TTS_VOICE="ef_dora", TTS_RATE="+16%", TTS_PITCH="+0Hz",
                          TTS_STYLE="deportivo", LANGUAGE="es")
    vg.synthesize(cfg, "Hola.")
    assert seen == {"voice": "ef_dora", "rate": "+16%", "style": "deportivo"}


def test_both_dora_presets():
    sporty, plain = get("es_dora"), get("es_dora_normal")
    assert (sporty["provider"], sporty["voice"], sporty["style"]) == ("kokoro", "ef_dora",
                                                                     "deportivo")
    assert (plain["provider"], plain["voice"], plain.get("style", "")) == ("kokoro",
                                                                          "ef_dora", "")
