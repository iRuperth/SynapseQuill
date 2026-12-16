"""Microsoft's voice first, always — and a free one behind it when it refuses.

On 10 October 2026 Edge-TTS began answering every synthesis from Europe with a
bare 403. Nothing on our side got past it: the client was already the latest,
the clock was right, a current Edge version in the headers changed nothing. And
with no second voice, synthesize() raised, the match was marked seen, and four
finished matches got no video while the scheduler carried on as if healthy.

gTTS is the next free voice, so it stands behind whatever engine the profile
names. The tests pin the ORDER as much as the fallback: the configured engine
is asked first on every call, so the channel gets its own voice back the moment
Edge answers again, with nobody touching a setting.
"""

from types import SimpleNamespace

import pytest

from pipeline import voice_generator as vg

_CUES = [{"start": 0.0, "end": 1.0, "text": "Hola.",
          "granularity": "SentenceBoundary"}]


def _cfg(tmp_path, provider="edge"):
    return SimpleNamespace(
        IMAGE_DIR=tmp_path / "images", TTS_PROVIDER=provider,
        TTS_VOICE="es-ES-AlvaroNeural", TTS_RATE="+16%", TTS_PITCH="+8Hz",
        TTS_MODEL="eleven_multilingual_v2", LANGUAGE="es")


def _engines(monkeypatch, fail: set):
    calls = []
    monkeypatch.setattr(vg.time, "sleep", lambda s: calls.append(f"wait {s}"))

    def _make(name):
        def _engine(*args, **kwargs):
            calls.append(name)
            if name in fail:
                raise RuntimeError(f"{name} said 403")
            return [dict(c) for c in _CUES]
        return _engine
    monkeypatch.setattr(vg, "_edge", _make("edge"))
    monkeypatch.setattr(vg, "_gtts", _make("gtts"))
    monkeypatch.setattr(vg, "_elevenlabs", _make("elevenlabs"))
    return calls


def test_edge_answers_and_gtts_is_never_asked(tmp_path, monkeypatch):
    calls = _engines(monkeypatch, fail=set())
    _, subs = vg.synthesize(_cfg(tmp_path), "Hola.")
    assert calls == ["edge"]
    assert subs[0]["text"] == "Hola."


def test_edge_refuses_and_gtts_takes_the_video(tmp_path, monkeypatch):
    calls = _engines(monkeypatch, fail={"edge"})
    _, subs = vg.synthesize(_cfg(tmp_path), "Hola.")
    assert calls == ["edge", "wait 10", "edge", "wait 30", "edge", "wait 90", "edge", "gtts"]
    assert subs, "the fallback must still give the video its subtitles"


def test_a_blip_is_waited_out_and_edge_keeps_the_video(tmp_path, monkeypatch):
    """Girona 0-3 Alavés and Reus FC Reddis 1-2 Real Sociedad went out in gTTS's
    voice when Edge answered nothing for a few minutes: it is asked again."""
    calls = _engines(monkeypatch, fail=set())
    answers = iter([RuntimeError("No audio was received"), None])

    def _edge(*a, **k):
        calls.append("edge")
        error = next(answers)
        if error:
            raise error
        return [dict(c) for c in _CUES]
    monkeypatch.setattr(vg, "_edge", _edge)
    vg.synthesize(_cfg(tmp_path), "Hola.")
    assert calls == ["edge", "wait 10", "edge"]


def test_edge_is_asked_again_on_the_next_call(tmp_path, monkeypatch):
    """No memory of the outage: a recovered Edge wins the very next video."""
    calls = _engines(monkeypatch, fail={"edge"})
    vg.synthesize(_cfg(tmp_path), "Hola.")
    monkeypatch.setattr(vg, "_edge", lambda *a, **k: calls.append("edge") or _CUES)
    vg.synthesize(_cfg(tmp_path), "Hola.")
    assert calls == ["edge", "wait 10", "edge", "wait 30", "edge", "wait 90", "edge", "gtts", "edge"]


def test_every_voice_down_still_raises(tmp_path, monkeypatch):
    """Silence is not a video: with no voice at all the match must stay failed."""
    calls = _engines(monkeypatch, fail={"edge", "gtts"})
    with pytest.raises(RuntimeError, match="gtts"):
        vg.synthesize(_cfg(tmp_path), "Hola.")
    assert calls == ["edge", "wait 10", "edge", "wait 30", "edge", "wait 90", "edge", "gtts"]


def test_elevenlabs_falls_back_to_gtts_too(tmp_path, monkeypatch):
    calls = _engines(monkeypatch, fail={"elevenlabs"})
    vg.synthesize(_cfg(tmp_path, provider="elevenlabs"), "Hola.")
    assert calls == ["elevenlabs", "wait 10", "elevenlabs", "wait 30", "elevenlabs",
                     "wait 90", "elevenlabs", "gtts"]


def test_gtts_configured_is_not_tried_twice(tmp_path, monkeypatch):
    calls = _engines(monkeypatch, fail={"gtts"})
    with pytest.raises(RuntimeError):
        vg.synthesize(_cfg(tmp_path, provider="gtts"), "Hola.")
    assert calls == ["gtts"]


@pytest.mark.parametrize("rate,tempo", [
    ("+16%", 1.16), ("+0%", 1.0), ("-10%", 0.9), ("+300%", 2.0), ("junk", 1.0)])
def test_profile_rate_becomes_an_atempo_factor(rate, tempo):
    assert vg._rate_to_tempo(rate) == pytest.approx(tempo)
