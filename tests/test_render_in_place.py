"""A video must appear on disk whole or not at all.

The uploader runs every minute and publishes any record whose .mp4 exists. A
re-render for a record that already existed therefore exposed the file while
ffmpeg was still writing it: Rōnin FC 10-0 San Lorenzo was uploaded a minute
into its render, YouTube could not process the stub and deleted it, and the
finished file was then cleaned up as if it had been published.
"""

from pathlib import Path

import pytest

from pipeline import video_assembler


class _Video:
    def __init__(self, out: Path, fail: bool = False):
        self.out, self.fail, self.final_existed = out, fail, None

    def write_videofile(self, path, logger=None, **params):
        self.final_existed = self.out.exists()
        Path(path).write_bytes(b"half a video")
        if self.fail:
            raise RuntimeError("ffmpeg died")


def test_the_video_is_written_under_a_name_the_uploader_never_reads(tmp_path):
    out = tmp_path / "match_ronin-ronindigital-match-2027106935.mp4"
    video = _Video(out)
    part = video_assembler._encode(video, out)
    assert video.final_existed is False and not out.exists()
    assert part.exists() and part.name == "match_ronin-ronindigital-match-2027106935.rendering.mp4"


def test_a_failed_encode_leaves_nothing_behind(tmp_path):
    with pytest.raises(RuntimeError):
        video_assembler._encode(_Video(tmp_path / "m.mp4", fail=True), tmp_path / "m.mp4")
    assert list(tmp_path.iterdir()) == []
