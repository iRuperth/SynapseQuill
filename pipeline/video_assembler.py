"""
video_assembler.py — assemble the final .mp4 from images + narration + subtitles.

A vertical reel is a run of scenes that follow the voice (match_scenes, timed
by scene_timeline): the result, both starting elevens, each goal, card, missed
penalty and round of changes, the final whistle with the stats, the table and the call to action. The voice starts half a second in, so
the kick-off whistle and the result land first; effects (sfx) and the music bed
sit under it, through a soft limiter. The 16:9 render keeps the single animated
screen of animated_graphics.

Targets MoviePy 2.x (no moviepy.editor; with_* methods; Pillow-based TextClip).
Requires ffmpeg (declared in the Dockerfile).
"""

import os
from pathlib import Path

from core.brand_config import BrandProfile

from .match_monitor import Match
from .video_format import REEL, VideoFormat


def _font_path() -> str | None:
    for p in (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if os.path.exists(p):
            return p
    return None


def _ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def _subtitle_clips(subtitles: list[dict], total: float, fmt: VideoFormat):
    """MrBeast-style captions: one big BOLD word at a time, thick black outline,
    bright yellow, with a soft pop-in (scale + fade) instead of a hard jump."""
    from moviepy import TextClip

    from .voice_generator import word_cues

    font = _font_path()
    w, h = fmt.width, fmt.height
    # Vertical (Shorts/Reels): the phone UI covers the top ~9% (status bar),
    # the right ~13% from ~48-82% height (like/share rail) and the bottom ~27%
    # (channel + title overlay) — so captions sit at 62%, above that bottom
    # band, and in a narrower box that clears the rail. Horizontal keeps the
    # classic low band: desktop YouTube draws no permanent overlay there.
    base_y = int(h * (0.62 if fmt.vertical else 0.80))
    font_size = int(min(w, h) * 0.072)                   # big, MrBeast-like
    box_h = int(font_size * 2.2)                          # vertical padding
    clips = []
    for cue in word_cues(subtitles):
        start, end = min(cue["start"], total), min(cue["end"], total)
        if end <= start:
            continue
        dur = end - start
        # Bright yellow, THICK black outline for that bold caption look.
        txt = TextClip(
            text=cue["text"].upper(), font=font, font_size=font_size,
            color="#FFE600", stroke_color="black", stroke_width=int(font_size * 0.13),
            method="caption", size=(int(w * (0.74 if fmt.vertical else 0.92)), box_h),
            text_align="center",
        ).with_start(start).with_duration(dur)

        # Soft pop-in: scale 86%→100% over the first ~18% (no bounce), plus a
        # short fade-in. Smooth and clean.
        def _scale(t, _d=dur):
            prog = min(t / max(_d * 0.18, 0.01), 1.0)
            return 0.86 + 0.14 * _ease_out(prog)

        from moviepy.video.fx import CrossFadeIn
        txt = (txt.resized(_scale)
               .with_position(("center", base_y))
               .with_effects([CrossFadeIn(min(0.15, dur * 0.4))]))
        clips.append(txt)
    return clips


def _goal_windows(subtitles: list[dict]) -> list[tuple[float, float]]:
    """Time windows (start, end) around goal shouts, to swell the music there.

    Looks for 'gol'/'goool' in the subtitle cues and returns a ~3s window around
    each, so the background track lifts right when the narrator screams the goal.
    """
    windows = []
    for cue in subtitles:
        text = (cue.get("text") or "").lower()
        if "gol" in text or "goal" in text:
            start = float(cue.get("start", 0))
            windows.append((max(0.0, start - 0.5), start + 2.5))
    return windows


def _background_music(total: float, n_subs_goals: list[tuple[float, float]],
                      base: float, peak: float):
    """Load the configured music track, loop/trim to `total`, and apply a
    time-varying volume: `base` normally, rising to `peak` during goal windows.

    Returns an AudioClip or None if no track is configured / found.
    """
    import os

    from moviepy import AudioFileClip
    from moviepy.audio.fx import AudioLoop

    track = os.getenv("MUSIC_TRACK", "").strip()
    if not track:
        return None
    path = Path(track)
    if not path.is_absolute():
        path = Path(__file__).resolve().parent.parent / track
    if not path.exists():
        print(f"[music] track not found, skipping: {path}")
        return None

    music = AudioFileClip(str(path))
    # Skip into the track before using it. A song's opening is usually its
    # quietest, sparsest stretch, which is the worst thing to sit under an
    # opening hook — MUSIC_START drops the bed in where the track has already
    # built up. Guarded against a value past the end of the file, which would
    # otherwise yield an empty clip and silently drop the music.
    start = float(os.getenv("MUSIC_START", "0") or 0)
    if start > 0:
        if start < music.duration:
            music = music.subclipped(start)
        else:
            print(f"[music] MUSIC_START={start:g}s is past the end of "
                  f"{path.name} ({music.duration:.0f}s) — starting from 0")
    # Loop the track if it's shorter than the video, then trim to length.
    if music.duration < total:
        music = music.with_effects([AudioLoop(duration=total)])
    music = music.subclipped(0, total)

    def volume_at(t):
        # t may be a scalar or a numpy array (MoviePy passes arrays).
        try:
            import numpy as np
            tt = np.asarray(t, dtype=float)
            vol = np.full(tt.shape, base)
            for (s, e) in n_subs_goals:
                vol = np.where((tt >= s) & (tt <= e), peak, vol)
            return vol
        except Exception:
            for (s, e) in n_subs_goals:
                if s <= float(t) <= e:
                    return peak
            return base

    # Scale each audio sample by the time-varying volume curve.
    def scaler(get_frame, t):
        frame = get_frame(t)
        v = volume_at(t)
        try:
            import numpy as np
            v = np.asarray(v)
            if frame.ndim == 2 and v.ndim == 1:
                v = v[:, None]   # broadcast volume across stereo channels
        except Exception:
            pass
        return frame * v

    return music.transform(scaler, apply_to=["audio"])


# Silence before the voice: the kick-off whistle and the result slamming in
# come first, which is also what the first frame of a Short has to sell.
_LEAD = 0.5

# What YouTube re-encodes from. A Short is transcoded whatever is uploaded, so
# the master should not be the lossy step: CRF 18 keeps the flat colours and
# fine text of the graphics free of banding and blocking, 30 fps keeps the
# motion smooth, and +faststart lets the upload be processed while it streams.
_ENCODE = dict(fps=30, codec="libx264", audio_codec="aac", audio_bitrate="192k",
               preset="medium", pixel_format="yuv420p",
               ffmpeg_params=["-crf", "18", "-movflags", "+faststart"])


def _encode(video, out: Path, **params) -> Path:
    """Encode `video` beside `out` under a name nothing looks for, and return
    that file; the caller moves it into place with os.replace once everything
    that goes with it is on disk.

    The uploader runs every minute and publishes any record whose .mp4 exists,
    so a video re-rendered for a record that already existed was up for grabs
    while ffmpeg was still writing it: Rōnin FC 10-0 San Lorenzo was uploaded a
    minute into its render, YouTube could not process the stub and deleted it,
    and the finished file was then cleaned up as published. A rename within one
    directory is atomic, so the .mp4 now appears whole or not at all.
    """
    part = out.with_name(f"{out.stem}.rendering{out.suffix}")
    try:
        video.write_videofile(str(part), logger=None, **(params or _ENCODE))
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return part


def reel_background(cfg: BrandProfile) -> str:
    """What sits behind a vertical reel: "brand" (default) — the white and gold
    lights with the logo's ball, drawn in code — or "crowd", the AI crowd photo
    in the winner's colours (FLUX, an image generation per video). Set with
    REEL_BACKGROUND in the profile or .env."""
    value = str(cfg.get_secret("REEL_BACKGROUND") or "brand").strip().lower()
    return value if value in ("brand", "crowd") else "brand"


def _voice_gain(voice, ceiling: float = 0.89, most: float = 3.0) -> float:
    """The gain that brings the voice's peak to `ceiling` (-1 dBFS), capped at
    `most` (+9.5 dB) so a near-silent track is not blown up into noise."""
    try:
        peak = float(abs(voice.to_soundarray(fps=22050)).max())
    except Exception:  # noqa: BLE001 — loudness is a nicety, never a failure
        return 1.0
    return min(most, ceiling / peak) if peak > 0 else 1.0


def _match_extras(cfg: BrandProfile, match: Match) -> tuple[list[dict], dict[int, dict]]:
    """What the sources add beyond the narration's facts: the league table right
    after this match and, from ESPN, where each goal and its assist came from
    (espn.goal_geometry). ESPN has the table of its own competitions, and
    roninfc.digital the one of Rōnin's league; each checks that it describes
    this match before handing it over. Both best-effort: ([], {}) when nothing
    covers the match."""
    from core import competitions

    from .data_sources import ronin_digital
    from .data_sources.espn import goal_geometry, table_after
    slug = competitions.resolve(match.competition).get("espn_slug")
    try:
        if slug:
            table = table_after(match, slug)
        elif ronin_digital.is_ronin(match.home) or ronin_digital.is_ronin(match.away):
            table = ronin_digital.RoninDigitalSource(cfg).table_after(match)
        else:
            table = []
    except Exception as e:  # noqa: BLE001 — a table is a bonus, never a failure
        print(f"[video] no league table for {match.scoreline} ({e})")
        table = []
    return table, goal_geometry(match, slug) if slug else {}


def _sfx_cues(scenes) -> list[tuple[float, str]]:
    """Which effect plays when: the kick-off whistle and an impact as the
    result lands, a whoosh on every scene change, an impact (and the crowd, if a
    recording is installed) on each goal, a thud on a red card and on a penalty
    that is stopped or hits the woodwork, and the final whistle as the result is
    read out."""
    from .scene_timeline import soft_cut
    cues = [(0.02, "whistle"), (0.12, "impact")]
    for before, sc in zip(scenes, scenes[1:], strict=False):
        if not soft_cut(before, sc):
            cues.append((max(0.0, sc.start - 0.05), "whoosh"))
        if sc.kind == "goal" and sc.impact is not None:
            cues += [(sc.impact, "impact"), (sc.impact, "crowd")]
        elif sc.kind == "card" and sc.event.color == "Red":
            cues.append((sc.impact if sc.impact is not None else sc.start + 0.12, "red"))
        elif sc.kind == "miss" and sc.impact is not None and sc.event.outcome != "wide":
            cues.append((sc.impact, "red"))
        elif sc.kind == "woodwork" and sc.impact is not None:
            cues.append((sc.impact, "impact"))
        elif sc.kind == "final":
            cues.append((sc.start + 0.15, "final_whistle"))
    return cues


def assemble(cfg: BrandProfile, match: Match, images: list[Path],
             audio_path: Path, subtitles: list[dict], metadata: dict,
             fmt: VideoFormat = REEL) -> Path:
    """Render the .mp4 and return its path: the scene reel for a vertical
    format, the single animated screen for 16:9."""
    if not fmt.vertical:
        return _assemble_single_screen(cfg, match, images, audio_path, subtitles, fmt)

    from moviepy import AudioFileClip, CompositeAudioClip, CompositeVideoClip, VideoClip

    from . import sfx
    from .match_scenes import ReelRenderer
    from .scene_timeline import build

    voice = AudioFileClip(str(audio_path))
    total = float(voice.duration) + _LEAD
    scenes = build(match, subtitles, total, lead=_LEAD)
    ambience = [p for p in images if "ambience" in p.name]
    crowd = str(ambience[0]) if ambience and reel_background(cfg) == "crowd" else None
    table, geometry = _match_extras(cfg, match)
    renderer = ReelRenderer(match, scenes, fmt.width, fmt.height, total, backdrop=crowd,
                            table=table, geometry=geometry)
    graphics = VideoClip(renderer.make_frame, duration=total)

    # Captions and music follow the voice, so they move with it.
    shifted = [{**c, "start": c["start"] + _LEAD, "end": c["end"] + _LEAD}
               for c in subtitles]
    swells = [(sc.impact - 0.5, sc.impact + 2.5) for sc in scenes
              if sc.kind == "goal" and sc.impact is not None]
    base = float(os.getenv("MUSIC_VOLUME", "0.08"))
    peak = float(os.getenv("MUSIC_VOLUME_PEAK", "0.12"))
    tracks = [voice.with_start(_LEAD)]
    music = _background_music(total, swells, base, peak)
    if music is not None:
        tracks.insert(0, music)
    effects = sfx.track(total, _sfx_cues(scenes))
    if effects is not None:
        tracks.append(effects)
    # Edge's voice peaks around -6 dBFS, which leaves a reel noticeably quieter
    # than the Shorts around it (YouTube turns loud uploads down but never turns
    # quiet ones up). The whole mix is raised until the VOICE peaks at -1 dBFS,
    # so the voice/music balance tuned in .env is kept; the soft limiter then
    # rounds off any effect that lands on top of a shout.
    gain = _voice_gain(voice)
    audio = CompositeAudioClip(tracks).with_duration(total)
    audio = audio.transform(lambda get, t: sfx.soft_limit(get(t) * gain))

    layers = [graphics, *_subtitle_clips(shifted, total, fmt)]
    video = CompositeVideoClip(layers, size=(fmt.width, fmt.height)).with_audio(audio)
    out = cfg.VIDEO_DIR / f"match_{match.fixture_id}.mp4"
    part = _encode(video, out)
    voice.close()
    video.close()
    # The Short's cover, next to the video: upload_youtube sets it as the
    # thumbnail, so the channel shows the result rather than whatever frame
    # YouTube picks (a yellow card caught mid-transition, until now). Saved
    # before the video moves into place, so the uploader never finds one
    # without the other.
    renderer.thumbnail().save(out.with_suffix(".jpg"), quality=90)
    os.replace(part, out)
    return out


def _assemble_single_screen(cfg: BrandProfile, match: Match, images: list[Path],
                            audio_path: Path, subtitles: list[dict],
                            fmt: VideoFormat) -> Path:
    """Render the 16:9 .mp4 and return its path.

    Animated broadcast graphics (crowd backdrop + crests + scoreboard + goal/card
    timeline) form the base; the crowd image is composited inside each frame
    (robust — no MoviePy masks), with narration audio and karaoke subtitles on top.
    The output dimensions follow `fmt` (reel 9:16 or youtube 16:9).
    """
    from moviepy import AudioFileClip, CompositeAudioClip, CompositeVideoClip

    from .animated_graphics import build_animated_clips, set_format
    set_format(fmt)

    audio = AudioFileClip(str(audio_path))
    total = float(audio.duration)

    # Background music sits WELL BELOW the narration: a quiet bed at 8% that
    # only nudges up to 12% on goals, so the voice always dominates. Tunable via
    # .env (MUSIC_VOLUME / MUSIC_VOLUME_PEAK).
    base = float(os.getenv("MUSIC_VOLUME", "0.08"))
    peak = float(os.getenv("MUSIC_VOLUME_PEAK", "0.12"))
    music = _background_music(total, _goal_windows(subtitles), base, peak)
    if music is not None:
        audio = CompositeAudioClip([music, audio])   # narration on top of music

    # Crowd backdrop image (filename contains "ambience"), composited into the
    # graphics frames themselves rather than layered separately.
    ambience = [p for p in images if "ambience" in p.name]
    backdrop = str(ambience[0]) if ambience else None

    # Place the scoreboard then the timeline back to back WITHOUT a crossfade:
    # the crowd backdrop is baked into every frame, so a crossfade would show
    # black during the overlap. Butt-joining keeps the image whole all the time.
    anim = build_animated_clips(cfg, match, total, background=backdrop)
    graph = []
    cursor = 0.0
    seg_len = total / max(len(anim), 1)
    for clip in anim:
        graph.append(clip.with_start(cursor))
        cursor += seg_len

    layers = [*graph, *_subtitle_clips(subtitles, total, fmt)]
    video = CompositeVideoClip(layers, size=(fmt.width, fmt.height)).with_audio(audio)

    out = cfg.VIDEO_DIR / f"match_{match.fixture_id}.mp4"
    part = _encode(video, out)
    audio.close()
    video.close()
    os.replace(part, out)
    return out


def assemble_plain(cfg: BrandProfile, out_stem: str, backdrop: Path | None,
                   audio_path: Path, subtitles: list[dict],
                   fmt: VideoFormat = REEL) -> Path:
    """Render a topic/educational .mp4: a clean crowd backdrop + pulsing logo,
    narration audio and karaoke subtitles. No scorebug, no match data.

    `out_stem` names the output file (e.g. 'topic_<id>'). `backdrop` may be None,
    in which case the flat brand background is used.
    """
    from moviepy import AudioFileClip, CompositeAudioClip, CompositeVideoClip

    from .animated_graphics import build_plain_clip, set_format
    set_format(fmt)

    audio = AudioFileClip(str(audio_path))
    total = float(audio.duration)

    # Background music sits well below the narration, same as the match path, but
    # with no goal swells (there are no goals) — a steady quiet bed.
    base = float(os.getenv("MUSIC_VOLUME", "0.08"))
    music = _background_music(total, [], base, base)
    if music is not None:
        audio = CompositeAudioClip([music, audio])

    anim = build_plain_clip(total, background=str(backdrop) if backdrop else None)
    layers = [*anim, *_subtitle_clips(subtitles, total, fmt)]
    video = CompositeVideoClip(layers, size=(fmt.width, fmt.height)).with_audio(audio)

    out = cfg.VIDEO_DIR / f"{out_stem}.mp4"
    part = _encode(video, out)
    audio.close()
    video.close()
    os.replace(part, out)
    return out
