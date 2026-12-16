"""
voice_generator.py — synthesize the narration voice and word-timed subtitles.

TTS_PROVIDER:
    edge        Edge-TTS (Microsoft) — FREE, no API key, es-AR/es-ES/es-MX +
                more, supports rate/pitch for excitement and emits subtitles in
                one pass.
    elevenlabs  ElevenLabs — higher quality, needs ELEVEN_LABS* keys in .env;
                uses the with-timestamps endpoint to recover word subtitle cues.
    kokoro      Kokoro-82M, run on this machine — FREE, no key, no service to
                refuse; sentence-level subtitles. The channel's voice since 16
                December 2026: Dora (ef_dora), see _kokoro.
    gtts        gTTS (Google Translate) — FREE, no key; flatter voice, sentence-
                level subtitles. Also the automatic fallback behind every other
                provider (see synthesize).
    piper       Piper local/offline (no subtitles here).

Returns (audio_path, subtitles) where subtitles is a list of
{start, end, text} cues (seconds) usable for burned-in or SRT subtitles.
"""

import asyncio
import re
import time
from pathlib import Path

from core.brand_config import BrandProfile


def _collapse_stretched(text: str) -> str:
    """Collapse a stretched letter (3+ repeats) down to a single one.

    'GOOOL' / 'GOOOOOL' -> 'GOL', 'golazooo' -> 'golazo', 'siiiii' -> 'si'. The
    TTS voices (especially ElevenLabs) stumble when they try to hold a drawn-out
    vowel, so we say a clean 'gol'. Only 3+ repeats are collapsed, so legitimate
    Spanish double letters ('carro', 'perro', 'llegar') are left untouched.
    Subtitles use the raw text; only the spoken audio is normalised.
    """
    return re.sub(r"(.)\1{2,}", r"\1", text)


# English words a Spanish narration carries anyway, and how to spell them so a
# Spanish voice says them right. Edge-TTS's neural voices accept no SSML
# <phoneme> and do not code-switch: es-ES-Alvaro reads "League" with Spanish
# letter values ("le-a-gu-e") and "like" as "LEE-keh". Since the engine gives us
# no other lever, the spelling IS the lever — hand it a Spanish spelling that
# sounds like the English word.
#
# Earned its place by frequency, not by guesswork: "like" appears 162 times
# across the generated narrations (every video ends with "deja tu like") and
# "League" in every Champions and Europa League recap.
#
# Proper nouns are deliberately absent. A stadium or a player's name is a rabbit
# hole with no correct answer — "Signal Iduna Park" has no Spanish spelling that
# is more right than the current one — and a bad guess there is worse than the
# accent it replaces.
_ES_RESPELL = {
    "league": "lig",
    "like": "laik",
    "likes": "laiks",
    "hat-trick": "jat-trik",
    "hat trick": "jat trik",
    "penalty": "penalti",
    "penalties": "penaltis",
    "show": "chou",
}

# Respellings that must NOT reach the subtitles: "lig" and "laik" are spoken
# spellings, not words, and burning them into the video would trade a
# mispronounced word for a misspelled one. "penalti" is missing on purpose —
# it is the real Spanish word, so it is already the right thing to SHOW.
_SPEECH_ONLY = {"lig", "laik", "laiks", "jat-trik", "jat trik", "chou"}

# Longest first so "hat trick" wins over a bare "hat", and word-bounded so
# "liga" and "aliketa" are never touched.
_RESPELL_ALT = "|".join(re.escape(k) for k in
                        sorted(_ES_RESPELL, key=len, reverse=True))
_RESPELL_RE = re.compile(rf"\b(?:{_RESPELL_ALT})\b", re.IGNORECASE)
_RESTORE = {v: k for k, v in _ES_RESPELL.items() if v in _SPEECH_ONLY}
_RESTORE_ALT = "|".join(re.escape(k) for k in
                        sorted(_RESTORE, key=len, reverse=True))
_RESTORE_RE = re.compile(rf"\b(?:{_RESTORE_ALT})\b", re.IGNORECASE)


# Acronyms said the English way. A Spanish voice spells an acronym out with the
# Spanish names of its letters, so "nuestro MVP" came out "eme uve pe" — from
# Edge's Álvaro and from every voice tried as his stand-in — where a Spanish
# commentator says "em-bi-pí". Handed over as ONE lower-case word: capitals would
# be spelled out again (the words above keep theirs, see _match_case), and three
# words would leave three subtitle cues that no restore folds back into one.
_ES_ACRONYMS = {"MVP": "embipí"}
_ACRONYM_RE = re.compile(rf"\b(?:{'|'.join(_ES_ACRONYMS)})\b")
_ACRONYM_BACK = {said: written for written, said in _ES_ACRONYMS.items()}
_ACRONYM_BACK_RE = re.compile(rf"\b(?:{'|'.join(_ACRONYM_BACK)})\b", re.IGNORECASE)


# A minute after "al" — "Al 83, cambio en el Barcelona", the way every
# substitution and many narrations put it — came out "a ochenta y tres" from
# Dora, and "Al minuto 83" no better: an unstressed "al" opening a sentence (and
# each sentence is said on its own) is all but swallowed; a speech recogniser
# heard "El minuto 83". "En el minuto 83" it says clearly, so that is what the
# voice is handed, and the subtitle reads the same, because the cues come from
# the text the voice was given. A score ("al 2-0") or a share ("al 60 %") is not
# a minute and is left alone.
_AL_MINUTE = re.compile(
    r"\b([Aa])l (?:minuto )?(\d{1,3})\b(?!\s*(?:[-–:]\s*\d|%|por ciento))")


def _en_el_minuto(m: re.Match) -> str:
    return f"{'E' if m.group(1) == 'A' else 'e'}n el minuto {m.group(2)}"


def _match_case(sample: str, word: str) -> str:
    """Give `word` the capitalisation `sample` was written with, so a shouted
    '¡Dale LIKE!' stays shouted and 'Champions League' keeps its capital."""
    if sample.isupper() and len(sample) > 1:
        return word.upper()
    if sample[:1].isupper():
        return word[:1].upper() + word[1:]
    return word


def _respell_for_speech(text: str, language: str) -> str:
    """Rewrite the English words above with Spanish spellings, for the AUDIO.

    Spanish only: an English voice reading an English narration needs none of
    this, and applying it there would break the words it is meant to fix.
    """
    if not (language or "").lower().startswith("es"):
        return text
    text = _AL_MINUTE.sub(_en_el_minuto, text)
    text = _ACRONYM_RE.sub(lambda m: _ES_ACRONYMS[m.group(0)], text)
    return _RESPELL_RE.sub(
        lambda m: _match_case(m.group(0), _ES_RESPELL[m.group(0).lower()]), text)


def _punctuate(cues: list[dict], text: str) -> list[dict]:
    """Give each word cue its token from the narration, punctuation included.

    Word boundaries carry the bare word ("GOL", "pareció"), but the subtitles
    break lines at sentence ends and the scene timeline finds the closing
    question by its "?" — so each cue takes the matching token of the text,
    read in order, exact matches first and a prefix match as the fallback.
    """
    tokens = text.split()

    def key(s: str) -> str:
        return re.sub(r"[^\w]", "", s.lower())

    j = 0
    for cue in cues:
        want = key(cue.get("text", ""))
        if not want:
            continue
        window = range(j, min(j + 4, len(tokens)))
        hit = next((k for k in window if key(tokens[k]) == want), None)
        if hit is None:
            hit = next((k for k in window if key(tokens[k])
                        and (key(tokens[k]).startswith(want) or want.startswith(key(tokens[k])))),
                       None)
        if hit is not None:
            cue["text"] = tokens[hit]
            j = hit + 1
    return cues


def _restore_spelling(cues: list[dict]) -> list[dict]:
    """Put the real words back into the subtitle cues.

    The TTS engines derive their cue text from the string we HAND them, so
    without this the burned-in subtitles would read "deja tu laik".
    """
    for c in cues:
        text = _RESTORE_RE.sub(
            lambda m: _match_case(m.group(0), _RESTORE[m.group(0).lower()]),
            c.get("text", ""))
        c["text"] = _ACRONYM_BACK_RE.sub(lambda m: _ACRONYM_BACK[m.group(0).lower()], text)
    return cues


def _is_high_energy(text: str) -> bool:
    """True when the narration reads like an excited shout (many CAPS / '¡!')."""
    shouts = text.count("¡") + text.count("!")
    caps_words = sum(1 for w in text.split() if len(w) > 2 and w.isupper())
    return shouts >= 4 or caps_words >= 3


def _bump(pct: str, by: int) -> str:
    """Increase a '+18%' rate string by `by` percentage points."""
    try:
        n = int(pct.replace("%", "").replace("+", "") or 0)
    except ValueError:
        n = 0
    return f"{n + by:+d}%"


def _bump_hz(hz: str, by: int) -> str:
    """Increase a '+12Hz' pitch string by `by` Hz."""
    try:
        n = int(hz.replace("Hz", "").replace("+", "") or 0)
    except ValueError:
        n = 0
    return f"{n + by:+d}Hz"


def _edge(text: str, voice: str, rate: str, audio_path: Path,
          pitch: str = "+0Hz", volume: str = "+12%") -> list[dict]:
    import edge_tts

    cues: list[dict] = []

    async def run():
        # Word boundaries, not sentence ones: the reel's scenes and captions
        # follow the voice word by word, and spreading a sentence's duration
        # over its words by their length put a goal's shout up to seconds off.
        communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch,
                                           volume=volume, boundary="WordBoundary")
        with open(audio_path, "wb") as f:
            async for chunk in communicate.stream():
                # Newer edge-tts emits SentenceBoundary; older ones WordBoundary.
                # Both carry offset/duration in 100-nanosecond ticks.
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] in ("SentenceBoundary", "WordBoundary"):
                    start = chunk["offset"] / 1e7
                    dur = chunk["duration"] / 1e7
                    cues.append({"start": start, "end": start + dur,
                                 "text": chunk["text"],
                                 "granularity": chunk["type"]})

    asyncio.run(run())
    return cues


# gTTS speaks one accent per Google domain, and the Edge voice id already names
# the region the channel speaks ("es-ES-AlvaroNeural" -> google.es), so the
# fallback keeps the accent instead of switching a Spain channel to Mexican.
_GTTS_TLD = {"ES": "es", "MX": "com.mx", "US": "us", "GB": "co.uk"}


def _rate_to_tempo(rate: str) -> float:
    """'+16%' -> 1.16, clamped to what ffmpeg's atempo takes in one pass."""
    try:
        n = int(rate.replace("%", "").replace("+", "") or 0)
    except ValueError:
        n = 0
    return min(max(1 + n / 100, 0.5), 2.0)


def _gtts(text: str, language: str, audio_path: Path, voice: str = "",
          rate: str = "+0%") -> list[dict]:
    """Google Translate TTS — the free voice that stands in when Edge refuses.

    gTTS hands back audio and no timing at all, which would ship the video
    without its subtitles. So each sentence is synthesised on its own and
    measured: its cue is exactly where its audio sits in the joined track — the
    same SentenceBoundary shape Edge emits — and word_cues() takes it from
    there. It also reads at a flat ~150 words a minute, well under the profile's
    narrator, so the profile's rate is applied with atempo to keep the pace (and
    the reel's length) close to what Edge would have produced.
    """
    import subprocess
    import tempfile

    from gtts import gTTS
    from imageio_ffmpeg import get_ffmpeg_exe
    from moviepy import AudioFileClip

    region = re.match(r"[a-z]{2}-([A-Z]{2})-", voice or "")
    tld = _GTTS_TLD.get(region.group(1), "com") if region else "com"
    tempo = _rate_to_tempo(rate)
    # A piece with no letters or digits ("…") makes gTTS raise, so drop it.
    sentences = [s for s in re.split(r"(?<=[.!?…])\s+", text.strip())
                 if re.search(r"\w", s)]

    cues: list[dict] = []
    t = 0.0
    with tempfile.TemporaryDirectory() as tmp:
        parts = []
        for i, sentence in enumerate(sentences):
            part = Path(tmp) / f"{i:03d}.mp3"
            gTTS(text=sentence, lang=language, tld=tld).save(str(part))
            clip = AudioFileClip(str(part))
            try:
                secs = float(clip.duration) / tempo
            finally:
                clip.close()
            cues.append({"start": t, "end": t + secs, "text": sentence,
                         "granularity": "SentenceBoundary"})
            t += secs
            parts.append(part)
        listing = Path(tmp) / "parts.txt"
        listing.write_text("".join(f"file '{p}'\n" for p in parts))
        subprocess.run([get_ffmpeg_exe(), "-y", "-loglevel", "error",
                        "-f", "concat", "-safe", "0", "-i", str(listing),
                        "-filter:a", f"atempo={tempo}", str(audio_path)],
                       check=True)
    return cues


def _eleven_keys() -> list[str]:
    """All ELEVEN_LABS* keys from the environment, in declaration order."""
    import os
    keys = []
    for name, val in os.environ.items():
        if name.upper().startswith("ELEVEN_LABS") and val.strip():
            keys.append((name, val.strip()))
    keys.sort(key=lambda kv: kv[0])  # ELEVEN_LABS, ELEVEN_LABS2, ...
    return [v for _, v in keys]


def _elevenlabs(text: str, voice_id: str, audio_path: Path,
                model: str = "eleven_multilingual_v2") -> list[dict]:
    """ElevenLabs TTS with character-level timestamps -> word subtitle cues.

    Tries each ELEVEN_LABS* key in turn so a key that is out of quota (or, for
    library voices, on the free tier -> 402) rolls over to the next one. Premade
    voices (Adam, Bill) work on the free tier; library voices need a paid plan.
    """
    import base64
    import json
    import urllib.error
    import urllib.request

    keys = _eleven_keys()
    if not keys:
        raise RuntimeError("No ELEVEN_LABS* API key in environment / .env")

    body = json.dumps({
        "text": text,
        "model_id": model,
        "voice_settings": {"stability": 0.4, "similarity_boost": 0.8,
                           "style": 0.6, "use_speaker_boost": True},
    }).encode()
    url = (f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
           f"/with-timestamps")

    last_err = None
    for key in keys:
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "xi-api-key": key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                payload = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            last_err = f"{e.code} {e.read()[:200].decode('utf-8', 'replace')}"
            continue
    else:
        raise RuntimeError(f"ElevenLabs request failed on all keys: {last_err}")

    audio_path.write_bytes(base64.b64decode(payload["audio_base64"]))

    # Build word-level cues from per-character timestamps.
    align = payload.get("alignment") or {}
    chars = align.get("characters") or []
    starts = align.get("character_start_times_seconds") or []
    ends = align.get("character_end_times_seconds") or []
    cues: list[dict] = []
    word, w_start = "", None
    for ch, st, en in zip(chars, starts, ends):
        if ch.isspace():
            if word:
                cues.append({"start": w_start, "end": en, "text": word,
                             "granularity": "WordBoundary"})
                word, w_start = "", None
        else:
            if w_start is None:
                w_start = st
            word += ch
    if word and w_start is not None:
        cues.append({"start": w_start, "end": ends[-1] if ends else w_start,
                     "text": word, "granularity": "WordBoundary"})
    return cues


# Kokoro (hexgrad/Kokoro-82M, Apache-2.0) runs on this Mac: no service to refuse,
# no key, no quota. Its Spanish woman's voice, Dora (ef_dora), became the
# channel's fixed voice on 16 December 2026, the evening Edge refused again and
# again. The model takes seconds to load and the scheduler runs for days, so it
# is loaded once, on first use, and kept.
_KOKORO: dict = {}

# The commentator treatment of the "deportivo" style, as in the sample the
# channel's owner chose: low rumble cut, a little less boom, more presence where
# speech cuts through the music, and a compressor that keeps every word up front.
_SPORTY = ("highpass=f=90,equalizer=f=220:width_type=o:width=1.2:g=-2,"
           "equalizer=f=3200:width_type=o:width=1.5:g=4,"
           "acompressor=threshold=-20dB:ratio=3.5:attack=5:release=60:makeup=3,"
           "loudnorm=I=-16:TP=-1.5:LRA=7")
_PLAIN = "loudnorm=I=-16:TP=-1.5:LRA=7"


def _for_kokoro(text: str) -> str:
    """What Kokoro's phonemiser (espeak) would misread: a score "0-3" is said
    "0 a 3", stoppage time "90+4" "90 más 4", and a word in capitals ("¡GOL!")
    is lowered, so it is read as a word rather than spelled out.

    And a sentence that opens on an R gets a pause in front of it. Every reel
    opens "Resumen del…", and Dora, starting cold on that R, was heard saying
    "esumen" — a speech recogniser heard "Presumen". Led in by "…" the R comes
    out whole ("Resumen", alone and under the kick-off whistle and impact), for
    about 0.15 s; sentences opening on other letters were heard the same either
    way, so they are left as they are."""
    text = re.sub(r"\b(\d+)\s*-\s*(\d+)\b", r"\1 a \2", text)
    text = re.sub(r"\b(\d+)\s*\+\s*(\d+)\b", r"\1 más \2", text)
    text = re.sub(r"\b[A-ZÁÉÍÓÚÜÑ]{2,}\b", lambda m: m.group(0).lower(), text)
    return "… " + text if re.match(r"[¡¿«\"']?[Rr]", text) else text


def _short_espeak_data() -> None:
    """Give espeak a copy of its data under a short path when the real one is long.

    espeak-ng keeps its data path in a 160-byte buffer: handed a longer one it
    silently falls back to the path it was built with — a CI runner's, absent
    here — and dies on "phontab: No such file or directory". The checkout's own
    venv (102 bytes) is fine; a worktree under the scratchpad was not. A link
    does not do: phonemizer resolves the path before handing it over. So a copy
    (19 MB), made once.
    """
    import shutil
    import tempfile

    import espeakng_loader
    from misaki import espeak  # noqa: F401 — sets the path this then replaces
    from phonemizer.backend.espeak.wrapper import EspeakWrapper

    data = espeakng_loader.get_data_path()
    if len(data) < 120:
        return
    short = Path(tempfile.gettempdir()) / "f88-espeak-ng-data"
    if not (short / "phontab").exists():
        shutil.copytree(data, short, dirs_exist_ok=True)
    EspeakWrapper.set_data_path(str(short))


def _kokoro(text: str, voice: str, rate: str, audio_path: Path,
            style: str = "") -> list[dict]:
    """Kokoro on this machine. Like gTTS it gives no word timings in Spanish, so
    each sentence is said on its own and its cue is where its audio sits in the
    joined track; `style` "deportivo" adds the commentator treatment."""
    import subprocess
    import tempfile

    import numpy as np
    import soundfile as sf
    from imageio_ffmpeg import get_ffmpeg_exe

    if "pipeline" not in _KOKORO:
        from kokoro import KPipeline
        _short_espeak_data()
        _KOKORO["pipeline"] = KPipeline(lang_code="e", repo_id="hexgrad/Kokoro-82M")
    say = _KOKORO["pipeline"]
    speed = _rate_to_tempo(rate)
    sentences = [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if re.search(r"\w", s)]
    gap = np.zeros(int(24000 * 0.08), dtype=np.float32)
    parts, cues, t = [], [], 0.0
    for sentence in sentences:
        audio = np.concatenate([np.asarray(a, dtype=np.float32) for _, _, a in
                                say(_for_kokoro(sentence), voice=voice, speed=speed)])
        secs = len(audio) / 24000
        cues.append({"start": t, "end": t + secs, "text": sentence,
                     "granularity": "SentenceBoundary"})
        parts += [audio, gap]
        t += secs + len(gap) / 24000
    if not parts:
        raise RuntimeError("Kokoro was handed nothing to say")
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "kokoro.wav"
        sf.write(str(wav), np.concatenate(parts), 24000)
        subprocess.run([get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(wav),
                        "-af", _SPORTY if style == "deportivo" else _PLAIN,
                        "-ar", "44100", "-b:a", "192k", str(audio_path)], check=True)
    return cues


def _speak(cfg: BrandProfile, engine: str, text: str, rate: str, pitch: str,
           audio_path: Path) -> list[dict]:
    """Synthesise `text` to `audio_path` on one engine and return its cues."""
    # Spanish spellings for the English words the narration carries, so the
    # voice says "lig" and "laik" rather than reading them as Spanish. NOT for
    # ElevenLabs: its multilingual model code-switches on its own, so handing it
    # a phonetic spelling would break a word it already pronounces correctly.
    if engine != "elevenlabs":
        spoken = _respell_for_speech(text, cfg.LANGUAGE)
    else:
        spoken = text

    if engine == "elevenlabs":
        # ElevenLabs has no SSML prosody, so the goal-shout boost doesn't
        # apply; the emotion comes from the voice itself.
        model = getattr(cfg, "TTS_MODEL", "eleven_multilingual_v2")
        return _elevenlabs(spoken, cfg.TTS_VOICE, audio_path, model=model)
    if engine == "kokoro":
        return _kokoro(spoken, cfg.TTS_VOICE, rate, audio_path,
                       style=getattr(cfg, "TTS_STYLE", ""))
    if engine == "gtts":
        return _gtts(spoken, cfg.LANGUAGE, audio_path, voice=cfg.TTS_VOICE,
                     rate=rate)
    # edge, or piper/unknown -> edge as the safe default
    return _edge(spoken, cfg.TTS_VOICE, rate, audio_path, pitch=pitch)


# How long to wait before asking the configured voice again, each time it fails.
# Edge is a free service that now and then answers nothing for a while: on 16
# December 2026, around 21:00, it said "No audio was received" for Girona 0-3
# Alavés and then for Reus FC Reddis 1-2 Real Sociedad, and both reels went out in
# the fallback voice — while the very same scripts went through minutes later. A
# blip must not cost a video its voice, so the fallback waits out about two
# minutes of it first. Against an outage (the 403s of October) it only delays
# each video by as much.
_RETRY_WAITS = (10, 30, 90)
# An engine on this machine has nobody to wait for: what failed fails again.
_LOCAL_ENGINES = {"kokoro"}


def _speak_patiently(cfg: BrandProfile, engine: str, text: str, rate: str, pitch: str,
                     audio_path: Path, waits: tuple = ()) -> list[dict]:
    """_speak, asked again after each of `waits` seconds while it fails."""
    for wait in waits:
        try:
            return _speak(cfg, engine, text, rate, pitch, audio_path)
        except Exception as e:  # noqa: BLE001
            print(f"[Voice] {engine} failed ({str(e)[:160]}) — asking again in {wait}s")
            time.sleep(wait)
    return _speak(cfg, engine, text, rate, pitch, audio_path)


def _alert_fallback(cfg: BrandProfile, failed: str, fallback: str) -> None:
    """Tell a human, at most once a day, that videos are going out in the
    fallback voice.

    The fallback keeps the channel publishing, which is exactly what hid the
    Edge outage: from 10 October every reel went out in gTTS's voice instead of
    Álvaro's, the log said so once per video in a file nobody reads, and it took
    the channel's owner hearing the wrong voice weeks later to find it.
    """
    import json
    import subprocess

    message = (f"La voz configurada ({failed}) está fallando: los vídeos salen "
               f"con la voz de reserva ({fallback}).")
    try:
        stamp = cfg.OUTPUT_DIR / ".voice_fallback_notified"
        if stamp.exists() and time.time() - stamp.stat().st_mtime < 24 * 3600:
            return
        subprocess.run(
            ["osascript", "-e", f"display notification {json.dumps(message)} "
                                f"with title {json.dumps('F88tball — voz de reserva')}"],
            check=False, capture_output=True, timeout=10)
        stamp.touch()
    except Exception:  # noqa: BLE001 — an alert must never cost a video
        pass


def synthesize(cfg: BrandProfile, text: str, name: str = "narration") -> tuple[Path, list[dict]]:
    """Synthesize narration audio + subtitle cues for a profile.

    `name` lets callers (e.g. the daily digest) write distinct files per segment
    so concurrent/sequential segments don't overwrite each other's audio.
    """
    audio_path = cfg.IMAGE_DIR.parent / f"{name}.mp3"
    audio_path.parent.mkdir(parents=True, exist_ok=True)

    # Normalise stretched letters (GOOOL -> GOL) so the voice sounds natural.
    text = _collapse_stretched(text)

    rate, pitch = cfg.TTS_RATE, getattr(cfg, "TTS_PITCH", "+0Hz")
    # Goal-shout boost: Edge-TTS has no emotional styles, so when the narration
    # is full of shouts (¡GOL!, lots of CAPS/exclamations) lift the whole
    # track's energy a notch — it reads more like a real play-by-play.
    if _is_high_energy(text):
        rate = _bump(rate, 6)
        pitch = _bump_hz(pitch, 6)

    # The configured engine ALWAYS goes first and gTTS stands behind it. Edge is
    # free but it is somebody else's service: on 10 October 2026 Microsoft
    # started answering every synthesis with a bare 403, and with no second
    # voice each match that finished got no video at all. The cause was a new
    # Sec-MS-GEC token version ("1-…" became "2-…") that edge-tts only caught up
    # with in 7.3.1 on 13 October, hence the floor in pyproject. Asking the
    # configured engine first on EVERY call means the channel returns to its own
    # voice the moment Edge answers again, without anybody touching a setting.
    chain = [cfg.TTS_PROVIDER]
    if cfg.TTS_PROVIDER != "gtts":
        chain.append("gtts")
    for i, engine in enumerate(chain):
        try:
            # Every engine but the last is waited for (see _RETRY_WAITS); the
            # last has nothing behind it to wait for, and a local one nobody.
            waited = i < len(chain) - 1 and engine not in _LOCAL_ENGINES
            cues = _speak_patiently(cfg, engine, text, rate, pitch, audio_path,
                                    _RETRY_WAITS if waited else ())
            break
        except Exception as e:  # noqa: BLE001
            if i == len(chain) - 1:
                raise
            print(f"[Voice] {engine} failed ({str(e)[:160]}) — "
                  f"falling back to {chain[i + 1]}")
            _alert_fallback(cfg, engine, chain[i + 1])

    # The cues came back spelled the way the ENGINE was fed; the viewer must
    # read the real words.
    cues = _restore_spelling(cues)
    if cues and cues[0].get("granularity") == "WordBoundary":
        cues = _punctuate(cues, text)

    # Sentence-level cues are already readable lines; only word-level cues
    # need grouping into ~8-word subtitle lines.
    if cues and cues[0].get("granularity") == "SentenceBoundary":
        subtitles = [{"start": c["start"], "end": c["end"], "text": c["text"]} for c in cues]
    elif cues:
        subtitles = _group_cues(cues)
    else:
        subtitles = []
    return audio_path, subtitles


def word_cues(subtitles: list[dict]) -> list[dict]:
    """Split sentence cues into per-word cues for karaoke-style captions.

    Cues that carry their words' real timings ("words", from word boundaries)
    hand those on as they are; a sentence-level cue (gTTS) has its duration
    spread across its words in proportion to their length.
    """
    words = []
    for cue in subtitles:
        if cue.get("words"):
            words.extend(dict(w) for w in cue["words"])
            continue
        toks = cue["text"].split()
        if not toks:
            continue
        span = max(cue["end"] - cue["start"], 0.01)
        weights = [len(t) + 1 for t in toks]
        wsum = sum(weights)
        t = cue["start"]
        for tok, w in zip(toks, weights, strict=True):
            dur = span * (w / wsum)
            words.append({"start": t, "end": t + dur, "text": tok})
            t += dur
    return words


def _group_cues(word_cues: list[dict], words_per_line: int = 8) -> list[dict]:
    """Word cues into subtitle lines — at most `words_per_line` words, never
    across a sentence end — each keeping its words' own timings ("words"),
    which word_cues() then hands on instead of re-estimating them."""
    lines, chunk = [], []
    for cue in word_cues:
        chunk.append(cue)
        if len(chunk) == words_per_line or cue["text"].rstrip("»”\"')").endswith((".", "!", "?")):
            lines.append(chunk)
            chunk = []
    if chunk:
        lines.append(chunk)
    return [{"start": c[0]["start"], "end": c[-1]["end"],
             "text": " ".join(w["text"] for w in c),
             "words": [{"start": w["start"], "end": w["end"], "text": w["text"]} for w in c]}
            for c in lines]


def write_srt(subtitles: list[dict], dest: Path) -> Path:
    """Write subtitles to an .srt file (also useful for YouTube captions)."""
    def ts(seconds: float) -> str:
        h, rem = divmod(int(seconds), 3600)
        m, s = divmod(rem, 60)
        ms = int((seconds - int(seconds)) * 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    lines = []
    for i, cue in enumerate(subtitles, 1):
        lines.append(str(i))
        lines.append(f"{ts(cue['start'])} --> {ts(cue['end'])}")
        lines.append(cue["text"])
        lines.append("")
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest
