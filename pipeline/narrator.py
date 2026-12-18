"""
narrator.py — turn raw match data into an exciting broadcaster narration.

The LLM is given ONLY the factual match data (teams, score, scorers, minutes)
plus the profile's system_preamble (brand/persona). It must never invent
scores or scorers — that is enforced downstream by the guardrail (expert level).

Multi-language: ES / EN / FR / IT, selected by the profile language.
"""

import re

from core import competitions
from core.llm import call_llm, json_object

from .match_monitor import Match, MissedPenalty
from .wc_calendar import _phase_for

_LANG_NAME = {
    "es": "Spanish", "en": "English", "fr": "French", "it": "Italian",
}


def _hides_venue(match: Match) -> bool:
    # Whether the stadium must never be named. That is the World Cup's rule, not
    # a universal one — a league match is precisely where naming the ground adds
    # colour ("en el Sardinero") — so the answer comes from the competition
    # preset instead of a hardcoded name check.
    return competitions.hides_venue(match.competition)

# ESPN team name -> Spanish. Covers every nation in the World Cup 2026 field; an
# unknown name falls through to its English form so a title is never blank.
# Shared by the single-match title and the daily digest (which imports it here).
_TEAMS_ES = {
    "Algeria": "Argelia", "Argentina": "Argentina", "Australia": "Australia",
    "Austria": "Austria", "Belgium": "Bélgica",
    "Bosnia-Herzegovina": "Bosnia-Herzegovina", "Brazil": "Brasil",
    "Canada": "Canadá", "Cape Verde": "Cabo Verde", "Colombia": "Colombia",
    "Congo DR": "RD del Congo", "Croatia": "Croacia", "Curaçao": "Curazao",
    "Czechia": "Chequia", "Ecuador": "Ecuador", "Egypt": "Egipto",
    "England": "Inglaterra", "France": "Francia", "Germany": "Alemania",
    "Ghana": "Ghana", "Haiti": "Haití", "Iran": "Irán", "Iraq": "Irak",
    "Ivory Coast": "Costa de Marfil", "Japan": "Japón", "Jordan": "Jordania",
    "Mexico": "México", "Morocco": "Marruecos", "Netherlands": "Países Bajos",
    "New Zealand": "Nueva Zelanda", "Norway": "Noruega", "Panama": "Panamá",
    "Paraguay": "Paraguay", "Portugal": "Portugal", "Qatar": "Catar",
    "Saudi Arabia": "Arabia Saudita", "Scotland": "Escocia",
    "Senegal": "Senegal", "South Africa": "Sudáfrica",
    "South Korea": "Corea del Sur", "Spain": "España", "Sweden": "Suecia",
    "Switzerland": "Suiza", "Tunisia": "Túnez", "Türkiye": "Turquía",
    "United States": "Estados Unidos", "Uruguay": "Uruguay",
    "Uzbekistan": "Uzbekistán",
}


# ESPN club label -> the name a Spanish broadcaster actually says. Only the ones
# ESPN writes differently: it drops the linking word ("Racing Santander") or uses
# the English short form ("Athletic Club"). Everything else — Barcelona, Sevilla,
# Villarreal, Getafe — is already the Spanish name and falls through untouched.
# Covers LaLiga 2026/27 plus the sides that move between Primera and Hypermotion.
# No entry carries an article ("el Betis"): these names also render the
# scoreline, where "el Betis 2-1 Sevilla" would read as broken Spanish.
_CLUBS_ES = {
    "Racing Santander": "Racing de Santander",
    "Celta Vigo": "Celta de Vigo",
    "Atletico Madrid": "Atlético de Madrid",
    "Atlético Madrid": "Atlético de Madrid",
    "Deportivo": "Deportivo de La Coruña",
    "RC Celta Fortuna": "Celta Fortuna",
    "Real Sociedad II": "Real Sociedad B",
    "FC Andorra": "Andorra",
}


def _team_es(name: str) -> str:
    """The name to SAY/WRITE for a team: nations translated to Spanish, clubs
    normalised to their Spanish form. Unknown names pass through unchanged so a
    title is never blank."""
    return _TEAMS_ES.get(name) or _CLUBS_ES.get(name, name)


def _team_tag(name: str) -> str:
    """The text a team's HASHTAG is built from — not always its display name.
    Nations use their Spanish name (#Brasil). Clubs use ESPN's own label, which
    is already the term fans search (#RealMadrid, #RacingSantander): the display
    fixes above add linking words that only bloat a tag (#RacingDeSantander) or
    an article that breaks it outright (#ElBetis)."""
    return _TEAMS_ES.get(name, name)


def _scoreline_es(scoreline: str) -> str:
    """Translate both team names in a 'Home X-Y Away' scoreline to Spanish,
    keeping the score untouched ('Mexico 2-0 South Africa' -> 'México 2-0
    Sudáfrica'). Returns the original string if it doesn't match the shape."""
    m = re.match(r"\s*(.+?)\s+(\d{1,2}\s*-\s*\d{1,2})\s+(.+?)\s*$", scoreline or "")
    if not m:
        return scoreline
    return f"{_team_es(m.group(1).strip())} {m.group(2)} {_team_es(m.group(3).strip())}"


def _goal_min(s) -> int:
    """Parse a goal minute like '23' or '90+4' to an int for ordering. Records
    saved before espn._minute existed still carry ESPN's "45'+2", so the
    apostrophes are dropped here too rather than sorting that event last."""
    try:
        return int(str(s).replace("'", "").split("+")[0])
    except (ValueError, TypeError):
        return 999


def _was_comeback(match: Match) -> bool:
    """True if the team that WON the match was behind on the scoreboard at some
    point — i.e. it came from behind to win. Walks the goals in chronological
    order, tracking the running score. Needs goal events; returns False if the
    final result is a draw or the play-by-play is missing."""
    winner = match.winner
    if not winner or not match.goals:
        return False
    # Who each goal counts for comes from scoreline: an own goal is filed under
    # the side CREDITED with it (ESPN and the federation actas alike), and
    # flipping it here used to hand it to the wrong team. Goals that do not add
    # up to the result give None — no comeback is claimed on a guess.
    from .scoreline import running_scores
    ordered = sorted(match.goals, key=lambda x: _goal_min(x.minute))
    scores = running_scores(match, [("goal", g) for g in ordered])
    if scores is None:
        return False
    for _, (hg, ag) in scores:
        # Was the eventual winner trailing right now?
        if winner == match.home and hg < ag:
            return True
        if winner == match.away and ag < hg:
            return True
    return False


def _comment_question(match: Match) -> str:
    """The comment-bait question that MATCHES the real shape of the result, so
    the call to action never asks about a 'remontada' or a 'victoria' when the
    game was actually a draw (see closing_speech, which words it)."""
    from .closing_speech import comment_question
    return comment_question(match)


def describe_match(match: Match) -> str | None:
    """A short, NEUTRAL description of the match's character, to guide the
    narration's tone. Returns an English guidance string (the other facts are in
    English too) or None when the score is unknown.

    The wording is deliberately respectful — never humiliating. The LLM is asked
    to convey this character in its own varied words, so we describe the SHAPE of
    the result, not a fixed phrase to copy.
    """
    h, a = match.home_goals, match.away_goals
    if h is None or a is None:
        return None
    diff = abs(h - a)
    # A shootout means it was level after normal/extra time, even though there
    # is a winner. Treat that as a draw-in-play, not a clear win.
    pen = match.went_to_penalties or match.status == "PEN"
    draw = (h == a) and not pen

    parts = []
    if pen:
        winner = match.winner
        tail = (f" {winner} advanced." if winner else "")
        parts.append(
            "Very evenly matched — it stayed level and was settled on a penalty "
            f"shootout.{tail} Convey the tension and that both teams deserved "
            "credit.")
    elif draw:
        parts.append(
            "A balanced, evenly-contested match that ended in a draw. "
            "Convey the parity between the two sides.")
    elif diff >= 6:
        parts.append(
            "A dominant, one-sided win for the winner. Convey command and "
            "authority RESPECTFULLY — celebrate the winner's level, never mock "
            "or humiliate the losing side.")
    elif diff >= 2:
        parts.append(
            "A clear, comfortable win for the winner — they controlled the game "
            "and took the result with authority.")
    else:  # diff == 1
        parts.append(
            "A tight, hard-fought, intense match that the winner EARNED in a "
            "close duel. Convey how competitive and demanding it was and give "
            "the winner full credit for taking it. NEVER belittle the win — do "
            "NOT call it 'por la mínima', 'por poco' or any phrase that downplays "
            "the winner's merit; frame it as a hard-earned, deserved victory.")

    # A comeback only counts when the game was WON on goals (the winner was
    # behind and overturned it). A level game decided on penalties is not a
    # comeback even though there is a winner.
    if diff > 0 and not pen and _was_comeback(match):
        parts.append(
            f"It was a COMEBACK: {match.winner} fell behind and turned it around "
            "to win. Emphasise the fightback and character to recover.")

    return " ".join(parts)


def _fmt_date(d: str) -> str:
    """YYYY-MM-DD -> DD-MM-YYYY; returns the original if it doesn't match."""
    parts = (d or "").split("-")
    if len(parts) == 3 and len(parts[0]) == 4:
        y, m, day = parts
        return f"{day}-{m}-{y}"
    return d or ""


_NOT_SCORED = {"saved": "SAVED", "woodwork": "hit the woodwork", "wide": "off target"}


def _wood_line(w) -> str:
    """A shot off the woodwork, as a fact with a scene of its own."""
    part = {"bar": "THE BAR", "left post": "THE LEFT POST", "right post": "THE RIGHT POST"
            }.get(w.part, "THE POST")
    # The exact word, not a choice: offered "'larguero' or 'palo'", the model
    # put CE Europa's shot off the right post on the bar.
    said = "el larguero" if w.part == "bar" else "el palo"
    return (f"SHOT OFF {part} by {w.player} of {w.team} — tell it in one "
            f"short sentence saying it hit {said} — how it happened (a FACT): {w.description}")


def _kicks_line(match: Match) -> str:
    """Every kick of a shoot-out, side by side, scored and missed."""
    sides = []
    for team in (match.home, match.away):
        kicks = sorted((k for k in match.shootout if k.team == team), key=lambda k: k.number)
        if kicks:
            sides.append(f"{team}: " + ", ".join(
                f"{k.player} {'scored' if k.scored else 'missed'}" for k in kicks))
    return "; ".join(sides)


# A play-by-play note that says how a penalty came about: who drew it, who gave
# it away. Told with that penalty, not after it.
_PENALTY_WON = re.compile(r"draws a foul in the penalty area|penalty conceded by", re.IGNORECASE)
# ESPN's "draws a foul" came back as "dibuja la falta": said plainly, it cannot.
_DRAWS_A_FOUL = re.compile(r"\bdraws a foul in the penalty area\b", re.IGNORECASE)


def _plain(note: str) -> str:
    """A note in words the narrator will not translate word for word."""
    return _DRAWS_A_FOUL.sub("is brought down in the penalty area and wins the penalty", note)


def _miss_line(p: MissedPenalty) -> str:
    """A penalty that did not go in, as a fact of its own."""
    how = _NOT_SCORED.get(p.outcome, "not scored")
    if p.outcome == "saved" and p.keeper:
        how += f" by {p.keeper}"
    line = f"PENALTY NOT SCORED — taken by {p.player} of {p.team}, {how}"
    if p.description:
        line += f" — how it happened (a FACT): {p.description}"
    return line


# How each event's minute is led into, taken in turn so they do not all open
# "Al minuto…": told only to "vary", the narrator opened every sentence of a reel
# the same way. Each keeps the number where the reel looks for it (after "al",
# "el" or "minuto").
_LEADS = ('al {m}', 'en el {m}', 'minuto {m}', 'ya en el {m}', 'llega el {m} y',
          'corre el {m} cuando')
# Added time is a mouthful already ("90 más 1"): the plain forms only.
_LEADS_ADDED = ('en el {m}', 'ya en el {m}', 'minuto {m}')
_VAR_NO_GOAL = re.compile(r"VAR Decision: No Goal", re.IGNORECASE)
_VAR_RULED_OUT = re.compile(r"ruled out after a VAR review|OVERTURNED BY VAR", re.IGNORECASE)
_CARD_NOTE = re.compile(r"\bcard (?:upgraded|change|downgraded)\b", re.IGNORECASE)


def goal_meanings(match: Match) -> dict[int, str]:
    """What each goal did to the match, by id(goal): the first one, an
    equaliser, the one that puts a side ahead or completes a comeback, a
    player's second or third. Worked out here so the narrator can say it with
    feeling without keeping count — "completando el hat-trick" was said of a
    second goal — and {} when the goals do not add up to the result."""
    from .scoreline import credited_side, running_scores
    ordered = sorted(match.goals, key=lambda g: _goal_min(g.minute))
    scores = running_scores(match, [("goal", g) for g in ordered])
    if scores is None:
        return {}
    out: dict[int, str] = {}
    tally: dict[str, int] = {}
    trailed = {match.home: False, match.away: False}
    led = {match.home: False, match.away: False}
    for g, (before, _) in zip(ordered, scores, strict=True):
        side = credited_side(match, g)
        if side is None:
            continue
        mine, theirs = before if side == match.home else before[::-1]
        other = match.away if side == match.home else match.home
        if mine < theirs:
            trailed[side] = True
        if mine > theirs:
            led[side] = True
        if theirs > mine:
            led[other] = True
        gap = mine - theirs
        if mine + theirs == 0:
            means = "the first goal of the match"
        elif gap == -1:
            means = f"THE EQUALISER — it levels the match for {side}"
        elif gap == 0 and trailed[side]:
            means = f"it COMPLETES THE COMEBACK — {side} were behind and now lead"
        elif gap == 0:
            means = f"it puts {side} ahead" + (" again" if led[side] else "")
        elif gap < -1:
            means = f"it pulls one back for {side}"
        else:
            means = f"it extends {side}'s lead: their goal number {mine + 1}"
        if gap in (-1, 0) and _goal_min(g.minute) >= 88:
            means += ", in the closing minutes"
        if "own" not in (g.kind or "").lower() and g.player:
            tally[g.player] = n = tally.get(g.player, 0) + 1
            if n >= 2:
                means += {2: f"; it is {g.player}'s SECOND goal of the match (a 'doblete')",
                          3: f"; it is {g.player}'s THIRD (a 'triplete', a hat-trick)"
                          }.get(n, f"; it is {g.player}'s goal number {n} of the match")
        out[id(g)] = means
        if gap == 0:
            led[side] = True
    return out


def closing_line(match: Match) -> str:
    """The sentence a reel's narration ends on: the final score, said one of
    four ways from one match to the next, and how a level tie was settled."""
    from . import speech_text
    from .opening_speech import _the
    h, a = match.home_goals, match.away_goals
    home, away = _team_es(match.home), _team_es(match.away)
    line = (f"Y termina {h}-{a}.", f"Final del partido: {home} {h}-{a} {away}.",
            f"Pitido final: {h}-{a}.", f"Así acaba: {home} {h}-{a} {away}."
            )[speech_text.seed_of(match.fixture_id) % 4]
    if match.went_to_penalties:
        winner = match.winner
        how = (f"{_the(winner)} pasa {match.home_pens}-{match.away_pens} en los penaltis"
               if winner else f"{match.home_pens}-{match.away_pens} en los penaltis")
        return f"{line[:-1]}; {how}."
    return line


def _event_lines(match: Match, *, cards: bool, voice: bool) -> tuple[list[str], list[str], bool]:
    """(the events as lines for the model, the shoot-out kicks, whether extra
    time was played). One chronological list, in the order the reel's scenes
    follow."""
    from .scene_timeline import events_in_order, minute_key
    from .scoreline import credited_side, running_scores

    # The score each goal leaves, so the model never has to keep count. Left to
    # add them up itself it lost track in a long match: Rōnin FC 10-0 San
    # Lorenzo was narrated to a final "8-0" twice, and both were thrown out by
    # the guardrail. Omitted when the goals do not add up to the result
    # (scoreline gives None), rather than stating a running score nobody knows.
    ordered = sorted(match.goals, key=lambda x: _goal_min(x.minute))
    scores = running_scores(match, [("goal", g) for g in ordered])
    after = ({id(g): s for g, (_, s) in zip(ordered, scores, strict=True)}
             if scores else {})
    means = goal_meanings(match)

    def goal_body(g) -> str:
        kind = "penalty goal" if "Pen" in g.kind else (
            "own goal" if "Own" in g.kind else "goal")
        body = f"{kind} for {g.team}, scored by {g.player}"
        if kind == "own goal":
            # "own goal for Real Madrid, scored by Andrii Lunin" was told as
            # "autogol de Real Ávila": say whose net it went in and who it counts for.
            side = credited_side(match, g)
            his = (match.away if side == match.home else match.home) if side else ""
            body = (f"OWN GOAL — {g.player}{f' (of {his})' if his else ''} puts the ball "
                    f"into his own net{f'; it counts for {side}' if side else ''}")
        if id(g) in after:
            h, a = after[id(g)]
            body += f" (score now {match.home} {h}-{a} {match.away})"
        if id(g) in means:
            body += f" — what it means (a FACT, let it be heard): {means[id(g)]}"
        if g.description:
            body += " — how it happened (a FACT, narrate the finish and any " \
                    f"assist exactly as stated): {g.description}"
        return body

    # Flag a SECOND-YELLOW sending-off so the narrator says "doble amarilla,
    # expulsado" instead of an ambiguous "segunda amarilla". The parser already
    # marks such a red with `second_yellow=True` (ESPN emits the booking as a
    # Red event whose text reads "Second yellow card to ..."); we also keep the
    # seen-yellow fallback for any source that does not set the flag.
    seen_yellow: set[str] = set()
    card_body: dict[int, str] = {}
    for c in sorted(match.cards, key=lambda x: _goal_min(x.minute)):
        body = f"{c.color} card for {c.player} of {c.team}"
        double = getattr(c, "second_yellow", False) or \
            (c.color == "Red" and c.player in seen_yellow)
        if c.color == "Red" and double:
            body += (" — this RED is the player's SECOND yellow of the match, so "
                     "he is SENT OFF (double booking). Narrate it as an expulsion.")
        if c.reason:
            body += f" — reason (a FACT from the data, you MAY state it): {c.reason}"
        if c.color == "Yellow":
            seen_yellow.add(c.player)
        card_body[id(c)] = body

    # (minute key, the minute as written, what is told, what it is)
    timed: list[tuple[tuple[int, int], str, str, str]] = []
    for kind, ev in events_in_order(match):
        when = minute_key(ev.minute)
        if kind == "miss":
            timed.append((when, ev.minute, _miss_line(ev), "penalty"))
        elif kind == "woodwork":
            timed.append((when, ev.minute, _wood_line(ev), kind))
        elif kind == "goal":
            pen = "Pen" in (ev.kind or "")
            timed.append((when, ev.minute, goal_body(ev), "penalty" if pen else kind))
        elif kind == "card" and cards:
            timed.append((when, ev.minute, card_body[id(ev)], kind))
    # The play-by-play notes go in at their minute. Listed apart, after the
    # events, they were told after them: FC Cartagena 1-1 Sevilla had two shots
    # off the post, at 10 and 74, narrated after the equaliser at 85.
    kicks = []
    ruled_out = None                # the minute of the last goal the VAR ruled out
    for n in match.notes or []:
        minute, sep, text = n.partition(" · ")
        if not sep or minute.startswith("Penalty shoot-out"):
            kicks.append(n)
            continue
        when = minute_key(minute)
        # A card the VAR changed is told with that card, which the reel reads
        # out itself when the bookings are not the narrator's.
        if not cards and _CARD_NOTE.search(text):
            continue
        # "GOAL OVERTURNED BY VAR: X scores but the goal is ruled out" at 76 and
        # "VAR Decision: No Goal" at 77 are one decision, and were told as two:
        # "el VAR anula el gol… Al 77 el VAR confirma que no hay gol".
        if _VAR_RULED_OUT.search(text):
            ruled_out = when[0]
        elif _VAR_NO_GOAL.search(text) and ruled_out is not None \
                and 0 <= when[0] - ruled_out <= 3:
            continue
        won = bool(_PENALTY_WON.search(text))
        text = _plain(text)
        # Who drew a penalty and who gave it away belong to that penalty, told
        # before how it ended. As notes after it, Real Ávila 1-3 Real Madrid heard
        # the miss, then who had won it, then who had conceded it. The kick can
        # come a minute or two after the foul (Sant Andreu 1-2 Valencia: the foul
        # at 57, the penalty at 58), so the next penalty within four minutes is
        # the one.
        pen = next((i for i, (k, _, _, what) in enumerate(timed)
                    if what == "penalty" and 0 <= k[0] - when[0] <= 4 and k >= when), None)
        if pen is not None and won:
            k, at, line, what = timed[pen]
            lead = " — how the penalty came about (a FACT, tell it before how it ended): "
            timed[pen] = (k, at, f"{line} {text}" if lead in line else f"{line}{lead}{text}",
                          what)
            continue
        at = next((i for i, (k, _, _, _) in enumerate(timed) if k > when), len(timed))
        timed.insert(at, (when, minute, f"NOTE (tell it here only if it adds something) — "
                                        f"{text}", "note"))
    # One minute holding several facts is one passage of play: given line by
    # line, each with its minute, the narrator said "al minuto 90+1" four times.
    from itertools import groupby

    from . import speech_text
    turn = speech_text.seed_of(match.fixture_id)
    events = []
    for _, run in groupby(timed, key=lambda t: t[0]):
        same = list(run)
        minute = same[0][1]
        say = ""
        if voice and any(what != "card" for _, _, _, what in same):
            forms = _LEADS_ADDED if "+" in str(minute) else _LEADS
            say = f" [say this minute as: \"{forms[turn % len(forms)].format(m=minute)}\"]"
            turn += 1
        if len(same) == 1:
            events.append(f"minute {minute}{say}: {same[0][2]}")
            continue
        parts = "; ".join(f"({chr(97 + j)}) {body}" for j, (_, _, body, _) in enumerate(same))
        events.append(f"minute {minute}{say}: ONE PASSAGE OF PLAY — say the minute once and "
                      f"tell these in this order, each once: {parts}")
    return events, kicks, any(k[0] > 90 for k, _, _, _ in timed)


def _facts_block(match: Match, *, stats: bool = True, cards: bool = True,
                 voice: bool = False) -> str:
    """Build a compact, unambiguous factual summary for the LLM.

    The substitutions are not in it: the reel reads them out from the data (see
    change_speech), so no model is asked to tell them or to judge them.
    `stats=False` leaves the team statistics out: the reel shows them on its
    final card, and a narrator who has them reads them out. `cards=False` leaves
    the bookings out too, for the reel that reads them from the data
    (card_speech); `voice=True` adds what only the reel's narrator needs — how
    to lead into each minute and the sentence to end on."""
    lines = []
    if match.competition:
        lines.append(f"Competition: {match.competition}")
        # Derive the World Cup phase from the RAW date (YYYY-MM-DD) so the
        # narrator can name the stage without inventing it; empty for other
        # competitions or out-of-range dates.
        phase = _phase_for(match.date) if match.date else ""
        if phase:
            lines.append(f"Tournament stage: {phase}")
    if match.date:
        lines.append(f"Date: {_fmt_date(match.date)}")
    lines += [
        f"Home team: {match.home}",
        f"Away team: {match.away}",
        f"Final score: {match.home} {match.home_goals} - {match.away_goals} {match.away}",
    ]
    # Penalty shootout result — a FACT the narrator must STATE, including the
    # shootout scoreline and who advanced, so a 0-0 (or any level) tie decided on
    # penalties doesn't read as a plain draw. Only when the provider gave us the
    # shootout score (home_pens/away_pens); otherwise we say the game went to
    # penalties without inventing a number (see the "Match character" line).
    if match.went_to_penalties:
        winner = match.winner
        adv = f", so {winner} advanced" if winner else ""
        lines.append(
            f"Penalty shootout (a FACT — you MUST state that the tie was decided "
            f"on penalties AND give this shootout score): {match.home} "
            f"{match.home_pens} - {match.away_pens} {match.away} on penalties{adv}.")
        if match.shootout:
            lines.append(f"Shoot-out kicks (FACTS; the screen lists them all, so tell the "
                         f"shoot-out in a few sentences — who missed, how, and the score): "
                         f"{_kicks_line(match)}.")
    # Tone guidance from the result's shape (blowout / close / draw / penalties /
    # comeback). The model conveys this in its own respectful words.
    character = describe_match(match)
    if character:
        lines.append(f"Match character (use this tone, in your own words, "
                     f"respectfully): {character}")
    # The venue is given to the narrator for every competition EXCEPT the ones
    # whose preset sets hide_venue (the World Cup). Withholding it from the facts
    # is the robust guard: the model cannot mention a stadium it was never told.
    if match.venue and not _hides_venue(match):
        lines.append(f"Venue: {match.venue}")
    # ONE chronological list of every event, so the narration can run through
    # the match minute by minute. The goal's ESPN description ('header from the
    # centre of the box... Assisted by X') and the card's reason ('a bad foul')
    # are FACTS — surfaced here so the narrator can be specific without
    # inventing anything.
    events, kicks, extra_time = _event_lines(match, cards=cards, voice=voice)
    told = bool(match.goals or match.missed_pens or match.woodwork or (cards and match.cards))
    if told or events:
        lines.append("Match events in chronological order (narrate ALL of them, in this order):")
        lines += [f"  - {line}" for line in events]
        lines += [f"  - {k}" for k in kicks]
    elif match.cards and not (match.home_goals or match.away_goals):
        # Only bookings, and the reel reads those out itself.
        lines.append("No goals (0-0), no penalty and no shot off the woodwork: there is "
                     "no event for you to narrate.")
    elif not (match.home_goals or match.away_goals):
        lines.append("No goals or cards (0-0).")
    else:
        # A scoreline WITHOUT any event detail is missing data, not a goalless
        # draw. The lower-tier sources (the Rōnin community site) carry only the
        # final score for every match they report, so this branch is their
        # normal case rather than an edge one. Saying "no goals" here flatly
        # contradicts the Final score line three rows above, and the LLM judge
        # reads that contradiction as the NARRATION's fault: a correct 4-0
        # recap was held back as "not grounded" because the facts it was judged
        # against claimed the match finished 0-0.
        # The list has to name STATISTICS too. Told only to avoid inventing
        # events, the model reached for numbers instead and wrote possession
        # percentages and shot counts for a match whose feed carries nothing but
        # the score — the judge caught a Rōnin 3-0 on exactly that, alongside a
        # minute-12 shot that grazed the post and a save that never happened.
        # A number invented about a real match is a claim, not colour.
        lines.append("No goal-scorer, minute or card detail is available from "
                     "the data source for this match — the final score above is "
                     "the whole of what is known. Narrate the result and the "
                     "shape of the game in general terms; do NOT invent "
                     "scorers, minutes, specific incidents, chances, saves, "
                     "woodwork, cards, substitutions, NOR ANY STATISTIC — no "
                     "possession percentage, no shot or corner count, no "
                     "figure of any kind that is not printed above.")

    # Players remaining after red cards — stated as a FACT so the narrator never
    # has to do the arithmetic itself (it was saying "10 hombres" after TWO
    # sending-offs, which is 9). ESPN emits a second yellow AS a 'Red' event, so
    # counting reds per side gives the right number with no double-count.
    sendoff_line = _sendoff_summary(match)
    if sendoff_line:
        lines.append(f"Players left after red cards (a FACT — state the correct "
                     f"number, never miscount): {sendoff_line}")

    # Optional factual extras (ESPN enrichment). Both are real data; the
    # narrator weaves them in only where they fit and never invents them.
    stats_line = _stats_summary(match) if stats else ""
    if stats_line:
        lines.append(f"Team statistics (FACTS — use to colour the match's "
                     f"character, do not invent any number): {stats_line}")
    if extra_time:
        lines.append("Extra time was played: the match went past 90 minutes"
                     + (" before the penalty shoot-out." if match.went_to_penalties
                        or match.status == "PEN" else "."))
    if voice and match.home_goals is not None and match.away_goals is not None:
        lines.append("Closing sentence — END the narration on exactly this sentence, "
                     f"word for word: \"{closing_line(match)}\"")
    return "\n".join(lines)


def _sendoff_summary(match: Match) -> str:
    """'Qatar down to 9 men (2 sent off)' per side that lost a player, or ''
    when nobody was sent off. Each red card (a straight red OR a second yellow,
    which ESPN emits as a Red event) takes the side from 11 down by one."""
    reds: dict[str, int] = {}
    for c in match.cards:
        if (c.color or "").lower() == "red":
            reds[c.team] = reds.get(c.team, 0) + 1
    if not reds:
        return ""
    parts = []
    for team in (match.home, match.away):
        n = reds.get(team, 0)
        if n:
            left = max(0, 11 - n)
            how = "1 player sent off" if n == 1 else f"{n} players sent off"
            parts.append(f"{team} finished with {left} men ({how})")
    return "; ".join(parts)


def players_left_count(match: Match) -> int | None:
    """The real number of men the SHORT-HANDED side has after red cards, for the
    deterministic 'con N hombres' fix in text_polish. Returns the count ONLY when
    exactly ONE side was reduced — if both lost players, a bare 'con N hombres'
    is ambiguous, so we don't risk overwriting it (None = leave the text alone)."""
    reds: dict[str, int] = {}
    for c in match.cards:
        if (c.color or "").lower() == "red":
            reds[c.team] = reds.get(c.team, 0) + 1
    if len(reds) != 1:
        return None
    (n,) = reds.values()
    return max(0, 11 - n)


def _stats_summary(match: Match) -> str:
    """One-line 'Team: 53% poss, 11 shots (5 on), 6 corners, 12 fouls' per side
    from the ESPN boxscore, or '' when no stats were captured. Real data for the
    texts and the digests; the single-match reel is narrated without it."""
    if not match.stats:
        return ""
    parts = []
    for team in (match.home, match.away):
        s = match.stats.get(team)
        if not s:
            continue
        bits = []
        if "possession" in s:
            bits.append(f"{s['possession']:.0f}% possession")
        if "shots" in s:
            on = f" ({s['shots_on']} on target)" if "shots_on" in s else ""
            bits.append(f"{s['shots']} shots{on}")
        if "corners" in s:
            bits.append(f"{s['corners']} corners")
        if "fouls" in s:
            bits.append(f"{s['fouls']} fouls")
        if bits:
            parts.append(f"{team} — {', '.join(bits)}")
    return "; ".join(parts)


# Word-length guidance per narration style.
_LENGTH = {
    "full": "100-170 words, including the opening presentation and the closing "
            "call to action.",
    "digest_short": "VERY SHORT: 30-45 words MAXIMUM — this is one match in a fast daily "
                    "digest. One punchy line on the result and the key goal(s). Do not list "
                    "every detail.",
    "digest_long": "150-220 words with more detail and context — this is one match in a "
                   "longer YouTube digest.",
}


def _event_count(match: Match) -> int:
    """Everything the narration must walk through one by one.

    Notes count too, not just goals and cards: how a penalty was won, or what
    the VAR overturned, lives ONLY there, the facts block hands it to the
    narrator, and the guardrail judge expects to hear it. Leaving notes out
    understated a card-heavy game with a penalty sequence by a third, so it was
    given a budget for a much quieter match and kept dropping the last few
    events. The substitutions are not narrated, see change_speech."""
    return (len(match.goals) + len(match.cards) + len(match.notes or [])
            + len(match.missed_pens) + len(match.woodwork))


def _length_for(match: Match, style: str, *, voice: bool = False) -> str:
    """Word-length guidance. `voice`: the reel's narrator, who tells the goals,
    the penalties and the woodwork and nothing else — the opening, the elevens,
    the bookings, the changes and the goodbye are read out from the data — so
    its length is counted from those alone. Sized for a busy match with bookings
    in it, the old target was filled with padding once the bookings were gone."""
    if not voice:
        return _base_length(match, style)
    notes = sum(1 for n in match.notes or [] if not n.startswith("Penalty shoot-out"))
    words = (16 + 27 * len(match.goals) + 36 * len(match.missed_pens)
             + 16 * len(match.woodwork) + 8 * notes + (45 if match.shootout else 0))
    return (f"About {round(words * 0.8)}-{round(words * 1.2)} words in all: every goal "
            "with its origin, assist and finish, each in one or two sentences. Never "
            "pad: when nothing is left to tell, say the closing sentence and stop.")


def _base_length(match: Match, style: str) -> str:
    """Word-length guidance. The digest styles stay fixed (their duration is
    budgeted elsewhere), but the single-match reel scales with the number of
    events so a busy game has room to narrate every goal's origin, assist and
    finish without being truncated mid-match."""
    if style != "full":
        return _LENGTH.get(style, _LENGTH["full"])
    n = _event_count(match)
    if n <= 4:
        return _LENGTH["full"]                       # quiet game — keep it tight
    if n <= 8:
        return ("160-240 words. Several things happened — give EACH goal its full "
                "detail (origin, assist and finish) plus the opening and closing.")
    if n <= 12:
        return ("230-340 words. This was an EVENTFUL match — narrate EVERY goal "
                "with its origin, assist and finish, and every card, without "
                "rushing or skipping any; still open with the hook and end with "
                "the score + call to action.")
    # Above a dozen events the old target plateaued, so a 3-goal, 9-card game
    # with a penalty sequence got the same room as one with half the incident
    # and kept dropping the stoppage-time cards — which the judge then rejected,
    # burning all three regeneration attempts on a budget that could not fit the
    # facts. Going long is the safe direction: the duration guardrail trims a
    # reel that overshoots 2:59, whereas omitted facts fail the guardrail.
    return ("300-430 words. This was a VERY eventful match — every goal with its "
            "origin, assist and finish, EVERY card with its player, and any "
            "penalty awarded, saved or missed. Do not skip the stoppage-time "
            "cards. Keep it brisk, but leave nothing out; still open with the "
            "hook and end with the score + call to action.")


def _max_tokens_for(match: Match, style: str) -> int:
    """Token budget for the narration call. Generous headroom over the word
    target (Spanish + the goal shouts use more tokens than words) so the script
    is never cut off before the final score and call to action. ~3 tokens/word."""
    if style == "digest_short":
        return 300
    if style != "full":
        return 700
    n = _event_count(match)
    return 700 if n <= 4 else 1000 if n <= 8 else 1400 if n <= 12 else 1900


def _extra_rules(match: Match, style: str) -> str:
    """The narration rules for what only some matches have: starting elevens,
    substitutions, a penalty that was not scored. Left out of the prompt when
    the match has none, where they could only invite an invented one."""
    rules = ""
    if style == "full" and (match.home_lineup or match.away_lineup):
        rules += (
            "- STARTING ELEVENS: the reel reads both out itself, before your first "
            "word. Do NOT mention line-ups, formations or who started.\n")
    # The changes are read out from the data (change_speech). Told by the model,
    # one was backwards in each of three narrations of Zamora CF 0-3 Real Betis,
    # whatever the rule said about verbs, and the judge let every one through.
    if style == "full" and match.subs:
        rules += (
            "- SUBSTITUTIONS: the reel reads every change out itself, between your "
            "events. Do NOT mention any substitution, nor who comes on or goes off.\n")
    if match.missed_pens:
        rules += (
            "- PENALTY NOT SCORED: you MUST tell every one of them, it is as big a moment "
            "as a goal. Build the tension — who steps up, the whole ground holding its "
            "breath — and then say clearly that he does NOT score, exactly as the facts "
            "put it: saved -> '¡lo detiene el portero!' (name the keeper when given), "
            "woodwork -> '¡al palo!' / '¡al larguero!', off target -> '¡la manda fuera!' / "
            "'¡se le va alta!'. Say 'penalti' and the taker's name in that sentence. It "
            "is NOT a goal: never shout '¡GOOOL!' for it and never change the score.\n")
    return rules


# The rules for telling a booking, for the narrations that still tell them (a
# digest, another language): the single-match Spanish reel reads the bookings
# out from the data and is not given them.
_CARD_RULES = (
    "- Go through the match EVENT BY EVENT in the given chronological order, narrating "
    "EVERY card AND every goal as they happen. Do not skip cards.\n"
    "- ONE CARD = ONE MENTION (critical, never break this): each booking is "
    "named ONLY ONCE. Choose a SINGLE verb for it — 'se gana la amarilla', OR "
    "'ve la cartulina', OR 'el árbitro le muestra la amarilla', OR 'es "
    "amonestado', OR 'se lleva una tarjeta' — and then MOVE ON to the next "
    "event. NEVER chain two card verbs for the SAME booking. WRONG (repeats "
    "the one card): 'le dan la tarjeta y el árbitro le muestra la tarjeta', "
    "'se gana la amarilla... y ve la cartulina amarilla', 'es amonestado y "
    "recibe la tarjeta'. RIGHT: 'el árbitro le muestra la amarilla por la "
    "falta' — and that's it, one clause. The word 'tarjeta'/'amarilla'/"
    "'cartulina'/'roja' must appear ONCE per booking, not twice.\n"
    "- Narrate cards like a HUMAN commentator, never as a data line, and BRIEFLY: "
    "one short clause per booking — who, the colour, the minute and the reason "
    "when one is given. NEVER say 'minuto 7, Buba Sangaré, tarjeta'. Bookings that "
    "follow one another with nothing between them go in ONE sentence ('amarillas "
    "para X en el 35 y para Y en el 44'). Vary the verb across different cards. "
    "For a RED card raise the drama: "
    "'roja directa, ¡y se queda con uno menos!', 'expulsado, deja a los suyos en "
    "inferioridad'. CARD REASON: when — and ONLY when — a card event gives a "
    "'reason', state that cause: "
    "'a bad foul' -> 'por una falta'; "
    "when the reason names the VICTIM ('a bad foul ON Enner Valencia'), SAY "
    "the victim — 'por una falta sobre Enner Valencia'. The victim is a FACT only "
    "when given with 'on <name>'; if it is not given, do NOT name who was "
    "fouled. "
    "'hand ball' -> 'por mano'; "
    "'excessive celebration' -> 'por celebrar en exceso'. CRUCIAL — these are the "
    "ONLY card causes you know. "
    "Do NOT add detail the data does NOT give: never specify WHO was fouled, "
    "WHERE on the body ('un codazo', 'un golpe en la cara'), the body part, "
    "'por detrás', 'por protestar', 'por pelear' or any invented specifics — "
    "if ESPN only says 'a bad foul', the most you may say is that it was a "
    "foul, never how it looked, whose attack it stopped or what play it cut. If "
    "a card has NO 'reason' at all, do NOT "
    "invent one; just state who, the team, the colour and the minute. "
    "NEVER change a card's colour: narrate it EXACTLY as the facts give it — a "
    "'Red card' is always 'roja', NEVER 'amarilla', no matter how many yellows "
    "came before it. "
    "DOUBLE YELLOW = RED: a card marked 'SECOND yellow ... SENT OFF' means the "
    "player got a second booking and is EXPELLED — narrate it as such ('ve la "
    "SEGUNDA amarilla y, por tanto, la roja: ¡expulsado!'). This is the ONLY time "
    "you say 'segunda amarilla'. "
    "PLAYERS REMAINING — do NOT do the subtraction yourself. If the facts give "
    "a 'Players left after red cards' line, use THAT exact number when you say "
    "'con N hombres/jugadores'. If unsure, say 'con uno menos' "
    "/ 'con dos menos' (relative) instead of a wrong total. "
    "ORDINAL CAUTION — do NOT number yellow cards by their order in the match "
    "('la segunda/tercera amarilla del partido'): that wrongly suggests a double "
    "booking. Just say the player 've la amarilla' / 'es amonestado'.\n"
)


def narrate(match: Match, *, language: str = "es", system_preamble: str = "",
            provider: str | None = None, style: str = "full",
            digest_brief: str = "", digest_open: bool = False,
            digest_close: bool = False, max_words: int | None = None) -> str:
    """Return a narration script for `match`.

    style: full (single-match reel) | digest_short (~20s segment) |
    digest_long (detailed YouTube segment).

    For a multi-match digest, `digest_open`/`digest_close` mark the first/last
    segment so they carry the recap's opening and closing, and `digest_brief` is
    a free-form angle ('the most exciting World Cup ties') woven into them.

    A Spanish single-match reel is the narrator's on the goals, the penalties
    and the shots off the woodwork only: its opening, the elevens, the bookings,
    the changes, the MVP and the goodbye are read out from the data (see
    opening_speech, lineup_speech, card_speech, change_speech, mvp,
    closing_speech), so the model is neither given them nor asked for them.

    `max_words` replaces the length the match would get with a hard ceiling: the
    runner asks for it when the voiced reel came out over 2:59.
    """
    lang = _LANG_NAME.get(language, "Spanish")
    voice = style == "full" and language == "es"
    # Length scales with how much actually happened. A fixed cap truncated busy
    # games (a 6-2 with eight goals ran out of words mid-match, dropping the
    # final score and a penalty), which both reads badly AND trips the guardrail.
    # For the single-match reel we widen the target — and the token budget —
    # when there are many events, so every goal can carry its full detail.
    length = _length_for(match, style, voice=voice)
    if max_words:
        length = (f"AT MOST {max_words} words in all — a previous draft ran too long "
                  "when voiced, so tell each goal in fewer words.")
    max_tokens = _max_tokens_for(match, style)

    # Stadium rule. Competitions that hide the venue (the World Cup) never name
    # it; the facts block already withholds it, and this also forbids inventing
    # one. Every other competition keeps the optional, natural mention.
    if _hides_venue(match):
        stadium_rule = (
            "- NEVER name or hint at the stadium, venue, arena or city where the "
            "match was played. Do not invent one. The location is irrelevant to "
            "the story — focus on the football.\n")
    else:
        stadium_rule = (
            "- When you name the stadium, refer to it naturally as 'el estadio "
            "<name>' or keep its article — say 'en el estadio de la Cerámica' or "
            "'en La Cerámica', NEVER a bare 'en la Cerámica' that reads as an "
            "adjective. Mentioning the stadium is optional; only do it if it flows.\n")

    extra_rules = _extra_rules(match, style)
    # A level score with no word of the shoot-out reads as a draw for the whole
    # reel: Antequera CF 1-1 Villarreal, won 4-2 on penalties, opened on the 1-1.
    # A Spanish reel opens on its own line, built from the data (opening_speech):
    # "Resumen del partido entre X e Y en <estadio>", the elevens after it. Asked
    # for a hook, the model opened on "¡Qué duelo explosivo…!" instead.
    pen = match.went_to_penalties or match.status == "PEN"
    if voice:
        intro = ("- NO INTRO: the reel opens with its own line — which match and where "
                 "— and the starting elevens. Do NOT present the match or greet anyone: "
                 "begin directly with the first event, at its minute.\n")
    else:
        intro = ("- INTRO: ONE plain sentence saying which match this is (e.g. 'Resumen "
                 "del partido entre X e Y'), with the tournament stage when the facts "
                 "give one" + (" and that it was settled on penalties, and who went "
                               "through" if pen else "") + ". No adjectives.\n")
    no_stats = ("Do NOT recite any statistic — no possession, no percentage, no count "
                "of shots, no 'los números lo confirman': they are on screen while you "
                "close, and you are not given them.")
    if voice:
        # The goodbye is written from the data (closing_speech). Asked for one
        # "in its own words", the model copied the example it was shown, and
        # every reel of a week closed on the same sentence.
        intro_outro = (
            "Structure the narration as continuous spoken prose, NO headings or "
            "labels:\n"
            f"{intro}"
            "- BODY: go through the events in the order given (see the rules "
            "below). Every minute is said once, at its event.\n"
            "- CLOSING: after the last event, end on the 'Closing sentence' the "
            "facts give you, word for word, and STOP there. The reel says goodbye "
            "itself: NO question to the viewers, NO call to action, nothing about "
            f"comments, likes or subscribing. {no_stats}\n"
        )
    elif style == "full":
        # A single-match reel in another language closes by inviting viewers to
        # subscribe and comment. The comment-bait question is computed from the
        # real result so it never asks about a comeback/win/draw that did not
        # happen.
        comment_q = _comment_question(match)
        intro_outro = (
            "Structure the narration as continuous spoken prose, NO headings or "
            "labels:\n"
            f"{intro}"
            "- BODY: go through the match minute by minute (see the event rules "
            "below). Every minute is said once, at its event.\n"
            "- CLOSING: after the last event, STATE THE FINAL SCORE once, in one "
            "short, plain line, with the shoot-out when there was one. "
            f"{no_stats} FINALLY finish with a short, natural "
            "call to action inviting viewers to SUBSCRIBE to the channel, leave a "
            "LIKE, and — crucially — drop a COMMENT answering THIS question, "
            f"which already matches what happened in the match: '{comment_q}'. "
            "Translate it; you may rephrase its WORDING for flow, but do NOT "
            "change its MEANING — never ask about a comeback, a win or a draw "
            "that did not happen.\n"
        )
    else:
        # In a digest, only the first segment opens the recap and the last closes
        # it. The brief (if any) sets the angle of that opening/closing.
        intro_outro = ""
        angle = (f" The angle of this recap is: \"{digest_brief.strip()}\". "
                 "Frame the opening around that angle.") if digest_brief.strip() else ""
        if digest_open:
            intro_outro += (
                "- This is the FIRST match of a daily recap. OPEN the recap in your "
                "own words, welcoming viewers to the highlights and NAMING the "
                "competition by its REAL short name as given in the facts (the World "
                "Cup is simply 'el Mundial'; La Liga is 'La Liga'; etc.). Keep it "
                "plain and faithful — NEVER invent, embellish or brand the "
                "competition with a made-up name (NOT 'Mundial Total', NOT 'Mundial "
                "Extremo', no channel-style label). When a 'Tournament stage' is "
                "given in the facts, NAME THAT STAGE in the opening (e.g. 'el resumen "
                "de la fase de grupos del Mundial', 'el resumen de los octavos de "
                "final del Mundial', 'el resumen de los cuartos de final'). If no "
                "stage is given, just name the competition plainly ('Bienvenidos al "
                "resumen de la jornada del Mundial'). Do NOT mention any date and do "
                "NOT invent a round/matchday number."
                f"{angle}\n")
        if digest_close:
            intro_outro += (
                "- This is the LAST match of the recap. After narrating it, CLOSE "
                "the whole recap with a short wrap-up and a natural call to action "
                "inviting viewers to SUBSCRIBE and LIKE so they never miss the epic "
                "moments of THIS competition — name it by its REAL short name "
                "('los momentos épicos de La Liga', '... del Mundial'), never a "
                "made-up brand name and never just a generic 'del fútbol'. ALSO "
                "invite them to drop a COMMENT with a fresh question that fits the "
                "day's action (e.g. '¿cuál fue el partido de la jornada para "
                "ustedes?', '¿qué resultado les sorprendió más?', '¿qué partidazo "
                "se llevó el día?'). Vary the question and the wording.\n")

    if voice:
        minutes = (
            "- MINUTES: each event comes with how to say its minute ('say this minute "
            "as'). Use that form, so the minutes of a reel do not all sound alike, and "
            "say each one once. NEVER count from another event ('tres minutos después', "
            "'un minuto más tarde', 'al minuto siguiente'): the sum comes out wrong.\n")
        cards = (
            "- BOOKINGS: the reel reads every yellow and red card out itself, between "
            "your events. Do NOT mention any card, booking or sending-off, nor who "
            "was cautioned.\n")
    else:
        minutes = (
            "- MINUTES: say every event's OWN minute ('al 12', 'en el 66', 'ya en el "
            "59'), in the MASCULINE, and not all led into the same way. NEVER count "
            "from another event ('tres minutos después', 'un minuto más tarde', 'al "
            "minuto siguiente'): the sum comes out wrong.\n")
        cards = _CARD_RULES

    system = (system_preamble + "\n\n" if system_preamble else "") + (
        f"You are a football commentator voicing a short match summary. Write ONLY in {lang}. "
        "Tell what happened, in order, in clear spoken sentences — to the point, and "
        "with the feeling of someone who watched it:\n"
        f"{intro_outro}"
        "- TO THE POINT: tell what happened and what it meant. No crowd or "
        "atmosphere imagery, no adjectives about how exciting it was, nothing the "
        "facts do not state.\n"
        "- FEELING, FROM THE MATCH ITSELF: every goal comes with 'what it means' — "
        "the first blow, the equaliser, the comeback completed, a lead that grows, "
        "a player's second. Let the listener hear it, in a few words of your own "
        "and different each time ('golpea primero el Madrid', '¡y lo empata el "
        "Getafe!', 'le da la vuelta al partido', 'y ya son tres', 'el segundo de "
        "la noche para Hugo Duro'). That, a goal's shout and a penalty's tension "
        "are where the emotion goes; a goal that only pads a lead needs fewer words "
        "than one that changes the match.\n"
        "- NEVER THE SAME SENTENCE TWICE: no two goals told in the same shape. "
        "Change what comes first (the assist, the finish, what it means), the verb "
        "(define, remata, la cruza, la empuja, la clava, conecta, fusila, la pica) "
        "and the length. Say each thing once: the score only where it matters, a "
        "player's team only until it is clear, never 'el balón' twice in a "
        "sentence.\n"
        "- SPEAK, DON'T LIST: every fact goes in a plain spoken sentence, never as "
        "a bare label ('Minuto 33. Gol.'). Short, clear sentences. Finish every "
        "one: never trail off with '…'.\n"
        f"{minutes}"
        "- Tell only what the facts say happened. No VAR review, no protest, no "
        "'polémica' unless the facts state it.\n"
        "- SCORES: whenever you say a score in numbers, say it home side first, "
        "exactly as the facts write it and the screen shows it ('0-1 para el "
        "Sevilla', '0-2 en los penaltis').\n"
        "- Shout every goal "
        "(in Spanish: '¡GOOOL!' or '¡GOOOLAZO!'; in English: 'GOOOAL!'). "
        "Stretch the cheer to EXACTLY 3 repeated vowels — 'GOOOL', 'GOOOLAZO' (three O's), "
        "never more than 3 (not 'GOOOOOL'), because the voice reads too many vowels as 'Go-ol'. "
        "Write the shout in CAPITALS; nothing else in capitals.\n"
        "- CRITICAL — make goals FLOW: connect the play and the goal in ONE continuous "
        "sentence using a linking verb, never leave a bare '¡Gol!' dangling on its own after "
        "a full stop. WRONG (choppy): 'remata con la izquierda. ¡Gol!'. RIGHT (fluid): "
        "'...y la manda al fondo, ¡GOOOL!', '...y la clava en la red, ¡GOOOL del "
        "Betis!'. The cheer rides the SAME breath as the action, joined by 'y' or a "
        "comma — and it comes AFTER the scorer's name, so the picture of the goal "
        "lands on it.\n"
        "- GOAL DETAIL — when a goal gives 'how it happened', you MUST narrate "
        "the SPECIFIC finish, never a generic 'gol' or 'gol con la derecha' when "
        "the data says more. Translate ESPN's wording faithfully into natural "
        "Spanish, inventing NOTHING beyond it:\n"
        "    · 'header' -> 'de cabeza' / 'un cabezazo' / 'testarazo'.\n"
        "    · 'volley' -> 'de volea'; 'half volley' -> 'media volea'.\n"
        "    · 'right footed shot' -> 'con la derecha' / 'derechazo'; 'left footed "
        "shot' -> 'con la izquierda' / 'zurdazo'.\n"
        "    · 'tap-in' -> 'a placer' / 'empujándola'; 'chip'/'lobbed' -> 'de "
        "vaselina'; 'long range'/'from outside the box' -> 'desde fuera del área'.\n"
        "    · location: 'from the centre of the box' -> 'desde el centro del "
        "área'; 'from close range' / 'very close range' -> 'a quemarropa' / 'a "
        "bocajarro'; 'the six yard box' -> 'el área pequeña'; 'from a difficult "
        "angle' -> 'casi sin ángulo'.\n"
        "    · where it went: 'top corner' -> 'a la escuadra'; 'bottom corner' -> "
        "'abajo, junto al palo' / 'raso al palo'; 'centre of the goal' -> 'por el "
        "centro'. Say left or right only as the data does.\n"
        "    · HOW THE PLAY STARTED (narrate this when given): 'following a corner' "
        "-> 'tras un córner' / 'tras el saque de esquina'; 'from a free kick' / "
        "'direct free kick' -> 'de falta directa'; 'following a free kick' / "
        "'following a set piece' -> 'en una jugada a balón parado'; 'following a "
        "fast break' -> 'al contragolpe' / 'a la contra'.\n"
        "    · THE ASSIST and HOW it was given (always credit it): 'Assisted by X' "
        "-> 'asistencia de X', 'servido por X', 'X se la pone'; add the "
        "PASS TYPE when stated — 'with a cross' -> 'con un centro' / 'tras el centro "
        "de X'; 'with a through ball' -> 'con un pase filtrado'; 'with a headed "
        "pass' -> 'de cabeza'; 'with a long ball' -> 'con un pase largo'. An assist "
        "with no pass type is 'el pase de X' or 'la asistencia de X', never a "
        "'centro'.\n"
        "  COMBINE these into ONE vivid sentence — origin + assist + finish + "
        "placement — so the listener sees the whole play, e.g. 'a la contra, X "
        "filtra para Y, que define con la derecha a la escuadra, ¡GOOOL!'. Use ONLY "
        "what the data states; never invent an origin, an assist or a pass type.\n"
        "  Use the EXACT body part and finish the data states — do NOT swap a header "
        "for a shot, a left foot for a right, or invent a volley/header the data "
        "does not mention. If a goal has NO 'how it happened', narrate it with "
        "energy but WITHOUT inventing how it was scored.\n"
        "- OWN GOAL: when the goal is an 'own goal', say so with an UNMISTAKABLE "
        "term — 'autogol', 'en propia puerta' — and credit the "
        "goal to the team that BENEFITS (the opponent). Do NOT bury it in vague "
        "wording like 'entrega el balón': make it crystal clear it was an own "
        "goal, e.g. 'AUTOGOL de X, que manda el balón a su propia red'.\n"
        "- ATTRIBUTION IS SACRED: each goal's scorer, foot/finish and assist belong "
        "to THAT goal only. When ONE player scores TWICE (a brace), keep each goal's "
        "own detail straight — do NOT borrow the foot, assist or origin of his other "
        "goal, and do NOT merge the two. Narrate them as two separate moments at "
        "their two minutes. If one of his goals was a penalty, say 'penalti' on THAT "
        "goal and not the other. Say 'doblete', 'triplete' or 'hat-trick' ONLY when "
        "'what it means' says so.\n"
        f"{cards}"
        "- The 'notable moments' (VAR calls, a shot off the post, a missed penalty) "
        "are TERSE ENGLISH DATA LINES in the facts (e.g. 'VAR Decision: No Penalty "
        "Canada') — you must REPHRASE them as a HUMAN commentator "
        "speaking a full, flowing Spanish sentence, NEVER read the "
        "data line literally. WRONG (robotic): 'No penalty Canadá'. RIGHT (human): "
        "'el VAR revisa la jugada y decide que no hay penalti para Canadá'. ALWAYS "
        "say 'el VAR' WITH the article. Tell each note ONCE, at its minute; do not "
        "invent a moment that is not listed. A PENALTY may come with how it came "
        "about — 'X is brought down in "
        "the penalty area and wins the penalty' (X WON it), 'penalty conceded by Y' "
        "(Y COMMITTED the foul): "
        "tell the whole penalty ONCE, in one sentence, in the order it happened — "
        "the foul and who won it, who took it, how it ended — and never come back "
        "to it. Keep who-did-what exactly as stated; never swap who drew it for "
        "who conceded it.\n"
        "- ONE PASSAGE OF PLAY: when the facts give several things under one minute, "
        "say that minute once and tell them in the order given, each once.\n"
        f"{extra_rules}"
        "- NEVER read team names in parentheses. Say them naturally — e.g. "
        "'gol del Girona, obra de Germán Martínez', "
        "never 'Germán Martínez (Girona)'.\n"
        "- NEVER attribute a NATIONALITY or demonym to a player ('el argentino X', "
        "'el brasileño Y', 'el francés Z'). You are NOT told any player's "
        "nationality, and guessing it from a name is WRONG and offensive. "
        "Identify a player ONLY by the TEAM he plays for in THIS match, which is a "
        "fact, or just by his name.\n"
        "- Write FLAWLESS, natural Spanish grammar. 'Penalti' is MASCULINE — 'el "
        "penalti', 'un penalti', NEVER 'la penalti' — and it is 'penalti', the word "
        "used in Spain, not 'penal'. "
        "Use 'del'/'al', never 'de el'/'a el'. The minute is masculine too: 'en "
        "el 51', never 'en la 51'.\n"
        f"{stadium_rule}"
        "- Keep it family-friendly and brand-safe: NO profanity, swear words or vulgar "
        "expressions (e.g. never 'de cojones', 'puto', 'hostia'). The passion comes from "
        "what happened and from rhythm — not from coarse language.\n"
        "STRICT: use ONLY the provided facts — never invent scorers, minutes, scores or plays. "
        f"{length} Output ONLY the spoken script: no headings, markdown, hashtags or stage directions.\n"
        f"ABSOLUTE LANGUAGE RULE (overrides everything above): write the ENTIRE script in "
        f"{lang} ONLY. The instructions and the match data above are in English, but your "
        f"output must be 100% {lang} — never switch to English or any other language."
    )

    user = (
        "Write the spoken highlight narration for this finished match:\n\n"
        f"{_facts_block(match, stats=style != 'full', cards=not voice, voice=voice)}"
    )

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    return call_llm(messages, provider=provider, max_tokens=max_tokens, label="Narrator")


# ── Topic / educational narration (no match) ─────────────────────────
# Spoken length for a topic video. Reel is a short vertical clip, the YouTube
# format can carry a bit more. Tuned so the narration fits a ~30-60s short.
_TOPIC_LENGTH = {
    "reel": "55-90 words — a punchy short. One clear idea, well explained.",
    "youtube": "120-200 words — room to explain the idea properly with an "
               "example, still tight and engaging.",
}


def narrate_topic(topic: str, *, language: str = "es", system_preamble: str = "",
                  provider: str | None = None, video_format: str = "reel",
                  source_text: str = "", audience: str = "") -> str:
    """Return a spoken script for a topic/educational ('did you know?') video.

    Two input modes:
      • source_text given — the user pasted the content/facts; narrate ONLY what
        it says (rephrase for spoken flow, never add facts it does not contain).
      • topic only — explain the topic accurately for a general audience, WITHOUT
        inventing statistics, dates, names or quotes you are not sure of.

    No match data and no goal/card guardrail applies here — the grounding is the
    user's own text (or the no-fabrication rule), so this is the "suave" path.
    """
    lang = _LANG_NAME.get(language, "Spanish")
    length = _TOPIC_LENGTH.get(video_format, _TOPIC_LENGTH["reel"])
    aud = (f" Tailor it to this audience: {audience.strip()}."
           if audience.strip() else "")

    if source_text.strip():
        grounding = (
            "The user has provided the SOURCE CONTENT below. Narrate ONLY what it "
            "says: rephrase and tighten it for spoken delivery, but NEVER add a "
            "statistic, date, name, rule or claim that is not in the source. If "
            "the source is thin, keep the script short rather than padding it "
            "with invented detail.")
        user = ("Turn this content into the spoken script:\n\n"
                f"Topic: {topic}\n\nSource content:\n{source_text.strip()}")
    else:
        grounding = (
            "Explain the topic accurately for a general audience. Do NOT invent "
            "statistics, exact dates, names, records or quotes — if you are not "
            "sure of a precise figure, speak in general terms instead of guessing.")
        user = f"Write the spoken script for this topic:\n\nTopic: {topic}"

    system = (system_preamble + "\n\n" if system_preamble else "") + (
        f"You are an engaging, passionate sports-content narrator. Write ONLY in {lang}. "
        "This is a short, informative 'did-you-know'/explainer video (e.g. new "
        "rules, curious facts, history), NOT a live match commentary — so do NOT "
        "use goal shouts, scorelines or play-by-play.\n"
        "- Open with a HOOK that makes the viewer stop scrolling (e.g. '¿Sabías "
        "que...?', 'Esto te va a sorprender...'). Vary it.\n"
        "- Explain the idea clearly, in short, lively sentences with warmth and "
        "energy — like a friend telling you something fascinating.\n"
        "- Put a few key words in CAPITALS for emphasis, but sparingly.\n"
        "- Close with a short, natural call to action inviting viewers to FOLLOW "
        "and LIKE for more, AND to drop a COMMENT answering a fresh question you "
        "ask them about the topic (e.g. '¿conocías este dato?', '¿qué opinan de "
        "esta regla?', '¿les sorprendió?'). Make it genuine, never spammy, and "
        "vary the question and wording.\n"
        f"- {grounding}{aud}\n"
        "- Write FLAWLESS, natural grammar. Keep it family-friendly and "
        "brand-safe: NO profanity or vulgar expressions.\n"
        f"{length} Output ONLY the spoken script: no headings, markdown, hashtags "
        "or stage directions.\n"
        f"ABSOLUTE LANGUAGE RULE (overrides everything above): write the ENTIRE "
        f"script in {lang} ONLY — the instructions above are in English, but your "
        f"output must be 100% {lang}."
    )

    return call_llm(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        provider=provider, max_tokens=600, label="Narrator-Topic",
    )


def topic_metadata(topic: str, narration: str, *, language: str = "es",
                   provider: str | None = None, is_short: bool = True,
                   competition: str = "") -> dict:
    """YouTube title + description + tags for a topic video (LLM, no match facts).

    Grounded in the narration so it never claims more than the video says.
    `competition` is the CHANNEL's competition (a preset key) — a topic video has
    no match to read it from, so it comes from the profile.
    """
    lang = _LANG_NAME.get(language, "Spanish")
    system = (
        f"You generate a YouTube title and description in {lang} for a short "
        "football explainer/'did you know' video. Respond as JSON with "
        '"title" (<=90 chars, catchy) and "description" (2-3 sentences). Base it '
        "ONLY on the narration given — never add facts it does not state. JSON only."
    )
    user = f"Topic: {topic}\n\nNarration:\n{narration}"
    raw = call_llm(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        provider=provider, max_tokens=400, label="YT-Meta-Topic",
    )
    data = json_object(raw)
    return {
        "title": (data.get("title") or topic)[:90],
        "description": data.get("description") or topic,
        "tags": build_topic_tags(topic, is_short=is_short,
                                 competition=competition),
    }


def build_topic_tags(topic: str, *, is_short: bool = True,
                     competition: str = "") -> list[str]:
    """Four deterministic hashtags for a topic video, minimal so all three the
    YouTube shows above the title carry weight: a format-specific reach tag
    (#Shorts vertical / #Highlights horizontal), a CamelCase tag of the topic's
    key words, then #CuriosidadesFutbol and the channel's competition tag. No
    team/scorer tags (there is no match)."""
    lead = "#Shorts" if is_short else "#Highlights"
    tags = [lead]
    # A CamelCase tag from the first few significant words of the topic.
    words = [w for w in (topic or "").replace("-", " ").split()
             if w.lower() not in {"de", "del", "la", "el", "los", "las", "y",
                                  "the", "of", "a", "an", "new", "nuevas", "nuevo"}]
    if words:
        tags.append(_hashtag(" ".join(words[:4])))
    tags += ["#CuriosidadesFutbol", competitions.tags_for(competition)[0]]
    seen, out = set(), []
    for t in tags:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _hashtag(text: str) -> str:
    """Turn a name into a CamelCase hashtag: 'Real Madrid' -> '#RealMadrid'.

    Accents are stripped ('Türkiye' -> '#Turkiye', 'Curaçao' -> '#Curacao'):
    YouTube ends a hashtag link at the first non-ASCII character, so a diacritic
    would break the tag in half. Punctuation is dropped for the same reason —
    an amateur club's official name is full of it ("Pª REC.SAN FELIU") and a
    literal '#PªRec.sanFeliu' is a broken link, not a tag.
    """
    import unicodedata
    folded = "".join(c for c in unicodedata.normalize("NFD", text)
                     if not unicodedata.combining(c))
    # Anything that isn't a letter or digit becomes a word break, so each
    # remaining chunk can be capitalised into the CamelCase tag.
    words = re.split(r"[^0-9A-Za-z]+", folded)
    parts = "".join(w[:1].upper() + w[1:] for w in words if w)
    return f"#{parts}" if parts else ""


def build_tags(match: Match, *, is_short: bool = True) -> list[str]:
    """Four deterministic hashtags, deliberately minimal so all three YouTube
    shows above the title carry weight: a format-specific reach tag, then the
    COMPETITION tag, then the two teams with the WINNER first.
    The lead tag is #Shorts for a vertical upload (its mandatory tag) or
    #Highlights for the horizontal cut (#Shorts is ignored off-vertical, and
    #Highlights is what fans search for a full recap). The competition tag comes
    from the match's own league via the preset (#LaLiga, #FIFAWorldCup) — the
    biggest competition-specific term, with top reach and topical precision;
    the teams are the highest-intent search terms a fan actually types. We do
    NOT emit a combined matchup mashword (#BarcelonaMadrid) — unreadable and
    unsearched — nor scorer/fan/brand/generic spam: past the visible cap they
    never show and only dilute the topical signal. The winner goes into the
    third (last visible) slot: '#RealMadrid' lands on the chip a fan sees the
    night their team won. On a draw or unknown score we keep home-then-away
    order."""
    # Nations in Spanish (#Brasil), clubs under the label fans search
    # (#RealMadrid). Accent-stripped by _hashtag, because YouTube ends a hashtag
    # link at the first non-ASCII char.
    home_tag = _hashtag(_team_tag(match.home))
    away_tag = _hashtag(_team_tag(match.away))
    # Winner first: it claims the third (last visible) chip above the title.
    hg, ag = match.home_goals or 0, match.away_goals or 0
    team_tags = [away_tag, home_tag] if ag > hg else [home_tag, away_tag]

    lead = "#Shorts" if is_short else "#Highlights"
    # #Resumen last: the word fans put in front of a match they look for
    # ("resumen barcelona hoy", "resumen cartagena sevilla"), and after the teams
    # so it is not the one that takes their place beside the title.
    tags = [lead, competitions.tags_for(match.competition)[0]] + team_tags + ["#Resumen"]
    # Dedupe preserving order, drop empties.
    seen, out = set(), []
    for t in tags:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def build_digest_tags(competition: str = "", *, is_short: bool = False) -> list[str]:
    """Four hashtags for a matchday DIGEST, kept minimal so all of the three
    YouTube shows above the title carry weight. A format-specific reach tag
    leads: #Shorts for the vertical reel, #Highlights for the horizontal long cut
    (YouTube ignores #Shorts on a non-vertical video, and #Highlights is the
    term fans search for a full recap). Then the competition's own tags from its
    preset (#LaLiga / #FIFAWorldCup #Mundial2026 — the biggest competition-
    specific terms the Spanish audience searches), and #Resumen (the recap
    search term). A digest spans several games with no single winner, so unlike
    a match Short we don't rank teams — a flat competition+recap stack is what
    people actually search."""
    lead = "#Shorts" if is_short else "#Highlights"
    tags = [lead, *competitions.tags_for(competition), "#Resumen"]
    # Dedupe preserving order, drop empties.
    seen, out = set(), []
    for t in tags:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


_TITLE_MAX = 90  # YouTube hard limit


def _title_es(title: str) -> str:
    """Force any English country name — and any oddly-labelled club — in a title
    to its Spanish form, so the title never mixes languages no matter what the
    model returned. Longest source name first: rewriting 'Racing Santander'
    before a shorter overlapping key can't then be half-matched by it."""
    for en, es in sorted({**_TEAMS_ES, **_CLUBS_ES}.items(),
                         key=lambda kv: -len(kv[0])):
        if en != es:
            title = re.sub(rf"\b{re.escape(en)}\b", es, title)
    return title


# A trailing competition hashtag the model sometimes appends to the title. The
# title carries none — they live in the tags/description — so any known
# competition tag is stripped, not just the World Cup's.
_TRAILING_TAG_RE = re.compile(
    r"\s*\|?\s*#?\s*(?:Mundial\s*2026|FIFAWorldCup|LaLiga|La\s*Liga|"
    r"LaLigaHypermotion|CopaDelRey|ChampionsLeague|EuropaLeague)\s*$", re.I)


def _finalise_title(raw_title: str, match: Match) -> str:
    """Spanish team names, no hashtag, within YouTube's 90 chars. The hashtags
    live in the tags/description, never in the title itself."""
    body = _title_es((raw_title or "").strip()) or _scoreline_es(match.scoreline)
    # Strip any trailing hashtag the model may have added — the title carries none.
    body = _TRAILING_TAG_RE.sub("", body).rstrip(" |")
    suffix = _shootout_suffix(body, match) if match.went_to_penalties else ""
    return body[:_TITLE_MAX - len(suffix)].rstrip(" ,–-|") + suffix


def _shootout_suffix(title: str, match: Match) -> str:
    """' (4-2 en penaltis)', in the order the title names the two sides, unless the
    title already speaks of penalties: "Antequera CF 1-1 Villarreal" alone was
    read as a draw, though the Antequera went through 4-2 on penalties."""
    if re.search(r"penal", title, re.IGNORECASE):
        return ""
    home, away = (_team_es(t).lower() for t in (match.home, match.away))
    low = title.lower()
    pens = (match.home_pens, match.away_pens)
    if away in low and (home not in low or low.index(away) < low.index(home)):
        pens = pens[::-1]
    # Spelt out: fans search "sevilla cartagena penaltis", not "pen.".
    return f" ({pens[0]}-{pens[1]} en penaltis)"


def _summary_lead(match: Match) -> str:
    """'Resumen del CE Europa 1-0 Málaga · Copa del Rey.' — first in the
    description, where search reads it: "resumen" plus the two clubs is what fans
    type ("resumen cartagena sevilla"), and YouTube ranks on the title and the
    description far more than on hashtags."""
    line = f"Resumen del {_scoreline_es(match.scoreline)}"
    if match.went_to_penalties:
        line += f" ({match.home_pens}-{match.away_pens} en penaltis)"
    comp = competitions.name_es(match.competition)
    line = f"{line} · {comp}." if comp else f"{line}."
    notes = [competitions.club_note(t).get("written") for t in (match.home, match.away)]
    return " ".join([line, *dict.fromkeys(n for n in notes if n)])


def youtube_metadata(match: Match, *, language: str = "es", provider: str | None = None,
                     feedback: str = "", is_short: bool = True) -> dict:
    """Generate a YouTube title + description (LLM) and deterministic tags.

    The title follows the shape "<hook>, <scoreline>" with team names always in
    Spanish; it carries NO hashtag and never names the stadium or a goalscorer
    detail. The hashtags live in the tags/description.

    `feedback`: rejection reasons from a previous draft (the runner verifies
    the description against the match facts and retries with them)."""
    lang = _LANG_NAME.get(language, "Spanish")
    system = (
        f"You generate a YouTube title and description in {lang}. Respond as JSON with "
        '"title" and "description" (2-4 sentences). '
        "TITLE: write a punchy highlight headline in this shape: a short hook "
        "followed by the scoreline — e.g. 'Dominio alemán, Alemania 7-1 Curazao' "
        "/ 'Suecia 5-1 Túnez, dominio total' / 'Remontada épica de Brasil, Brasil "
        "3-2 Argentina' / 'Empate en el último minuto, México 2-2 Estados Unidos'. "
        "Do NOT add a player or goalscorer detail at the end — stop at the "
        "scoreline. Keep it under 85 characters. Do NOT name the stadium or venue. "
        "Do NOT add hashtags or emojis. "
        "Use only the given facts: exact player names, card colours, goal types "
        "(penalty / own goal) and body parts (header vs left/right foot). "
        # A published description called Real Madrid "el equipo de Carlo
        # Ancelotti" a season after he left. The facts carry no coach at all, so
        # the model filled the gap from training data that had gone stale — the
        # kind of detail a model is most confident and most often wrong about.
        "NEVER name a coach, manager or referee: they are not in the facts, and "
        "whatever you remember about who manages a club is probably out of date. "
        "Name a person ONLY if these facts name them. "
        # Same failure, different shape: asked not to name a manager, the model
        # reached for "el equipo rojizo" — a kit colour, for a club that plays in
        # blue and white. Club colours, nicknames and hometowns are all things it
        # half-remembers and states with confidence, and none of them are here.
        "Do NOT describe a club by its kit colours, its nickname or its city "
        "unless these facts state them. Call each side by the name given above, "
        "or as the home or the away side. JSON only."
        + (f"\nA previous draft was rejected for: {feedback}. Fix exactly that."
           if feedback else "")
    )
    user = f"Match:\n{_facts_block(match)}"
    raw = call_llm(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        provider=provider, max_tokens=400, label="YT-Meta",
    )
    data = json_object(raw)
    return {
        "title": _finalise_title(data.get("title", ""), match),
        "description": " ".join(x for x in (_summary_lead(match),
                                            (data.get("description") or "").strip()) if x),
        "tags": build_tags(match, is_short=is_short),
    }
