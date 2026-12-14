"""Falling back to the reserve voice must reach a human, once a day.

The gTTS fallback kept the channel publishing through Edge's 403s, and that is
exactly what hid them: from 10 October every reel went out in a voice the
channel never chose, the log said so once per video, and nobody heard about it
until the channel's owner noticed the wrong voice weeks later.
"""

import os
import subprocess
import time
from types import SimpleNamespace

from pipeline import voice_generator as vg


def _calls(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args))
    return calls


def test_the_first_fallback_notifies(tmp_path, monkeypatch):
    calls = _calls(monkeypatch)
    vg._alert_fallback(SimpleNamespace(OUTPUT_DIR=tmp_path), "edge", "gtts")
    assert len(calls) == 1 and "voz de reserva" in calls[0][-1]
    assert (tmp_path / ".voice_fallback_notified").exists()


def test_it_says_so_once_a_day_not_once_a_video(tmp_path, monkeypatch):
    calls = _calls(monkeypatch)
    cfg = SimpleNamespace(OUTPUT_DIR=tmp_path)
    for _ in range(5):
        vg._alert_fallback(cfg, "edge", "gtts")
    assert len(calls) == 1


def test_a_day_later_it_says_so_again(tmp_path, monkeypatch):
    calls = _calls(monkeypatch)
    stamp = tmp_path / ".voice_fallback_notified"
    stamp.touch()
    old = time.time() - 25 * 3600
    os.utime(stamp, (old, old))
    vg._alert_fallback(SimpleNamespace(OUTPUT_DIR=tmp_path), "edge", "gtts")
    assert len(calls) == 1


def test_an_alert_that_cannot_be_sent_never_costs_the_video(monkeypatch):
    def _boom(*args, **kwargs):
        raise OSError("no osascript here")
    monkeypatch.setattr(subprocess, "run", _boom)
    vg._alert_fallback(SimpleNamespace(), "edge", "gtts")      # no OUTPUT_DIR either
