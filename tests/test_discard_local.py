"""No rendered video stays on disk once it will never be uploaded.

The channel keeps no local videos. Uploading already freed each video it
published, but two kinds were left behind for good: a local copy of a video
that is already on YouTube (a re-render of a published match, or anything from
before the cleanup existed — twenty-one of them, some from August), and a video
the guardrail held back, which waited for a review that never came. The one
thing that must never be deleted is a video still waiting to be uploaded, and
an .mp4 with no record yet is a match being rendered right now.
"""

import json

from pipeline.upload_manager import discard_local_copies


class _Cfg:
    def __init__(self, root, keep_held=False):
        self.OUTPUT_DIR = root
        self.CONTENT_DIR = root / "content"
        self.VIDEO_DIR = root / "videos"
        self.IMAGE_DIR = root / "images"
        self.KEEP_HELD_VIDEOS = keep_held
        for d in (self.CONTENT_DIR, self.VIDEO_DIR, self.IMAGE_DIR):
            d.mkdir(parents=True, exist_ok=True)


def _item(cfg, cid, record):
    (cfg.CONTENT_DIR / f"{cid}.json").write_text(json.dumps(record), encoding="utf-8")
    (cfg.VIDEO_DIR / f"{cid}.mp4").write_bytes(b"mp4")
    (cfg.IMAGE_DIR / cid).mkdir()
    (cfg.IMAGE_DIR / cid / "crowd.png").write_bytes(b"png")


_PUBLISHED = {"youtube_url": "https://youtube.com/watch?v=abc"}
_HELD = {"guardrail": {"passed": False, "facts": {"issues": ["wrong card colour"]}}}
_PENDING = {"guardrail": {"passed": True}}


def test_a_copy_of_a_published_video_is_deleted_and_its_record_kept(tmp_path):
    cfg = _Cfg(tmp_path)
    _item(cfg, "match_laliga-1", _PUBLISHED)
    assert discard_local_copies(cfg) == [("match_laliga-1", "already on YouTube")]
    assert not (cfg.VIDEO_DIR / "match_laliga-1.mp4").exists()
    assert not (cfg.IMAGE_DIR / "match_laliga-1").exists()
    assert (cfg.CONTENT_DIR / "match_laliga-1.json").exists()   # stops a re-upload


def test_a_held_video_is_deleted_when_the_profile_keeps_none(tmp_path):
    cfg = _Cfg(tmp_path, keep_held=False)
    _item(cfg, "match_laliga-2", _HELD)
    [(cid, why)] = discard_local_copies(cfg)
    assert cid == "match_laliga-2" and "wrong card colour" in why
    assert not (cfg.VIDEO_DIR / "match_laliga-2.mp4").exists()
    assert (cfg.CONTENT_DIR / "match_laliga-2.json").exists()


def test_a_held_video_is_kept_for_review_when_the_profile_says_so(tmp_path):
    cfg = _Cfg(tmp_path, keep_held=True)
    _item(cfg, "match_laliga-2", _HELD)
    assert discard_local_copies(cfg) == []
    assert (cfg.VIDEO_DIR / "match_laliga-2.mp4").exists()


def test_a_video_waiting_for_its_upload_is_never_touched(tmp_path):
    cfg = _Cfg(tmp_path)
    _item(cfg, "match_laliga-3", _PENDING)
    assert discard_local_copies(cfg) == []
    assert (cfg.VIDEO_DIR / "match_laliga-3.mp4").exists()


def test_a_video_being_rendered_has_no_record_and_is_left_alone(tmp_path):
    cfg = _Cfg(tmp_path)
    (cfg.VIDEO_DIR / "match_laliga-4.mp4").write_bytes(b"half written")
    assert discard_local_copies(cfg) == []
    assert (cfg.VIDEO_DIR / "match_laliga-4.mp4").exists()


def test_a_published_digest_takes_its_segment_audio_with_it(tmp_path):
    cfg = _Cfg(tmp_path)
    _item(cfg, "digest_2026-10-30_laliga_youtube",
          {**_PUBLISHED, "type": "digest", "matches": [{"fixture_id": "laliga-9"}]})
    (cfg.OUTPUT_DIR / "seg_laliga-9.mp3").write_bytes(b"mp3")
    discard_local_copies(cfg)
    assert not (cfg.OUTPUT_DIR / "seg_laliga-9.mp3").exists()
