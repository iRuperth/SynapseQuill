"""
runner.py — orchestrates the per-match generation pipeline.

Phase 1 produces the narration + YouTube metadata and writes a content JSON.
Later phases plug in media generation, TTS, video assembly and YouTube upload
behind the same `on_step` / `check_cancel` callback contract used by the API's
background tasks (mirrors Synapse Core's run_pipeline).
"""

import json
import time
from collections.abc import Callable
from pathlib import Path

from core.brand_config import BrandProfile

from .match_monitor import Match
from .narrator import narrate, youtube_metadata

# Optional later-phase modules are imported lazily inside run_match so Phase 1
# works even before they exist.

StepCb = Callable[[str, str], None]      # (step_key, human_message)
CancelCb = Callable[[], bool]

# Hard ceiling for a single-match reel: the voiceover (and therefore the video,
# whose length is driven entirely by the audio) must stay UNDER 2:59 so the clip
# clears the 3-minute Shorts limit with a safety margin. 179s = 2:59.
_REEL_MAX_AUDIO_SECS = 179.0
# The duration guardrail only kicks in when the voiceover is OVER 2:59 — a
# normal-length reel is never touched. When it does fire it keeps regenerating a
# tighter script until it fits; it never gives up and skips the video. The cap
# is a high safety backstop (so a misbehaving TTS can't hang the run forever),
# not an "attempts before giving up" — in practice it fits in 1-3 rounds.
_DURATION_MAX_ATTEMPTS = 12
_DURATION_MIN_WORDS = 70                  # word-target floor for the squeeze prompt


def _audio_seconds(audio_path) -> float:
    """Duration of an audio file in seconds, measured the same way the assembler
    reads it (MoviePy), so the number we gate on matches the final video."""
    from moviepy import AudioFileClip
    clip = AudioFileClip(str(audio_path))
    try:
        return float(clip.duration)
    finally:
        clip.close()


def _keep_published_url(out, record: dict) -> None:
    """Carry a previously-published YouTube URL onto a re-rendered record.

    The record is rewritten wholesale on every run, so re-generating a match
    that is already on the channel used to drop its youtube_url — and the
    uploader decides what is unpublished by exactly that field. The result is a
    SECOND public upload of a game the channel already carries, which no gate
    can catch afterwards: the two videos have different ids and nothing ties
    them together.

    Re-rendering does not un-publish anything. The YouTube API has no "replace
    the file" call either, so the honest reading of a re-render is "a newer
    local rendition of a match that is already up", and the URL is a fact about
    the channel that a local render has no business erasing.
    """
    if record.get("youtube_url") or not out.exists():
        return
    try:
        previous = json.loads(out.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    if previous.get("youtube_url"):
        record["youtube_url"] = previous["youtube_url"]
        record["youtube_privacy"] = previous.get("youtube_privacy")
        record["re_rendered_after_publishing"] = True


def _noop_step(step: str, msg: str) -> None:
    print(f"[pipeline] {step}: {msg}")


def _noop_cancel() -> bool:
    return False


def run_match(profile_id: str, match: Match, *,
              on_step: StepCb = _noop_step,
              check_cancel: CancelCb = _noop_cancel,
              do_video: bool = True,
              do_upload: bool = False,
              do_social: bool = False,
              video_format: str = "reel") -> dict:
    """Run the full generation for one finished match. Returns a result dict."""
    from .video_format import get_format
    cfg = BrandProfile(profile_id)
    fmt = get_format(video_format)
    result: dict = {"fixture_id": match.fixture_id, "scoreline": match.scoreline}

    # --- 0. Enrich scorers (optional) --------------------------------
    # If the data source gave no goals (e.g. TheSportsDB free for the World Cup),
    # pull scorers + minutes from ESPN so the narration can name them.
    import os
    if not match.goals and os.getenv("ESPN_ENRICH", "true").lower() == "true":
        on_step("enrich", "Fetching scorers from ESPN")
        from .data_sources.espn_enrich import enrich
        match = enrich(cfg, match)
        if match.goals:
            on_step("enrich", f"Added {len(match.goals)} scorer(s) from ESPN")

    # --- 1. Narration -------------------------------------------------
    on_step("narrate", f"Writing narration for {match.scoreline}")
    narration = narrate(match, language=cfg.LANGUAGE,
                        system_preamble=cfg.system_preamble, provider=cfg.LLM_PROVIDER)
    result["narration"] = narration
    if check_cancel():
        return {**result, "status": "cancelled"}

    # --- 1b. Guardrail: verify narration against the real match data --
    # Regenerate until it passes (up to 3 attempts total), feeding the failed
    # checks back into the prompt: a rejected narration must never reach the
    # voice/video — a wrong card colour and a misspelled scorer both shipped
    # before this loop existed.
    on_step("guardrail", "Verifying narration is grounded in match facts")
    from agents.guardrail import verify
    verdict = verify(match, narration, cfg.LANGUAGE,
                     judge_provider=cfg.JUDGE_PROVIDER, judge_model=cfg.JUDGE_MODEL)
    result["guardrail"] = verdict
    for attempt in range(2):
        if verdict["passed"]:
            break
        reasons = "; ".join(verdict["facts"]["issues"]) or \
            verdict.get("judge", {}).get("reason", "")
        on_step("guardrail", f"Narration failed checks ({reasons}) — regenerating "
                             f"({attempt + 2}/3)")
        narration = narrate(match, language=cfg.LANGUAGE,
                            system_preamble=cfg.system_preamble +
                            "\nBe strictly factual. A previous draft was rejected "
                            f"for: {reasons}. Copy every player name and card "
                            "colour EXACTLY as given in the facts.",
                            provider=cfg.LLM_PROVIDER)
        verdict = verify(match, narration, cfg.LANGUAGE,
                         judge_provider=cfg.JUDGE_PROVIDER, judge_model=cfg.JUDGE_MODEL)
        result["narration"] = narration
        result["guardrail"] = verdict
    if not verdict["passed"]:
        on_step("guardrail", "WARNING: narration still failing after 3 attempts — "
                             "shipping the last draft; review before publishing")

    # --- 1c. Polish: make the script sound human (editor crew) -------
    # Fix known Spanish slips deterministically (e.g. "la penalty" -> "el
    # penalty") and let an LLM editor rewrite anything that still reads
    # unnaturally — WITHOUT changing facts. Then re-verify the facts: if the
    # editor somehow altered a name/score/minute, fall back to the unpolished
    # (already fact-checked) narration.
    on_step("polish", "Reviewing narration so it sounds natural")
    from .narrator import players_left_count
    from .text_polish import polish
    polished = polish(narration, language=cfg.LANGUAGE, provider=cfg.LLM_PROVIDER,
                      players_left=players_left_count(match))
    if polished != narration:
        check = verify(match, polished, cfg.LANGUAGE,
                       judge_provider=cfg.JUDGE_PROVIDER, use_judge=False)
        if check["passed"]:
            narration = polished
            result["narration"] = narration
        else:
            on_step("polish", "Edit changed a fact — keeping original wording")
    if check_cancel():
        return {**result, "status": "cancelled"}

    # --- 2. YouTube metadata -----------------------------------------
    # The title/description is LLM text too — verify it against the facts just
    # like the narration (a right-footed goal once shipped as 'disparo de
    # zurda' in the description). Deterministic layer only: cheap, no judge.
    on_step("metadata", "Generating YouTube metadata")
    from agents.guardrail import facts_check
    meta = youtube_metadata(match, language=cfg.LANGUAGE, provider=cfg.LLM_PROVIDER,
                            is_short=(fmt.key == "reel"))
    # Verify-then-regenerate: check at the TOP of the loop so EVERY draft —
    # including the last — is verified (the old loop shipped the 3rd draft
    # unchecked). ordered_score=False: the title carries the final first and
    # the description may recount a running score last, so the play-by-play
    # 'last token is the final' rule does not apply here.
    # summary=True: a title and a 300-character description are a summary, not
    # a play-by-play, so they are not required to LABEL every penalty and own
    # goal — only forbidden to invent one, or to state anything the data
    # contradicts. Demanding completeness here burned all three regenerations
    # on descriptions that were true.
    for attempt in range(3):
        meta_check = facts_check(match, f"{meta['title']}\n{meta['description']}",
                                 cfg.LANGUAGE, ordered_score=False, summary=True)
        if meta_check["ok"] or attempt == 2:
            break
        reasons = "; ".join(meta_check["issues"])
        on_step("metadata", f"Description failed fact checks ({reasons}) — "
                            f"regenerating ({attempt + 2}/3)")
        meta = youtube_metadata(match, language=cfg.LANGUAGE,
                                provider=cfg.LLM_PROVIDER, feedback=reasons,
                                is_short=(fmt.key == "reel"))
    result["metadata"] = meta
    # Record the metadata verdict, not just the narration's. Detecting a bad
    # description achieves nothing on its own: the loop above ships its last
    # draft whether or not it passed, and the auto-upload gate below used to
    # consult the narration verdict alone — so a description that failed all
    # three attempts was published anyway, merely logged on the way out.
    result["metadata_guardrail"] = meta_check

    # --- 3. Media + voice + video (Phase 2) --------------------------
    video_path = None
    if do_video:
        try:
            from .video_assembler import reel_background
            if fmt.vertical and reel_background(cfg) == "brand":
                # The reel draws its own white-and-gold backdrop: no crowd
                # image to generate, pay for or wait on.
                on_step("media", "Brand backdrop — no crowd image needed")
                images = []
            else:
                on_step("media", "Collecting visuals (stock / graphics / flux)")
                from .media_provider import build_visuals
                images = build_visuals(cfg, match, fmt=fmt, on_step=on_step)

            on_step("voice", "Synthesising narration voice + subtitles")
            from .closing_speech import with_closing
            from .event_speech import with_events
            from .lineup_speech import with_elevens
            from .mvp import mvp_of, with_mvp
            from .narrator import _hides_venue
            from .opening_speech import with_opening
            from .voice_generator import synthesize
            # The opening line, the elevens, the bookings, the substitutions, the
            # MVP and the goodbye are read out from the data, in Spanish. They
            # join the script only here: what is checked, re-checked before an
            # upload and stored is the narration the model wrote. The narrator of
            # a Spanish match is not given the bookings nor asked for a goodbye
            # (narrator.narrate), so those two are read in either format.
            spanish = cfg.LANGUAGE == "es"
            read = {"opening": spanish, "cards": spanish, "closing": spanish,
                    "yellows": spanish,
                    "elevens": fmt.vertical and spanish,
                    "changes": fmt.vertical and spanish,
                    "mvp": fmt.vertical and spanish}

            def _spoken(text: str) -> str:
                if read["opening"]:
                    text = with_opening(text, match, venue=not _hides_venue(match))
                if read["elevens"]:
                    text = with_elevens(text, match)
                if read["cards"] or read["changes"]:
                    text = with_events(text, match, cards=read["cards"],
                                       changes=read["changes"], yellows=read["yellows"])
                if read["closing"]:
                    text = with_closing(text, match)
                if read["mvp"]:
                    text = with_mvp(text, match)
                return text

            spoken = _spoken(narration)
            audio_path, subtitles = synthesize(cfg, spoken)

            # --- 2b. Guardrail: keep the reel UNDER 2:59 ------------------
            # The video length is the audio length (the assembler stretches the
            # graphics to fit the voice), so an over-long narration = an
            # over-long Short. The reel MUST clear 2:59, and it MUST still ship —
            # we never bail out and skip the video. So we regenerate a tighter
            # script and retry until it fits, ESCALATING how much we cut each
            # round so it always converges, even on a 9-9 with 18 goals:
            #   • first we drop filler connectors and the possession/stats recap;
            #   • if that is not enough we condense each goal — no assist, no
            #     build-up, just scorer + minute — and keep shrinking the word
            #     target round after round.
            # Every tighter draft is re-verified against the facts (deterministic
            # layer only — cheap); a draft that broke a fact is discarded and we
            # squeeze again, so trimming can never smuggle in an error. The loop
            # is bounded by a high safety cap only to avoid hanging forever if the
            # TTS misbehaves — in practice it fits long before then.
            secs = _audio_seconds(audio_path)

            def _unread(part: str, shown: str) -> None:
                """Show `part` without reading it out, when that shortens the voice."""
                nonlocal spoken, audio_path, subtitles, secs
                read[part] = False
                if _spoken(narration) != spoken:
                    on_step("duration", f"Voiceover is {secs:.0f}s — showing {shown} "
                                        "without reading them out")
                    spoken = _spoken(narration)
                    audio_path, subtitles = synthesize(cfg, spoken)
                    secs = _audio_seconds(audio_path)

            # First to go: the changes, which stay on screen as cards and cost no
            # LLM call; then the MVP's sentence, whose band stays on the final
            # card; then the yellow cards, counted on the opening card (a
            # sending-off is always told). Then the script is squeezed, below.
            # The elevens are always read out: FC Cartagena 1-1 Sevilla went out
            # without them, dropped at 217 s in front of a 142-second script.
            if secs > _REEL_MAX_AUDIO_SECS and fmt.key == "reel" and read["changes"]:
                _unread("changes", "the changes")
            if secs > _REEL_MAX_AUDIO_SECS and fmt.key == "reel" and read["mvp"]:
                _unread("mvp", "the MVP")
            if secs > _REEL_MAX_AUDIO_SECS and fmt.key == "reel" and read["yellows"]:
                _unread("yellows", "the yellow cards")
            if secs > _REEL_MAX_AUDIO_SECS and fmt.key == "reel":
                on_step("duration", f"Voiceover is {secs:.0f}s — trimming to fit "
                                    f"under 2:59")
            attempt = 0
            while secs > _REEL_MAX_AUDIO_SECS and fmt.key == "reel" \
                    and attempt < _DURATION_MAX_ATTEMPTS:
                attempt += 1
                # Word target ratchets down every round with a hard floor, so the
                # script keeps getting shorter no matter how many goals there are.
                target = max(_DURATION_MIN_WORDS, 150 - attempt * 20)
                squeeze = (
                    "\n\nThe spoken version of a previous draft ran LONGER than "
                    "2 minutes 59 seconds, which is too long — it MUST come in "
                    "UNDER 2:59. Rewrite it SHORTER. Keep the final score and "
                    "every scorer, but make it more concise:\n"
                    "- Cut ALL filler connectors and crowd-reaction asides "
                    "('acto seguido', 'mientras tanto', 'para colmo', 'qué "
                    "partidazo nos regalaron', 'lo que nadie esperaba').\n"
                    "- Do NOT mention ball possession, shots or any other team "
                    "statistics — drop that recap entirely.\n")
                if attempt >= 2:
                    # Still too long after stripping filler/stats: the goals
                    # themselves are the bulk now, so condense how each is told.
                    squeeze += (
                        "- Describe each goal in the FEWEST words: just the "
                        "scorer and the minute. Do NOT narrate the assist, the "
                        "build-up, the type of finish or who set it up. When one "
                        "player scored more than once, say it in one phrase "
                        "(e.g. 'X firmó un triplete') instead of narrating each "
                        "goal separately.\n")
                squeeze += (
                    f"- Aim for about {target} words total. Tighten the intro and "
                    "the closing to one short line each.")
                on_step("duration", f"Voiceover {secs:.0f}s — regenerating tighter "
                                   f"(attempt {attempt}, target ~{target} words)")
                shorter = narrate(match, language=cfg.LANGUAGE,
                                  system_preamble=cfg.system_preamble + squeeze,
                                  provider=cfg.LLM_PROVIDER, max_words=target)
                # A tighter draft must still be factual — deterministic check
                # only (cheap, no judge); if it broke a fact, keep the current
                # (already-verified) narration and squeeze again next round.
                check = verify(match, shorter, cfg.LANGUAGE,
                               judge_provider=cfg.JUDGE_PROVIDER, use_judge=False)
                if not check["passed"]:
                    on_step("duration", "Tighter draft dropped a fact — retrying")
                    continue
                narration = shorter
                result["narration"] = narration
                spoken = _spoken(narration)
                audio_path, subtitles = synthesize(cfg, spoken)
                secs = _audio_seconds(audio_path)
            result["elevens_read_out"] = read["elevens"] and with_elevens(narration, match) != narration
            result["changes_read_out"] = read["changes"] and bool(match.subs)
            result["cards_read_out"] = read["cards"] and bool(match.cards)
            result["yellow_cards_read_out"] = read["cards"] and read["yellows"] and any(
                c.color == "Yellow" for c in match.cards)
            mvp = mvp_of(match)
            result["mvp"] = mvp.player if mvp else None
            result["mvp_read_out"] = read["mvp"] and mvp is not None
            result["audio_seconds"] = round(secs, 1)
            if fmt.key == "reel" and secs > _REEL_MAX_AUDIO_SECS:
                # Should be unreachable in practice; logged so it never passes
                # silently. The video still ships.
                on_step("duration", f"WARNING: voiceover still {secs:.0f}s after "
                                   f"{attempt} attempts — shipping anyway")
            elif fmt.key == "reel":
                on_step("duration", f"Voiceover fits at {secs:.0f}s (under 2:59)")

            on_step("video", "Assembling .mp4")
            from .video_assembler import assemble
            video_path = assemble(cfg, match, images, audio_path, subtitles, meta, fmt=fmt)
            result["video"] = str(video_path)
        except ImportError:
            on_step("video", "Video modules not available yet (Phase 2) — skipping")

    # --- 3b. Social/blog text (multi-platform) -----------------------
    if do_social:
        on_step("social", "Generating blog/X/Instagram/LinkedIn text")
        from .content_generator import generate_all
        result["social"] = generate_all(cfg, match, provider=cfg.LLM_PROVIDER)

    # --- 4. Upload to YouTube (Phase 2) ------------------------------
    # Upload when explicitly requested OR when the profile has AUTO_UPLOAD on,
    # so generated summaries publish themselves with the configured privacy.
    # GATE: never AUTO-publish a narration that failed every guardrail attempt
    # (it may contain a hallucination the retries could not fix). The video is
    # still generated and saved — it just waits for a manual upload/review.
    # An explicit do_upload (a human ran this on purpose) is honoured anyway.
    guardrail_failed = not result.get("guardrail", {}).get("passed", True)
    # The title and description are published text too, and they are checked by
    # the deterministic layer ONLY (no judge, for cost) — so this gate is the
    # only thing standing between a failed description and the channel.
    meta_failed = not result.get("metadata_guardrail", {}).get("ok", True)
    block_auto = (cfg.AUTO_UPLOAD and not do_upload
                  and (guardrail_failed or meta_failed))
    if block_auto:
        which = "narration" if guardrail_failed else "title/description"
        on_step("upload", f"Skipped auto-upload: {which} failed the guardrail "
                          "— left in the library for manual review")
        result["upload_skipped"] = f"guardrail failed ({which})"
    elif (do_upload or cfg.AUTO_UPLOAD) and video_path:
        on_step("upload", f"Uploading to YouTube ({cfg.YOUTUBE_PRIVACY})")
        try:
            from .publishers import upload_youtube
            result["youtube_url"] = upload_youtube(cfg, video_path, meta)
            result["youtube_privacy"] = cfg.YOUTUBE_PRIVACY
            # Upload verified (a watch URL came back): drop the local copies so an
            # unattended scheduler run never fills the disk. The published video
            # is the source of truth; the metadata record keeps the YouTube URL.
            from .publishers import cleanup_local_artifacts
            cleanup_local_artifacts(
                result["youtube_url"],
                [video_path, Path(video_path).with_suffix(".jpg"), locals().get("audio_path"),
                 cfg.IMAGE_DIR / f"match_{match.fixture_id}"],
                on_step=on_step)
        except Exception as e:  # noqa: BLE001
            # A failed auto-upload must NOT lose the generated video. Record the
            # error and continue; it stays in the library to upload manually.
            on_step("upload", f"Auto-upload failed: {e}")
            result["upload_error"] = str(e)

    # --- 5. Persist content record -----------------------------------
    record = {**result, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    out = cfg.CONTENT_DIR / f"match_{match.fixture_id}.json"
    _keep_published_url(out, record)
    out.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    result["status"] = "done"
    result["record_path"] = str(out)
    on_step("done", f"Finished {match.scoreline}")
    return result


def run_fixture_id(profile_id: str, fixture_id, **kwargs) -> dict:
    """Convenience: fetch a fixture by id from the configured source and run it."""
    from .data_sources import get_data_source
    cfg = BrandProfile(profile_id)
    match = get_data_source(cfg).fixture(fixture_id)
    return run_match(profile_id, match, **kwargs)


def _topic_slug(topic: str) -> str:
    """A short, filesystem-safe slug from a topic, for the output stem."""
    base = "".join(c if c.isalnum() else "-" for c in (topic or "").lower())
    base = "-".join(p for p in base.split("-") if p)[:48]
    return base or "tema"


def run_topic_video(profile_id: str, topic: str, *,
                    source_text: str = "", audience: str = "",
                    on_step: StepCb = _noop_step,
                    check_cancel: CancelCb = _noop_cancel,
                    do_video: bool = True,
                    do_upload: bool = False,
                    video_format: str = "reel") -> dict:
    """Generate a topic/educational video (no match): clean celebration backdrop
    + logo, narration and subtitles.

    `topic` is the subject ("nuevas reglas del Mundial"). If `source_text` is
    given, the narration is grounded ONLY in that text; otherwise the model
    explains the topic without fabricating facts. Returns a result dict.
    """
    from .video_format import get_format
    cfg = BrandProfile(profile_id)
    fmt = get_format(video_format)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    stem = f"topic_{_topic_slug(topic)}_{stamp}"
    result: dict = {"type": "topic", "topic": topic, "format": fmt.key}

    # --- 1. Narration -------------------------------------------------
    on_step("narrate", f"Writing narration for «{topic}»")
    from .narrator import narrate_topic, topic_metadata
    narration = narrate_topic(
        topic, language=cfg.LANGUAGE, system_preamble=cfg.system_preamble,
        provider=cfg.LLM_PROVIDER, video_format=fmt.key,
        source_text=source_text, audience=audience)
    result["narration"] = narration
    if check_cancel():
        return {**result, "status": "cancelled"}

    # --- 1b. Polish: make the script sound human ----------------------
    # No match guardrail here (there is no match to verify against) — the
    # grounding is the user's own text or the no-fabrication rule. We still run
    # the deterministic Spanish polish so the spoken script reads naturally.
    on_step("polish", "Reviewing narration so it sounds natural")
    from .text_polish import polish
    narration = polish(narration, language=cfg.LANGUAGE, provider=cfg.LLM_PROVIDER)
    result["narration"] = narration

    # --- 2. YouTube metadata -----------------------------------------
    on_step("metadata", "Generating YouTube metadata")
    meta = topic_metadata(topic, narration, language=cfg.LANGUAGE,
                          provider=cfg.LLM_PROVIDER, is_short=(fmt.key == "reel"),
                          competition=cfg.COMPETITION)
    result["metadata"] = meta
    if check_cancel():
        return {**result, "status": "cancelled"}

    # --- 3. Backdrop + voice + video ---------------------------------
    video_path = None
    if do_video:
        on_step("media", "Generating clean celebration backdrop")
        from .media_provider import build_topic_backdrop
        backdrop = build_topic_backdrop(cfg, _topic_slug(topic) + "_" + stamp,
                                        fmt=fmt, on_step=on_step)

        on_step("voice", "Synthesising narration voice + subtitles")
        from .voice_generator import synthesize
        audio_path, subtitles = synthesize(cfg, narration, name=stem)

        on_step("video", "Assembling .mp4")
        from .video_assembler import assemble_plain
        video_path = assemble_plain(cfg, stem, backdrop, audio_path, subtitles, fmt=fmt)
        result["video"] = str(video_path)

    # --- 4. Upload to YouTube (optional) -----------------------------
    if (do_upload or cfg.AUTO_UPLOAD) and video_path:
        on_step("upload", f"Uploading to YouTube ({cfg.YOUTUBE_PRIVACY})")
        try:
            from .publishers import upload_youtube
            result["youtube_url"] = upload_youtube(cfg, video_path, meta)
            result["youtube_privacy"] = cfg.YOUTUBE_PRIVACY
        except Exception as e:  # noqa: BLE001
            on_step("upload", f"Auto-upload failed: {e}")
            result["upload_error"] = str(e)

    # --- 5. Persist content record -----------------------------------
    record = {**result, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    out = cfg.CONTENT_DIR / f"{stem}.json"
    _keep_published_url(out, record)
    out.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    result["status"] = "done"
    result["record_path"] = str(out)
    on_step("done", f"Finished «{topic}»")
    return result
