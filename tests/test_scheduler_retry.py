"""A match whose generation fails must be tried again, not counted as done.

poll_finished marks every match processed the moment it hands it over, which is
right for a match that then gets its reel and wrong for one that does not: when
run_match raised, the match — and every match queued behind it in the same
pass, never even tried — already counted as done, and no later pass looked at
it again. Getafe 3-1 Sevilla lost its video that way on 1 November, to one
malformed metadata reply; only a restart's catch-up sweep would ever have
reached it.

These tests pin the halves of the fix: a blip is retried, the matches behind a
failure are not lost, and a match that fails every time is given up after a few
attempts so it cannot hold the rest of the channel back forever. A run that
publishes as it goes is left alone, because retrying it could publish the same
match twice.
"""

import main


class _Cfg:
    """Minimal stand-in: cmd_scheduler only reads .id and .CONTENT_DIR."""

    def __init__(self, tmp_path):
        self.id = "laliga_es"
        self.CONTENT_DIR = tmp_path


class _Match:
    def __init__(self, fixture_id, goals=(1, 0)):
        self.fixture_id = fixture_id
        self.home_goals, self.away_goals = goals
        self.scoreline = f"{fixture_id} {goals[0]}-{goals[1]}"


class _Source:
    """Follows the real contract (data_sources/base.py): every match handed over
    is marked processed on the spot, before anything has been generated."""

    name = "fake"

    def __init__(self, ids, scores=None):
        self.ids = ids
        self.scores = scores or {}      # fixture_id -> list of scores, one per poll

    def poll_finished(self, processed, day=None):
        out = []
        for fid in self.ids:
            if fid in processed:
                continue
            seq = self.scores.get(fid)
            out.append(_Match(fid, seq.pop(0) if seq and len(seq) > 1 else
                              (seq[0] if seq else (1, 0))))
        processed.update(m.fixture_id for m in out)
        return out

    def wants_own_video(self, match):
        return True


class _Run:
    """run_match stand-in that raises for an id while it has failures left."""

    def __init__(self, fail):
        self.fail = dict(fail)
        self.tried, self.made = [], []

    def __call__(self, profile_id, match, **kwargs):
        self.tried.append(match.fixture_id)
        if self.fail.get(match.fixture_id, 0) > 0:
            self.fail[match.fixture_id] -= 1
            raise AttributeError("'list' object has no attribute 'get'")
        self.made.append(match.fixture_id)


def _drive(monkeypatch, tmp_path, source, run, passes, upload=False):
    """Drive cmd_scheduler for `passes` passes, then break out — with a
    KeyboardInterrupt, since the loop catches Exception by design."""
    calls = {"sleeps": 0}

    def _sleep(_seconds):
        calls["sleeps"] += 1
        if calls["sleeps"] >= passes:
            raise KeyboardInterrupt
    monkeypatch.setattr(main.time, "sleep", _sleep)
    monkeypatch.setattr(main, "get_data_source", lambda cfg: source)
    monkeypatch.setattr(main, "run_match", run)
    monkeypatch.setattr(main, "_maybe_run_digest", lambda *a, **k: None)
    try:
        main.cmd_scheduler(_Cfg(tmp_path), interval=120, upload=upload)
    except KeyboardInterrupt:
        pass


def test_a_blip_is_retried_on_the_next_pass(monkeypatch, tmp_path):
    run = _Run({"laliga-1": 1})
    _drive(monkeypatch, tmp_path, _Source(["laliga-1"]), run, passes=2)
    assert run.tried == ["laliga-1", "laliga-1"]
    assert run.made == ["laliga-1"]


def test_matches_queued_behind_a_failure_are_not_lost(monkeypatch, tmp_path):
    """They were handed over in the same batch as the failure and never tried."""
    run = _Run({"laliga-1": 1})
    _drive(monkeypatch, tmp_path, _Source(["laliga-1", "laliga-2", "laliga-3"]),
           run, passes=2)
    assert run.made == ["laliga-1", "laliga-2", "laliga-3"]


def test_a_match_that_always_fails_is_given_up(monkeypatch, tmp_path):
    """Otherwise it would hold up every match behind it, pass after pass."""
    run = _Run({"laliga-1": 99})
    _drive(monkeypatch, tmp_path, _Source(["laliga-1", "laliga-2"]), run,
           passes=main._MAX_ATTEMPTS + 1)
    assert run.tried.count("laliga-1") == main._MAX_ATTEMPTS
    assert run.made == ["laliga-2"]


def test_a_finished_reel_is_never_generated_twice(monkeypatch, tmp_path):
    run = _Run({})
    _drive(monkeypatch, tmp_path, _Source(["laliga-1"]), run, passes=3)
    assert run.tried == ["laliga-1"]


def test_a_finished_match_with_no_score_is_not_filmed(monkeypatch, tmp_path, capsys):
    """The source called it finished and published no score we can read. A reel
    of that narrates a result nobody reported — it must wait, not guess."""
    run = _Run({})
    source = _Source(["ronin-1"], scores={"ronin-1": [(None, None)]})
    _drive(monkeypatch, tmp_path, source, run, passes=3)
    assert run.tried == []
    # Said once, not on every pass (and the catch-up pass polls eight days).
    assert capsys.readouterr().out.count("no readable final score") == 1


def test_it_is_filmed_once_the_score_is_published(monkeypatch, tmp_path):
    run = _Run({})
    source = _Source(["ronin-1"], scores={"ronin-1": [(None, None), (2, 2)]})
    _drive(monkeypatch, tmp_path, source, run, passes=3)
    assert run.made == ["ronin-1"]


def test_a_run_that_publishes_as_it_goes_is_not_retried(monkeypatch, tmp_path):
    """It may have raised AFTER its upload went through, and a retry would then
    put a second public copy of the match on the channel."""
    run = _Run({"laliga-1": 1})
    _drive(monkeypatch, tmp_path, _Source(["laliga-1"]), run, passes=2,
           upload=True)
    assert run.tried == ["laliga-1"]
