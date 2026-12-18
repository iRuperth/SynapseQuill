"""
guardrail.py — anti-hallucination guardrail for generated content (expert level).

Two layers:
  1. Deterministic facts check — verify the narration mentions the correct
     final score and does not name any scorer absent from the API data.
     This catches the worst failure mode (inventing goals) with zero cost.
  2. LLM-as-judge — a second model (ideally different from the generator)
     checks groundedness, language and tone, returning a structured verdict.

The narration must never invent scores/scorers — those come from API-Football.
"""

import json
import re

from json_repair import repair_json

from core.competitions import club_note
from core.llm import call_llm, extract_json
from pipeline.match_monitor import Match


def _strip_accents(s: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", s)
                   if not unicodedata.combining(ch))


# Invisible and non-ASCII-space characters the LLM emits freely — they appear
# in 102 of 103 stored records. NFD does NOT remove them (a soft hyphen is not
# a combining mark), so without this they survive _fold and silently defeat
# every literal pattern they land inside. Both directions were broken by it: a
# name written "Filip Kostić" never matched the feed's ASCII space, and a
# "porterí­a" hid a correctly-narrated own goal from _OWN_WORDS — the same
# way an invisible character inside "penalti" or "amarilla" would disable those
# detectors outright.
_TYPO_SPACES = {0x00A0: " ", 0x2009: " ", 0x200A: " ", 0x202F: " ", 0x2007: " ",
                0x2011: "-", 0x00AD: "", 0x200B: "", 0x200C: "", 0x200D: "",
                0xFEFF: ""}


def _fold(s: str) -> str:
    """Accent-folded casefold — the only normal form every check shares.
    Provider feeds ('Santiago Gimenez') and Spanish prose ('Giménez') differ
    in accents constantly, so matching on the folded text is the only reliable
    way to line a player's name up with how the narrator wrote it.

    Typographic spaces and invisibles are folded out too: they are not
    meaningful text, and every check that compares against a feed's plain
    ASCII would otherwise miss on them."""
    return _strip_accents(s.translate(_TYPO_SPACES).casefold())


def _name_windows(name: str, folded_text: str) -> list[tuple[int, int]]:
    """(start, end) of every mention of a player in the folded text. Tries the
    full name first, then the last token as a surname. Returns [] when the
    only usable token is too short to match safely (e.g. 'Son' -> the surname
    path is gated, but the full 'heung-min son' still matches if present)."""
    fname = _fold(name)
    spans = [(m.start(), m.end())
             for m in re.finditer(rf"\b{re.escape(fname)}\b", folded_text)]
    # Both forms, not the full name ALONE when one is found. A narration
    # introduces a player in full and then writes the bare surname at the
    # event itself — "apareció Serhou Guirassy ... Guirassy lo convirtió al 85"
    # — so stopping at the full-name hit checked a window that does not contain
    # the moment being verified, and the penalty label sitting beside the
    # surname was never seen.
    surname = fname.split()[-1]
    if len(surname) >= 4:
        spans += [(m.start(), m.end())
                  for m in re.finditer(rf"\b{re.escape(surname)}\b", folded_text)]
    # A bare surname INSIDE a full-name hit is the same mention written once,
    # not two. Dropping the contained span keeps it from escaping the
    # assist-skip below, which looks at what precedes the START of a mention.
    spans = sorted(set(spans))
    return [(a, b) for a, b in spans
            if not any(c <= a and b <= d and (c, d) != (a, b) for c, d in spans)]


def _all_name_spans(name: str, folded: str) -> list[tuple[int, int]]:
    """Every span where `name` is mentioned, full name AND bare surname.

    _name_windows deliberately stops at the full name when it finds one — for
    deciding whether a player was mentioned, the full name is the better
    evidence. This is the other question: where does someone ELSE's sentence
    start. A description that writes "Zaid Romero" once and "Romero" twice more
    is still talking about Romero at every one of them, and a boundary scan that
    only knew the first would let a neighbour's clause leak in.
    """
    spans = list(_name_windows(name, folded))
    surname = _fold(name).split()[-1]
    if len(surname) >= 4:
        spans += [(m.start(), m.end())
                  for m in re.finditer(rf"\b{re.escape(surname)}\b", folded)]
    spans = sorted(set(spans))
    # A bare surname sitting INSIDE a full-name hit is the same mention, and as
    # a boundary it is redundant — the full name already bounds from further
    # out. Keeping it broke the assist skip: "el pase de cabeza de Nico
    # Williams" exempts the span starting at "Nico", but the contained span
    # starting at "Williams" is not preceded by the cue, so it survived and
    # clipped the scorer's clause anyway.
    return [(a, b) for a, b in spans
            if not any(c <= a and b <= d and (c, d) != (a, b) for c, d in spans)]


def _named_players(match: Match) -> list[str]:
    """Every player the match data names — scorers and carded players alike.

    These are the clause boundaries: whichever of them the prose turns to next
    is where the player being checked stops being the subject. Whoever came on,
    went off or missed a penalty bounds a clause just the same.
    """
    return list(dict.fromkeys([g.player for g in match.goals]
                              + [c.player for c in match.cards]
                              + [p.player for p in match.missed_pens]
                              + [w.player for w in match.woodwork]
                              + [k.player for k in match.shootout]
                              + [n for s in match.subs for n in (s.on, s.off)]))


# A name introduced by one of these cues is the PASSER, not the actor. It sits
# inside the scorer's own clause ("recibe el pase filtrado de Grabara, define
# de zurda"), so treating it as the next player's boundary truncated the clause
# before the body part that proves the scorer was narrated correctly. Runs on
# ACCENT-FOLDED text, so no accents appear in the patterns. Anchored with $
# because it is matched against the 40 characters that PRECEDE the name.
_ASSIST_CUE = re.compile(
    r"(?:asistid[oa] por|habilitad[oa] por|alimentad[oa] por|servid[oa] por|"
    r"(?:pase|centro|balon|asistencia|servicio|cruce|remate|saque|cabezazo|"
    r"cabeza|testa|taconazo|galopada)"
    r"(?: filtrado| preciso| largo)? de|recibe de|recibio de|tras el \w+ de|"
    r"a pase de|de la mano de)\s*$")

# Sentence terminators. A clause never runs past one, whoever is named next.
_SENT_END = re.compile(r"[.!?\n]")

# The ASSIST's body part is not the scorer's. "Petar Musa aprovecha el pase de
# cabeza de Ivan Perisic y remata al centro de la red" describes a right-footed
# finish after a headed pass, and the loose 'cabeza' in that window reported
# Musa's goal as a header. Blanked from a window before either body-part
# pattern runs, so it is evidence for nobody rather than evidence for the wrong
# man — the same shape as the negated-penalty blanking further down.
_ASSIST_BODY = re.compile(
    r"\b(?:pase|centro|asistencia|servicio|balon|cruce|envio)\s+"
    r"(?:de|con)\s+(?:la\s+)?(?:cabeza|testa|tacon|taconazo|zurda|derecha|"
    r"izquierda|primera)")

# Clause separators INSIDE a sentence. Used only to narrow the accusing side of
# the body-part check: the window may open at the end of the PREVIOUS player's
# name, which is exactly where their predicate starts, so "abrió el marcador
# con un disparo de zurda, seguido de goles de Manu Morlanes" handed Morlanes
# somebody else's left foot. Evidence that EXONERATES is still read from the
# whole window; only a wrong-body-part accusation has to sit in the player's
# own comma-delimited clause.
_CLAUSE_SEP = re.compile(r"[,;:—–()]")


def _own_clause(window: str, name_at: int) -> str:
    """The comma-delimited clause of `window` containing offset `name_at`."""
    before = [m.end() for m in _CLAUSE_SEP.finditer(window, 0, name_at)]
    lo = before[-1] if before else 0
    after = _CLAUSE_SEP.search(window, name_at)
    return window[lo:after.start() if after else len(window)]


def _is_assist_mention(folded: str, s: int) -> bool:
    """True when the name starting at `s` is introduced as the PASSER."""
    return bool(_ASSIST_CUE.search(folded[max(0, s - 40):s]))


def _clause_window(folded: str, s: int, e: int,
                   others: list[tuple[int, int]], span: int = 90) -> str:
    """The prose around one mention, as a string. See _clause_bounds."""
    lo, hi = _clause_bounds(folded, s, e, others, span)
    return folded[lo:hi]


def _clause_bounds(folded: str, s: int, e: int,
                   others: list[tuple[int, int]], span: int = 90) -> tuple:
    """(lo, hi) of the prose around one mention, stopping before the NEXT player's.

    A flat +/-90 characters was reading straight through a comma into somebody
    else's action, and every false hold it produced looked identical to a real
    one. "Johan Mojica, Zaid Romero y Ramon Terrats recibieron amarillos ...,
    mientras que Romero fue expulsado" reported Terrats as called red, on the
    strength of a sending-off the same sentence attributes to Romero by name;
    "Satriano ... con un disparo de derecho, pero Carl Starfelt igualo con un
    cabezazo" reported Satriano as headed.

    Clipping at the nearest other player NARROWS the evidence, which is the
    safe direction for a check that holds finished videos back: the cost is
    that a genuine error stated at arm's length from the name is left to the
    LLM judge, and the gain is that a correct description is not refused on the
    strength of a sentence about somebody else.
    """
    lo, hi = max(0, s - span), min(len(folded), e + span)
    for other_s, other_e in others:
        # An ASSISTER is named INSIDE this player's own clause — "Kaminski,
        # asistido por El Karouani, define de derecha". Clipping at that name
        # cut the clause off before the body part that exonerates the scorer.
        if _is_assist_mention(folded, other_s):
            continue
        if other_e <= s:
            lo = max(lo, other_e)          # someone else, named before
        elif other_s >= e:
            hi = min(hi, other_s)          # someone else, named after
    # A sentence boundary bounds the clause even when nobody else is named in
    # between. Clipping at the nearest OTHER PLAYER alone started the window at
    # the end of that player's name, which is exactly where their own predicate
    # begins: "Dembélé remató de cabeza ... En el 31, Ferran Torres recibió un
    # centro de Dembélé, tocó de derecha" handed Ferran Torres a window opening
    # on Dembélé's header and closing before his own "de derecha". That single
    # leak produced 28 of the 333 false holds measured across the archive.
    ends = [m.end() for m in _SENT_END.finditer(folded, lo, s)]
    if ends:
        lo = ends[-1]
    nxt = _SENT_END.search(folded, e, hi)
    if nxt:
        hi = nxt.start()
    return lo, hi


# Words that signal each card colour in the narration (Spanish + English).
# "amonest·ó/ado/ación" + "booked/caution" imply yellow; "expuls·ado/ión" /
# "sent off" / "roja" imply red. Deliberately NO bare "red" (matches Spanish
# "la red", the net). "roja" needs both boundaries (the surname "Rojas") AND a
# guard against "la roja" (Spain's nickname) — handled in _card_color_issues,
# not here, because the nickname only matters next to a Spain player's name.
_CARD_WORDS = {
    # \bamarill, not \bamarilla: a description that books three players at once
    # writes "recibieron amarillos", and the feminine-only pattern read that as
    # no yellow evidence at all — so the card fell through to the Red branch and
    # a correctly-described booking was reported as called red.
    "Yellow": re.compile(r"\bamarill|yellow|\bamonest|\bbooked\b|\bbooking\b|"
                         r"\bcaution", re.IGNORECASE),
    "Red": re.compile(r"\broja\b|\brojas\b|red card|\bexpuls|sent off",
                      re.IGNORECASE),
}
# "La Roja" / "la Roja" — Spain's (and Chile's) nickname, NOT a red card.
# Stripped from a window before the Red pattern runs so it can't masquerade as
# colour evidence in either direction (false flag on Spain, or false pass).
# "ve la roja" / "le muestra la roja" / "saca la roja" is the ordinary Spanish
# way to say a player was SENT OFF — the nickname reading only applies to the
# two national teams that own it. Stripping it unconditionally broke both
# directions: a correctly-narrated red ("Themba Zwane ve la roja") lost its
# only colour evidence and was reported as called yellow, and a YELLOW narrated
# as "vio la roja" was silently let through.
_TEAM_ROJA = re.compile(
    r"(?<!\bve )(?<!\bvio )(?<!\bsaca )(?<!\bsaco )(?<!\bmuestra )"
    r"(?<!\bmostro )(?<!\brecibe )(?<!\brecibio )(?<!\bcon )(?<!\bes )"
    r"\bla roja\b(?! directa)", re.IGNORECASE)


def _nickname_roja(match: Match) -> bool:
    """True only for the sides whose nickname 'la Roja' actually is."""
    teams = _fold(f"{match.home} {match.away}")
    return any(t in teams for t in ("espana", "spain", "chile"))


def _card_color_issues(match: Match, text: str) -> list[str]:
    """Flag carded players whose mentions are surrounded ONLY by the wrong
    colour's words — e.g. a red card narrated as 'tarjeta amarilla'.

    A player PASSES if any mention sits near the correct colour. Players with
    cards of BOTH colours (second bookings) are skipped — either colour is
    fair. 'La Roja' (the team) is neutralised so it neither flags Spain nor
    hides a real miscolour."""
    issues = []
    folded = _fold(text)
    by_player: dict[str, set] = {}
    for c in match.cards:
        by_player.setdefault(c.player, set()).add(c.color)
    for player, colors in by_player.items():
        if len(colors) != 1:
            continue
        color = next(iter(colors))
        wrong = "Red" if color == "Yellow" else "Yellow"
        others = [sp for other in _named_players(match) if other != player
                  for sp in _all_name_spans(other, folded)]
        saw_wrong_only = saw_right = False
        for s, e in _name_windows(player, folded):
            window = _clause_window(folded, s, e, others)
            # Drop the team nickname so "la roja" is never red-card evidence —
            # but only where it IS the nickname. Everywhere else it is a card.
            if _nickname_roja(match):
                window = _TEAM_ROJA.sub(" ", window)
            if _CARD_WORDS[color].search(window):
                saw_right = True
                break
            if _CARD_WORDS[wrong].search(window):
                saw_wrong_only = True
        if saw_wrong_only and not saw_right:
            issues.append(f"{player}'s card is {color.lower()}, "
                          f"but the text calls it {wrong.lower()}")
    return issues


# How each goal was scored, from the provider's goal description. Only
# UNAMBIGUOUS body-part words count: bare "izquierda/derecha" also describe
# where the ball went ("al palo izquierdo"), so they never count as a foot.
# Run-direction prose ("de izquierda a derecha") is guarded with lookaheads,
# and "cabeza" alone is dropped (it appears in "levantó la cabeza", a
# look-up, and "despeje de cabeza", a clearance) — only header-specific forms
# count. Note: patterns run on ACCENT-FOLDED text, so no accents in them.
_BODY_WORDS = {
    # "de derech[ao]" / "de izquierd[ao]": Spanish says BOTH "de derecha" and
    # "un disparo de derecho" for the same right-footed shot, and only the
    # feminine was listed — so a description that got the foot right was read as
    # describing no foot at all, and then as the wrong body part.
    "right": re.compile(r"\bderechazo|\bdiestra\b|pierna derecha|"
                        r"con (?:la|su) derecha|de derech[ao]\b(?! a izquierda)",
                        re.IGNORECASE),
    "left": re.compile(r"\bzurd|pierna izquierda|"
                       r"con (?:la|su) izquierda|de izquierd[ao]\b(?! a derecha)",
                       re.IGNORECASE),
    "header": re.compile(r"de cabeza\b|cabezazo|\bcabece|\btestarazo\b|"
                         r"\bfrentazo\b|header", re.IGNORECASE),
}

# Penalty / own-goal vocabulary. These run on ACCENT-FOLDED text, so no
# accents appear in the patterns ("pena maxima", "porteria"). "area penal" is
# a PLACE on the pitch, not a penalty kick — excluded with a lookbehind.
# The PLURAL matters: a description summarising a match writes "dos penales de
# Raphinha", and \bpenal\b cannot match it (no boundary between 'l' and 'e').
# That cut both ways — a correct description was held for "never says it was a
# penalty", and a narration INVENTING "dos penales" in a match with none sailed
# through the invention branch below. "desde el punto de vista" is ordinary
# tactical prose, not the penalty spot, and would fire that same branch.
_PEN_WORDS = re.compile(r"\bpenalti(?:s)?\b|\bpenalty|"
                        r"(?<!area )(?<!areas )\bpenal(?:es)?\b|"
                        r"pena maxima|once metros|desde el punto(?! de vista)",
                        re.IGNORECASE)
# "propio gol" also describes an own goal — the narrator uses it freely, so it
# must count or a genuine own-goal narration trips the guardrail. CAREFUL: a
# bare "en su propia area/zona" is just a PLACE (a clearance happens there too),
# so it is deliberately NOT matched — only own-goal-specific forms are, to avoid
# the inverse false-positive ("mentions an own goal" where there was none).
_OWN_WORDS = re.compile(r"autogol|propi[oa] (?:puerta|meta|porteria|red|arco|valla)|"
                        r"\bel propio gol\b|\bgol propio\b|\btanto propio\b|"
                        r"en propia\b|en propias? mallas|"
                        r"own goal|gol en contra", re.IGNORECASE)

# A penalty mention that is NEGATED — the VAR/referee waved it away. "VAR
# Decision: No Penalty" is a real moment, so the narrator rightly says "no penal"
# / "sin penal" / "no fue penal" / "sin encontrar penal"; that must NOT count as
# an invented penalty goal. Runs on ACCENT-FOLDED text, so no accents here.
# Covers the negator-BEFORE-penal forms ESPN's "No Penalty" note produces (a few
# words may sit between: "no hubo penal", "no señala penal", "sin encontrar
# penal"). A trailing negation ("penal, pero el árbitro dice que no") is rarer
# and left to the LLM-judge layer, to avoid masking a real penalty goal that
# happens to be followed by an unrelated "no".
_NEGATED_PEN = re.compile(
    r"\b(?:no|sin)\b(?:\s+\w+){0,3}?\s+penal(?:es|ti|tis|ty)?\b", re.IGNORECASE)


def _goal_kind(description: str) -> str | None:
    """'right' / 'left' / 'header' from an ESPN-style goal description."""
    d = description.lower()
    if "header" in d:
        return "header"
    if "right footed" in d:
        return "right"
    if "left footed" in d:
        return "left"
    return None


def _goal_detail_issues(match: Match, text: str) -> list[str]:
    """Flag scorers narrated with the WRONG body part — a right-footed shot
    sold as 'disparo de zurda', a header turned into a shot, etc.

    Players who scored goals of DIFFERENT kinds in the same match (a brace of
    a header + a footed goal) are skipped: the narration may legitimately name
    only one finish, and the other word would false-flag. Cross-actor foot
    prose (the crosser's, the keeper's) is the residual risk the LLM judge
    backstops — the deterministic layer only fires when a mention is near a
    wrong word AND never near the right one."""
    issues = []
    folded = _fold(text)
    kinds_by_player: dict[str, set] = {}
    for g in match.goals:
        k = _goal_kind(g.description or "")
        if k:
            kinds_by_player.setdefault(g.player, set()).add(k)
    for g in match.goals:
        kind = _goal_kind(g.description or "")
        if kind is None:
            continue
        if len(kinds_by_player.get(g.player, set())) != 1:
            continue                              # mixed-finish brace — skip
        wrong_kinds = [k for k in _BODY_WORDS if k != kind]
        # Everyone else the match data names bounds how far this scorer's
        # prose can reach.
        others = [sp for other in _named_players(match) if other != g.player
                  for sp in _all_name_spans(other, folded)]
        saw_wrong_only = saw_right = False
        for s, e in _name_windows(g.player, folded):
            # This scorer appears here as somebody ELSE's assister — "Chidera
            # Ejuke recibe el pase de Isaac Romero y envía con la derecha".
            # The body part in that clause is Ejuke's, not Romero's, and
            # reading it flagged Romero's left-footed goal as right-footed.
            if _is_assist_mention(folded, s):
                continue
            lo, hi = _clause_bounds(folded, s, e, others)
            window = folded[lo:hi]
            # Evidence that EXONERATES is read from the whole window, and with
            # the assist phrase left in: a wider look can only make a correct
            # video pass, which is the safe direction here.
            if _BODY_WORDS[kind].search(window):
                saw_right = True
                break
            # ACCUSE only on the player's own comma-delimited clause, with the
            # assist's body part blanked out. The window can open at the end of
            # the PREVIOUS player's name — exactly where their predicate begins
            # — so "abrió el marcador con un disparo de zurda, seguido de goles
            # de Manu Morlanes" handed Morlanes somebody else's left foot; and
            # "el pase de cabeza de Perisic" is the passer's head, not Musa's.
            narrow = _ASSIST_BODY.sub(
                " ", _own_clause(window, min(max(s - lo, 0), len(window))))
            if any(_BODY_WORDS[k].search(narrow) for k in wrong_kinds):
                saw_wrong_only = True
        if saw_wrong_only and not saw_right:
            human = {"right": "right foot", "left": "left foot",
                     "header": "header"}[kind]
            issues.append(f"{g.player}'s goal was a {human}, "
                          f"but the text describes a different body part")
    return issues


def _goal_type_issues(match: Match, text: str, *,
                      summary: bool = False) -> list[str]:
    """Penalties and own goals must be narrated AS penalties and own goals —
    and never invented where there were none.

    The REQUIRED direction is per-scorer (window around the name). The
    INVENTED direction is match-level only: adjacent goals share prose, so a
    neighbour's genuine 'penalti' lands in this scorer's window and a
    per-scorer check would false-flag it."""
    issues = []
    folded = _fold(text)
    # A penalty only becomes a GOAL when it is scored. One that is saved or
    # missed is an event of its own (match.missed_pens) and one merely awarded
    # lives in the event notes, and the facts block hands both to the narrator
    # to narrate — so a narration that mentions them is being FAITHFUL. Reading
    # goals alone flagged that as an invented penalty and burned all three
    # regeneration attempts on prose that was right the first time.
    has_pen = (bool(match.missed_pens)
               or any("Pen" in (g.kind or "") for g in match.goals)
               or any(_PEN_WORDS.search(_fold(n)) for n in (match.notes or [])))
    has_own = any("Own" in (g.kind or "") for g in match.goals)
    shootout = match.home_pens is not None or match.away_pens is not None
    # A NEGATED penalty ("el VAR revisa sin encontrar penal", "no fue penal", "no
    # señala penal") is a real moment ESPN reports ("VAR Decision: No Penalty"),
    # NOT an invented penalty goal. Blank those mentions before the invention
    # check so a faithfully-narrated no-penalty VAR call doesn't false-fail.
    pen_check = _NEGATED_PEN.sub(" ", folded)
    if not has_pen and not shootout and _PEN_WORDS.search(pen_check):
        issues.append("the text mentions a penalty but no goal was a penalty")
    if not has_own and _OWN_WORDS.search(folded):
        issues.append("the text mentions an own goal but none was scored")
    # A title and a description are a ~300-character summary, not a play-by-play,
    # and demanding that one label EVERY penalty and own goal is a completeness
    # test — the very test the judge prompt already disavows for narration. A
    # description reading "Harry Kane abrió el marcador con un potente disparo
    # de derecha" is factually true and was held for what it left out. The
    # INVENTION rules above still run on metadata; only the omission rule stops.
    if summary:
        return issues
    for g in match.goals:
        is_pen = "Pen" in (g.kind or "")
        is_own = "Own" in (g.kind or "")
        if not (is_pen or is_own):
            continue
        spans = _name_windows(g.player, folded)
        if not spans:
            continue                              # scorer never named
        windows = [folded[max(0, s - 90): e + 90] for s, e in spans]
        if is_pen and not any(_PEN_WORDS.search(w) for w in windows):
            issues.append(f"{g.player}'s goal was a PENALTY but the text "
                          "never says so")
        if is_own and not any(_OWN_WORDS.search(w) for w in windows):
            issues.append(f"{g.player}'s goal was an OWN GOAL but the text "
                          "never says so")
    return issues


def _edit_distance(a: str, b: str, cap: int = 3) -> int:
    """Levenshtein with a small cap (band optimisation is overkill here)."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# Capitalised Spanish words that routinely sit a single edit away from a real
# surname (¡Vamos!~Ramos, Goles~Gomes, etc.). The narrator is told to use
# exclamations, so these WILL appear — never treat them as misspellings.
_NOT_A_TYPO = {
    "vamos", "goles", "golazo", "remate", "equipo", "minuto", "partido",
    "ataque", "afuera", "fuera", "dentro", "ahora", "bienvenidos", "increible",
    "imparable", "definitivo", "marcador", "delantero", "victoria", "ataja",
    "primera", "segunda", "tercera", "cuarta", "quinta", "ultima", "media",
    "espana", "francia", "brasil", "mexico", "japon", "ataca",
}


def _name_spelling_issues(match: Match, text: str) -> list[str]:
    """Flag NEAR-MISS spellings of known player names ('César Montaes' for
    'César Montes'): the voice reads the typo aloud.

    Conservative by design — a false flag burns up to 3 regenerations on a
    correct narration. So a candidate is flagged ONLY when it is distance 1
    from exactly ONE fact token, shares that token's first 2 letters (typos
    rarely change a name's start), is NOT itself an exact fact token (another
    real player, e.g. Giménez next to Jiménez), and is not a common word."""
    fact_tokens = set()
    for player in _named_players(match):
        for tok in player.split():
            if len(tok) >= 5:
                fact_tokens.add(_fold(tok))
    if not fact_tokens:
        return []
    # Everything ELSE the data names — venue, competition, card reasons, goal
    # prose — is not a scorer, but it is material the model was handed, so a
    # word appearing verbatim in it cannot be a hallucinated misspelling.
    # Without this, Elche's Estadio Martínez VALERO was reported as a typo of
    # the player Germán Valera, and ARNAUT Danjuma, named in a card reason, as
    # a typo of Arnau Martínez.
    known = _fact_name_tokens(match)
    issues = []
    seen = set()
    for word in re.findall(r"\b[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü]{4,}\b", text):
        cand = _fold(word)
        if (cand in fact_tokens or cand in seen or cand in _NOT_A_TYPO
                or cand in known):
            continue                              # exact name / common word
        close = [ft for ft in fact_tokens
                 if cand[:2] == ft[:2] and _edit_distance(cand, ft, 1) <= 1]
        if len(close) == 1:                       # exactly one near match
            seen.add(cand)
            issues.append(f"'{word}' looks like a misspelling of a "
                          f"player name (closest fact: '{close[0]}')")
    return issues


# Proper nouns that are NOT people and legitimately appear mid-sentence without
# being in the match data: competition and country words the model may reach for
# when naming what it is describing. Everything else that looks like a name has
# to be traceable to the facts.
_KNOWN_PROPER = {
    "laliga", "liga", "champions", "europa", "conference", "eurocopa",
    "supercopa", "copa", "rey", "mundial", "espana", "uefa", "fifa",
    "primera", "segunda", "division", "hypermotion", "naciones", "jornada", "var",
    "mundo", "libertadores", "sudamericana", "catalunya", "cataluna", "tercera",
    "cuarta", "catalana", "amistoso", "amistosos",
    # Club nicknames and supporter names. Everyday Spanish football prose, and
    # not a person in any of them — "la Bianconera dominó con un 48% de
    # posesión" held a correct Juventus recap off the channel.
    "cule", "cules", "merengue", "merengues", "colchonero", "colchoneros",
    "rojiblanco", "rojiblancos", "blaugrana", "blanquiazul", "periquito",
    "periquitos", "verdiblanco", "verdiblancos", "txuri", "urdin", "leones",
    "bianconera", "bianconeri", "nerazzurri", "rossoneri", "giallorossi",
    "citizens", "gunners", "reds", "blues", "devils", "albiceleste", "bafana",
    "atlas", "roja", "samba", "sardineros", "canarios", "granotas", "azulones",
    # Spanish exonyms. The feed names countries in English ("Switzerland",
    # "Scotland") while the narration is Spanish, so every correctly-translated
    # country name looked like an invention.
    "alemania", "francia", "inglaterra", "escocia", "gales", "irlanda",
    "suiza", "belgica", "holanda", "paises", "bajos", "italia", "portugal",
    "grecia", "turquia", "rusia", "polonia", "chequia", "croacia", "serbia",
    "suecia", "noruega", "dinamarca", "finlandia", "islandia", "austria",
    "hungria", "rumania", "ucrania", "marruecos", "argelia", "tunez", "egipto",
    "senegal", "camerun", "nigeria", "ghana", "japon", "corea", "china",
    "arabia", "saudi", "iran", "australia", "brasil", "argentina", "uruguay",
    "colombia", "mexico", "estados", "unidos", "canada", "nueva", "zelanda",
    "sudafrica", "costa", "marfil", "cabo", "verde", "irak", "catar",
    "curazao", "jordania", "republica", "checa", "chequia", "sur", "norte",
    "emiratos", "arabes", "cote", "ivoire", "escandinavia", "oriente",
}

# Roles that introduce a PERSON by surname alone. Anchored with $ because it is
# matched against the words that PRECEDE the candidate: without it, requiring a
# capitalised neighbour would let "el equipo dirigido por Ancelotti" through —
# the exact invention this whole check was written to catch.
_PERSON_CUE = re.compile(
    r"\b(?:entrenador|entrenadora|tecnico|técnico|dt|mister|míster|"
    r"dirigid[oa]s?\s+por|estratega|seleccionador|banquillo\s+de|"
    r"al\s+mando\s+de|arbitro|árbitro|colegiado|presidente)\s*$",
    re.IGNORECASE)


def _fact_name_tokens(match: Match) -> set:
    """Every name-shaped word the match data actually contains.

    Drawn from the same material the model is given — teams, venue, city,
    country, competition, and every goal and card including their prose, which
    is where an assister's name lives. If a word is not in here, nothing told
    the model about it.
    """
    parts = [match.home, match.away, match.venue, match.city, match.country,
             match.competition]
    # What the channel says about a club ("el equipo de Ibai Llanos") is ours,
    # written from its config into the opening and the description.
    for team in (match.home, match.away):
        parts += [v for v in club_note(team).values() if isinstance(v, str)]
    for ev in [*match.goals, *match.cards]:
        parts += [ev.player, ev.team, getattr(ev, "description", ""),
                  getattr(ev, "reason", "")]
    # The play-by-play notes matter as much as the goals: a disallowed goal or a
    # missed penalty names a player who appears NOWHERE else in the data, and the
    # narrator is expressly allowed to state those. Leaving them out flagged real
    # facts as inventions — "Brahim Díaz" for a VAR-overturned goal — on a third
    # of everything the channel had already published.
    parts += list(match.notes or [])
    # Whoever was substituted or missed a penalty is handed to the narrator too.
    # The elevens and the benches are not: the reel reads those out itself, after
    # this check, so a starter named in the model's own words was named from
    # nowhere — and allowing them let "Ramy Rabia salva un punto" through as the
    # title of an Egypt 1-1 Iran in which Ramy Rabia did nothing.
    parts += _named_players(match)
    for p in match.missed_pens:
        parts += [p.team, p.keeper, p.description]
    for w in match.woodwork:
        parts += [w.team, w.description]
    parts += list((match.stats or {}).keys())
    tokens = set()
    for part in parts:
        for tok in re.findall(r"[^\W\d_]+", part or "", re.UNICODE):
            if len(tok) >= 3:
                tokens.add(_fold(tok))
    return tokens


# Short names and Spanish exonyms of clubs that share a club's first three
# letters without being a misspelling of it.
_CLUB_SHORT = {"barca", "atleti", "depor", "brujas", "basilea", "lieja"}


def _garbled_team_issues(match: Match, text: str) -> list[str]:
    """Flag a word dressed as one of the match's clubs but spelled otherwise.

    A published narration opened "Real Madrid contra Osadilla" for Osasuna. A
    lone capitalised word is exempt from the invented-name check — it is usually
    a nickname or a demonym — so a mangled club name walked straight past it,
    and the voice read it aloud in the first line of the reel.

    Flagged only mid-sentence (an opening capital says nothing), when the word
    shares the club's first three letters, is not the club's own word, is not
    derived from it ('osasunista', 'madridista', 'sevillistas') and appears
    nowhere in the match data or the known nicknames. "Shares" means exactly
    three letters: a word that runs on past them is a short form or an exonym
    ('Inter', 'Marsella', 'Rennes'), and a person in the data is allowed.
    """
    clubs = {_fold(w): team for team in (match.home, match.away)
             for w in re.findall(r"[^\W\d_]+", team or "", re.UNICODE) if len(w) >= 5}
    if not clubs:
        return []
    allowed = _fact_name_tokens(match) | _KNOWN_PROPER | _CLUB_SHORT
    issues, seen = [], set()
    for sentence in re.split(r"(?<=[.!?…”»\"])\s+|\n+|\s*[:|]\s*|\s+[—–-]\s+", text):
        words = re.findall(r"\b[^\W\d_]+\b", sentence, re.UNICODE)
        for word in words[1:]:
            if not re.fullmatch(r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü]{3,}", word):
                continue
            cand = _fold(word)
            if cand in allowed or cand in seen:
                continue
            for club, team in clubs.items():
                if (cand[:3] == club[:3] and cand[3:4] != club[3:4]
                        and not club.startswith(cand) and not cand.startswith(club[:-1])):
                    seen.add(cand)
                    issues.append(f"'{word}' looks like a misspelling of {team} — write "
                                  f"the clubs exactly as '{match.home}' and '{match.away}'")
                    break
    return issues


def _invented_name_issues(match: Match, text: str) -> list[str]:
    """Flag a PERSON the match data never mentions.

    This exists because a real description published to the channel called Real
    Madrid "el equipo de Carlo Ancelotti" — a manager who left the club a season
    earlier. Nothing in a Match carries a coach at all, so that name could only
    have come from the model's training data, and no other layer could catch it:
    the deterministic checks verify what the data DOES state, and the free-prose
    invention they leave to the LLM judge is never run on a description.

    A stale fact stated with confidence is worse than a vague one, and a manager
    is exactly the kind of detail a model is sure about and wrong about.

    Deliberately narrow, because a false flag burns three regenerations: only
    words shaped like a name — initial capital, lower-case tail, so acronyms like
    VAR and LALIGA are never candidates — and never the first word of a sentence,
    which is capitalised by grammar rather than by being a name.
    """
    allowed = _fact_name_tokens(match)
    if not allowed:
        return []
    issues, seen = [], set()
    # Split on sentence boundaries and drop each sentence's opening word, whose
    # capital says nothing about whether it is a name.
    # The split must survive a title/description JOIN. Both callers build
    # f"{title}\n{description}", and a title never ends in a terminator, so the
    # old `(?<=[.!?\n])\s+` — which needs whitespace AFTER the newline — saw the
    # pair as ONE sentence and exempted only the title's first word. The
    # description's opening capital was then read as a name: 'Una', 'Después',
    # 'Los', 'Luis'. Splitting on newlines in their own right fixes it.
    # A colon, a pipe or a dash separates the two halves of a YouTube title
    # ("Villarreal 5-1 Atlético Madrid: Dominio total en la Cerámica"), and the
    # word after it is capitalised by that convention. It also sits next to the
    # end of a team name, so the capitalised-neighbour rule below reads it as a
    # surname: 'Dominio', 'Empate', 'Fuerte' were all held on exactly this.
    for sentence in re.split(r"(?<=[.!?…”»\"])\s+|\n+|\s*[:|]\s*|\s+[—–-]\s+",
                             text):
        words = re.findall(r"\b[^\W\d_]+\b", sentence, re.UNICODE)
        shaped = [bool(re.fullmatch(r"[A-ZÁÉÍÓÚÑÜ][a-záéíóúñü]{2,}", w))
                  for w in words]
        for i, word in enumerate(words):
            if i == 0 or not shaped[i]:
                continue
            # A person is named with TWO capitalised tokens — the case this
            # check exists for ("Carlo Ancelotti") is one. A lone capitalised
            # word mid-sentence is almost always a club nickname, a demonym or
            # a Spanish exonym: 'Bianconera', 'Albiceleste', 'Suiza', 'Escocia'
            # — the last two because ESPN names countries in English while the
            # narration is written in Spanish. That single shape accounted for
            # most of the invented-name holds in the archive.
            nbr = ((shaped[i - 1] and i - 1 > 0)
                   or (i + 1 < len(words) and shaped[i + 1]))
            # ...but a coach IS routinely named by surname alone ("dirigido por
            # Ancelotti"), which is precisely the hole the neighbour rule would
            # open. A person cue immediately before the word re-closes it.
            if not nbr and not _PERSON_CUE.search(" ".join(words[max(0, i - 4):i])):
                continue
            cand = _fold(word)
            if cand in allowed or cand in seen or cand in _KNOWN_PROPER:
                continue
            seen.add(cand)
            issues.append(f"'{word}' is a name the match data never mentions — "
                          f"do not name anyone who did not play, score or get "
                          f"booked, and never name a coach")
    return issues


# Football-noun genders for the determiner-agreement check. Spanish only.
# "área" is EXCLUDED: feminine but correctly takes "el/un" (stressed a-).
# "pase"/"remate" are EXCLUDED from this generic pattern: they are also verb
# forms that legitimately follow the clitic "la" (= la pelota), e.g. "para
# que la remate", "que se la pase" — valid historical-present recap prose.
# They get their own pattern below, guarded against those clitic readings.
_MASC_NOUNS = ("gol|golazo|penalti|penalty|penal|minuto|partido|balón|"
               "cabezazo|marcador|empate|resumen|estadio|encuentro|duelo|"
               "descuento|disparo|centro|córner|tiro|rincón|palo|"
               "triunfo|dominio|juego|portero|delantero|árbitro|equipo")
_FEM_NOUNS = ("tarjeta|amarilla|roja|cartulina|jugada|falta|asistencia|"
              "expulsión|portería|victoria|derrota|jornada|pelota|"
              "cancha|presión|banda|afición|ocasión|ventaja|goleada|"
              "remontada|amonestación|paliza")
_GENDER_SLIPS = (
    re.compile(rf"\b(?:la|una) (?:{_MASC_NOUNS})\b", re.IGNORECASE),
    re.compile(rf"\b(?:el|un|al|del) (?:{_FEM_NOUNS})\b", re.IGNORECASE),
    # "una pase"/"la remate final" are slips; "que/se la remate" is valid.
    re.compile(r"(?<!\bque )(?<!\bse )\b(?:una|la) (?:pase|remate)\b",
               re.IGNORECASE),
)


def _grammar_issues(text: str) -> list[str]:
    """Deterministic Spanish gender-agreement slips on football nouns:
    'la penalty', 'un tarjeta', 'la minuto'... The TTS reads these aloud."""
    issues = []
    for rx in _GENDER_SLIPS:
        for m in rx.finditer(text):
            issues.append(f"gender slip: '{m.group(0)}'")
    return issues


# ── Layer 1: deterministic facts check ───────────────────────────────
# Number words, for reading a score the narrator wrote out in full. The
# narrator SPELLS numbers on purpose — the text is fed to TTS, where "3-0" is
# read unpredictably and "tres a cero" is not — so "Termina dos a cero" is the
# expected shape of a final score, not an unusual one.
_NUM_WORDS = {
    # Spanish
    "cero": 0, "uno": 1, "un": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4,
    "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
    "once": 11, "doce": 12,
    # English
    "zero": 0, "nil": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12,
}

# Only ever rewrite a number word sitting in a SCORE-SHAPED pair. Substituting
# every "un" in Spanish prose would turn "un disparo" into "1 disparo" and
# manufacture score tokens that were never there — a false pass, which is far
# worse than the false failure this fixes.
_SCORE_PAIR_RE = re.compile(
    rf"\b({'|'.join(sorted(_NUM_WORDS, key=len, reverse=True))}|\d{{1,2}})"
    rf"\s*(?:[-:x]|\s(?:a|to)\s)\s*"
    rf"({'|'.join(sorted(_NUM_WORDS, key=len, reverse=True))}|\d{{1,2}})\b",
    re.IGNORECASE,
)


def _digitise_scores(text: str) -> str:
    """Rewrite word-form scores ("dos a cero") as digits ("2-0") so the score
    checks below see them. Digits already present are left untouched."""
    def one(m):
        a, b = m.group(1).lower(), m.group(2).lower()
        a = _NUM_WORDS.get(a, a)
        b = _NUM_WORDS.get(b, b)
        return f"{a}-{b}"
    return _SCORE_PAIR_RE.sub(one, text)


# Words that sit INSIDE a club's name in running prose without identifying it.
# Only words of 4+ characters ever become team tokens, so this list just has to
# cover the connectors and legal-form words a narrator writes between the parts
# of a name ("Racing DE Santander", "EL Alaves").
# Deliberately NOT here: "Sociedad", "Deportivo", "Sporting". They look generic
# but they are the only distinctive word in Real Sociedad, Deportivo and
# Sporting de Gijon — filtering them leaves those clubs with no token at all.
_TEAM_FILLER = frozenset({
    "de", "del", "la", "el", "los", "las", "y", "e",
    "club", "futbol", "football",
    "fc", "cf", "cd", "ud", "sd", "rc", "rcd", "ca", "sad",
})


def _team_anchored_scores(match: Match, folded: str) -> list[tuple[int, tuple, str]]:
    """(position, sorted pair, as-written) for a score with the TEAM NAMES
    BETWEEN the digits: "Racing de Santander 2, Alaves 1".

    The adjacent-token regex cannot see this form — it needs the two numbers on
    either side of ONE separator, and here a whole club name is in the way. That
    is not an exotic phrasing, it is how a Spanish commentator reads a full-time
    score aloud, and it held a correct Racing 2-1 Alaves recap off the channel:
    the deterministic check reported the final score was "not clearly stated"
    while the LLM judge, reading the very same sentence, called it grounded.

    Anchoring each number to a REAL team name is what keeps this from becoming
    dangerous. Pairing bare digits a few words apart would manufacture scores
    out of minutes and percentages ("al 62 ... un 57 por ciento") and turn a
    false failure into a false PASS, which is the far worse direction here.
    """
    def tokens(name: str) -> set[str]:
        return {t for t in re.findall(r"[a-z0-9]+", _fold(name))
                if len(t) >= 4 and t not in _TEAM_FILLER}

    home_t, away_t = tokens(match.home), tokens(match.away)
    # A token the two sides SHARE identifies neither of them (Real Madrid vs
    # Real Sociedad, Athletic vs Atletico), so it anchors nothing.
    shared = home_t & away_t
    home_t, away_t = home_t - shared, away_t - shared
    if not home_t or not away_t:
        return []

    anchored = []                      # (position, side, number)
    for m in re.finditer(r"\b(\d{1,2})\b", folded):
        # Walk backwards over the words immediately before the number, stepping
        # through the filler a club name carries, and stop at the first word
        # that belongs to neither name.
        side = None
        for w in reversed(re.findall(r"[a-z0-9]+",
                                     folded[max(0, m.start() - 40):m.start()])):
            if w in home_t or w in away_t:
                this = "home" if w in home_t else "away"
                if side and this != side:
                    side = None        # both clubs in one run — ambiguous
                    break
                side = this
            elif w in _TEAM_FILLER:
                continue
            else:
                break
        if side:
            anchored.append((m.start(), side, int(m.group(1))))

    # Two anchored numbers in a row, one per side and close enough together to
    # be one scoreline rather than two sentences that each mention a club.
    pairs = []
    for (p1, s1, n1), (p2, s2, n2) in zip(anchored, anchored[1:], strict=False):
        if s1 != s2 and p2 - p1 <= 60:
            pairs.append((p2, tuple(sorted((n1, n2))), f"{n1}-{n2}"))
    return pairs


# ── Language enforcement ─────────────────────────────────────────────
# A Chinese description was once published under a Spanish title: the fallback
# chain reached qwen, a Chinese-trained model, and nothing checked the language
# because the metadata path runs the facts layer WITHOUT the LLM judge for cost.
# So this must stay deterministic — an LLM check would not protect that path,
# and could itself fail over to a model answering in the wrong language.
#
# Two independent tests, because they catch different drifts:
#   · the WRITING SYSTEM, which catches Chinese, Cyrillic, Arabic and friends
#   · Spanish FUNCTION WORDS, which catch the far likelier drift into English
#     or another Latin-script language, invisible to a script check
_NON_LATIN_RANGES = (
    (0x0370, 0x03FF), (0x0400, 0x052F),          # Greek, Cyrillic (+ supplement)
    (0x0530, 0x058F), (0x0590, 0x05FF),          # Armenian, Hebrew
    (0x0600, 0x06FF), (0x0700, 0x074F),          # Arabic, Syriac
    (0x0780, 0x07BF), (0x0900, 0x0DFF),          # Thaana, all Indic scripts
    (0x0E00, 0x0EFF), (0x0F00, 0x0FFF),          # Thai/Lao, Tibetan
    (0x1000, 0x109F), (0x10A0, 0x10FF),          # Myanmar, Georgian
    (0x1200, 0x139F), (0x13A0, 0x13FF),          # Ethiopic, Cherokee
    (0x1780, 0x17FF), (0x1800, 0x18AF),          # Khmer, Mongolian
    (0x1F00, 0x1FFF),                            # Greek Extended
    (0x2E80, 0x2FDF),                            # CJK + Kangxi radicals
    (0x3000, 0x303F), (0x3040, 0x30FF),          # CJK punctuation, kana
    (0x3100, 0x312F), (0x3130, 0x318F),          # Bopomofo, Hangul jamo
    (0x1100, 0x11FF),                            # Hangul jamo (what NFD produces)
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF),          # CJK ideographs
    (0xA000, 0xA4CF),                            # Yi
    (0xAC00, 0xD7AF),                            # Hangul syllables
    (0xF900, 0xFAFF),                            # CJK compatibility
    (0xFB50, 0xFDFF), (0xFE70, 0xFEFF),          # Arabic presentation forms
    (0xFF00, 0xFFDC),                            # Fullwidth AND halfwidth kana
    (0x20000, 0x3FFFF),                          # CJK extensions B and beyond
)

# Latin-script languages this project generates.
_LATIN_LANGS = {"es", "en", "fr", "it", "pt", "de", "ca", "gl", "eu",
                "nl", "sv", "da", "no", "pl", "ro", "cs", "hu", "tr"}

# Spellings of a language that mean the same thing. Without this, a profile or
# an API caller writing "es-ES" instead of "es" turned the whole guard off — it
# fell through to "unknown language, do not guess" and returned clean.
_LANG_ALIASES = {"spa": "es", "spanish": "es", "castellano": "es", "cast": "es",
                 "eng": "en", "english": "en", "fra": "fr", "french": "fr",
                 "ita": "it", "italian": "it", "por": "pt", "portuguese": "pt"}


def _base_lang(language: str) -> str:
    """Normalise a language tag to its base subtag: es-ES, es_419, Spanish -> es."""
    raw = (language or "es").strip().lower().replace("_", "-")
    raw = raw.split("-")[0]
    return _LANG_ALIASES.get(raw, raw)


# Function words are the honest signal for language identity: they are frequent,
# closed-class and survive any subject matter, unlike the proper nouns that
# dominate a football recap and look identical in every language.
_MARKERS = {
    "es": {"el", "la", "los", "las", "de", "del", "que", "en", "con", "por",
           "para", "un", "una", "y", "se", "su", "al", "lo", "es", "pero",
           "como", "mas", "más", "sin", "sobre", "desde", "cuando", "tras"},
    "en": {"the", "of", "and", "to", "in", "with", "for", "was", "were", "his",
           "their", "from", "after", "which", "that", "this", "have", "has"},
    "pt": {"o", "os", "as", "do", "da", "dos", "das", "que", "em", "com", "para",
           "uma", "não", "mas", "seu", "pelo", "pela"},
    "it": {"il", "lo", "gli", "della", "che", "con", "per", "una", "sono",
           "nel", "dal", "suo", "anche", "dopo"},
    "fr": {"le", "les", "des", "du", "que", "dans", "avec", "pour", "une",
           "est", "sur", "par", "ses", "mais", "cette"},
}

_WORD_RE = re.compile(r"[a-záéíóúüñàèìòùâêîôûçãõäöß]+", re.IGNORECASE)


def _wrong_script(text: str, language: str) -> str:
    """Characters from a writing system the target language never uses.

    A THRESHOLD applies rather than firing on the first character: a Spanish
    recap may legitimately gloss a club or a player in its own script ("el
    Ολυμπιακός", "Артем Довбик"), and this profile covers a Japanese-named club.
    Failing those costs three regeneration attempts and ships the draft anyway,
    so a handful of foreign characters inside otherwise-Spanish prose is treated
    as a quotation, while a text actually written in another script is not.
    """
    lang = _base_lang(language)
    if lang not in _LATIN_LANGS:
        return ""              # no script rules for this target; do not guess
    bad = [ch for ch in (text or "")
           if any(lo <= ord(ch) <= hi for lo, hi in _NON_LATIN_RANGES)]
    if not bad:
        return ""
    # Quotation, or genuinely another script? Judge by PROPORTION, not by a raw
    # count: a club name glossed natively runs about ten characters ("el
    # Ολυμπιακός"), which a small fixed threshold rejects, while text actually
    # written in another script is overwhelmingly made of it. A long foreign
    # passage inside a long text is caught by the absolute arm.
    ratio = len(bad) / max(len(text or ""), 1)
    if ratio < 0.15 and len(bad) < 40:
        return ""
    return "".join(dict.fromkeys(bad))[:12]


def _wrong_latin_language(text: str, language: str) -> str:
    """The Latin-script language `text` looks like, when it is not `language`.

    This is the drift a script check cannot see, and the likelier one: the
    fallback chain is full of English-biased models, so a Spanish instruction is
    far more often answered in English than in Chinese. Deliberately conservative
    — it only speaks up when the target's own function words are nearly absent
    AND another language's clearly dominate, so a Spanish sentence quoting an
    English phrase never trips it.
    """
    lang = _base_lang(language)
    if lang not in _MARKERS:
        return ""
    words = [w.lower() for w in _WORD_RE.findall(text or "")]
    if len(words) < 25:
        return ""              # too short to judge; a title is not evidence
    counts = {code: sum(w in marks for w in words)
              for code, marks in _MARKERS.items()}
    own = counts[lang]
    rival, rival_n = max(((c, n) for c, n in counts.items() if c != lang),
                         key=lambda kv: kv[1])
    own_ratio = own / len(words)
    # Spanish prose runs well over 15% function words. Requiring the target to
    # be under 4% AND a rival to more than double it keeps this far away from
    # any real Spanish text.
    if own_ratio < 0.04 and rival_n >= max(4, own * 2 + 2):
        return rival
    return ""


# ── What a narration may not add to the facts ────────────────────────────
# Each of these is a slip the judge let through on a real script, and each is
# decidable from the text: the judge is a backstop, not the only gate.

_CORNER_WORDS = re.compile(r"\bcorner|\bsaque de esquina|\btiro de esquina")
_BREAK_WORDS = re.compile(r"\bcontragolpe|\bcontraataque|\ba la contra\b|\buna contra\b")
# Word-bounded: "golpea el travesaño" is no goal.
_GOAL_SAID = re.compile(r"\bgo+l(?:azo|es)?\b|\bmarca\b|\banota\b|\bla clava\b")
_ORIGIN_SAID = {"corner": "from a corner", "fast_break": "on the break",
                "set_piece": "from a set piece", "": "from open play"}


def _origin_issues(match: Match, text: str) -> list[str]:
    """A goal told as coming from a corner, or on the break, when the data says
    otherwise. Zaragoza 0-3 Barcelona went out with Gabriel Jesus's third "tras
    un tiro de esquina", where ESPN has "a cross following a set piece
    situation" — a free kick on the right — and the judge let it through.

    Read only in a sentence that tells this goal and no other: the scorer named
    with a goal word or the goal's minute, and no other scorer beside him. A
    scorer of two is read only where this goal's minute is said: Dembélé's first
    against Slovan came from a corner, his second did not."""
    from pipeline.goal_play import parse
    from pipeline.scene_timeline import minute_num
    folded = _fold(text)
    issues = []
    for g in match.goals:
        situation = parse(g.description or "", g.kind).situation
        for s, e in _name_windows(g.player, folded):
            if _is_assist_mention(folded, s):
                continue
            ends = [m.start() for m in _SENT_END.finditer(folded)]
            lo = max([i + 1 for i in ends if i < s], default=0)
            hi = min([i for i in ends if i >= e], default=len(folded))
            sentence = folded[lo:hi]
            if any(o is not g and o.player != g.player
                   and any(lo <= a < hi for a, _ in _name_windows(o.player, folded))
                   for o in match.goals):
                continue
            said_minute = re.search(rf"\b{minute_num(g.minute)}\b", sentence)
            if sum(o.player == g.player for o in match.goals) > 1:
                if not said_minute:
                    continue
            elif not (_GOAL_SAID.search(sentence) or said_minute):
                continue
            for said, words in (("corner", _CORNER_WORDS), ("fast_break", _BREAK_WORDS)):
                if situation != said and words.search(sentence):
                    issues.append(f"{g.player}'s {g.minute}' goal came "
                                  f"{_ORIGIN_SAID[situation]}, not "
                                  f"{_ORIGIN_SAID[said]}")
    return issues


_BAR_SAID = re.compile(r"\blarguero|\btravesano|\bcruceta")
_POST_SAID = re.compile(r"\bpalo\b|\bposte\b")


def _woodwork_issues(match: Match, text: str) -> list[str]:
    """A shot off the post told as off the bar, or the other way round: CE Europa
    1-0 Málaga had Adrià Padillo's shot off the right post "golpea el larguero",
    while the scene drawn from the data said "¡AL PALO!". Read in the sentence
    that names the player and says one of them."""
    folded = _fold(text)
    ends = [m.start() for m in _SENT_END.finditer(folded)]
    issues = []
    for w in match.woodwork:
        bar = w.part == "bar"
        for s, e in _name_windows(w.player, folded):
            lo = max([i + 1 for i in ends if i < s], default=0)
            hi = min([i for i in ends if i >= e], default=len(folded))
            sentence = folded[lo:hi]
            if (_POST_SAID if bar else _BAR_SAID).search(sentence) and \
                    not (_BAR_SAID if bar else _POST_SAID).search(sentence):
                issues.append(f"{w.player}'s {w.minute}' shot hit the "
                              f"{'bar (larguero)' if bar else 'post (palo)'}, not the "
                              f"{'post' if bar else 'bar'}")
                break
    return issues


# A penalty that did not go in, told as scored. Real Ávila 1-3 Real Madrid: "Darius
# Fustos convierte el tiro con la derecha, pero el balón se queda pegado en el
# travesaño" — "convierte" is scoring, and the reel shows the miss.
_SCORED_SAID = re.compile(r"\b(?:convierte|convirtio|transforma|transformo|anota|anoto|marca|"
                          r"marco|materializa|materializo|mete|metio|clava|clavo)\b")
_MISSED_SAID = re.compile(r"\b(?:falla|fallo|para|paro|detiene|detuvo|ataja|atajo|palo|poste|"
                          r"larguero|travesano|fuera|desvia|desvio|yerra|erra|marra|estrella)\b")


def _missed_pen_scored_issues(match: Match, text: str) -> list[str]:
    """A missed penalty's taker said to score it: a scoring verb within a few
    words after his name, before anything that says the kick failed."""
    folded = _fold(text)
    issues = []
    for p in match.missed_pens:
        for _, e in _name_windows(p.player, folded):
            after = folded[e:e + 60]
            scored, missed = _SCORED_SAID.search(after), _MISSED_SAID.search(after)
            if scored and (not missed or scored.start() < missed.start()):
                issues.append(f"{p.player} did NOT score his {p.minute}' penalty "
                              f"({_NOT_SCORED_SAY.get(p.outcome, 'it was missed')}): never say "
                              f"he converted or scored it")
                break
    return issues


_NOT_SCORED_SAY = {"saved": "it was saved", "woodwork": "it hit the woodwork",
                   "wide": "it went wide"}


_VAR_SAID = re.compile(r"\bvar\b|\bmonitor\b")


def _var_issues(match: Match, text: str) -> list[str]:
    """A VAR review the facts never mention. Zaragoza 0-3 Barcelona: "el VAR
    revisa y el árbitro muestra la roja a João Cancelo", for a red card that
    ESPN reports with no review and no reason at all."""
    if not _VAR_SAID.search(_fold(text)):
        return []
    facts = [*(match.notes or []), *(g.description or "" for g in match.goals),
             *(c.reason or "" for c in match.cards), *(p.description for p in match.missed_pens)]
    if any(re.search(r"\bVAR\b|review|overturned|disallowed|ruled out", f, re.IGNORECASE)
           for f in facts):
        return []
    return ["a VAR review is not in the facts — do not invent one"]


_COUNT = {"un": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
          "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12,
          "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16, "diecisiete": 17,
          "dieciocho": 18, "diecinueve": 19, "veinte": 20, "veinticinco": 25, "treinta": 30}
_RIGHT_AFTER = re.compile(r"[\s,]*(?:en el|al|el|a los)\s+(\d{1,3})\b")
_RELATIVE_MINUTE = re.compile(
    r"\b(" + "|".join(_COUNT) + r"|\d{1,2})\s+minutos?\s+(?:despues|mas tarde)\b"
    r"|\bal minuto siguiente\b")


def _relative_minute_issues(match: Match, text: str) -> list[str]:
    """A minute counted from another event that does not add up. "Cuatro
    minutos más tarde" after the 49th told a 55th-minute booking, and "tres
    minutos después, al 12" followed a card at 10. The sum is checked against
    the minute the same sentence states, or failing that against the events of
    the players it names; what nothing pins down is left alone."""
    from pipeline.scene_timeline import minute_num
    folded = _fold(text)
    events = [(e.minute, e.player)
              for e in [*match.goals, *match.cards, *match.missed_pens, *match.woodwork]]
    ends = [m.start() for m in _SENT_END.finditer(folded)]
    marks = sorted([(m.start(), "abs", m) for m in _MINUTE_SAID.finditer(folded)]
                   + [(m.start(), "rel", m) for m in _RELATIVE_MINUTE.finditer(folded)],
                   key=lambda x: x[0])
    issues, current = [], None
    for at, kind, m in marks:
        if kind == "abs":
            current = int(m.group(1))
            continue
        if current is None:
            continue
        n = 1 if m.group(1) is None else _COUNT.get(m.group(1)) or int(m.group(1))
        expected = current + n
        hi = min([i for i in ends if i >= m.end()], default=len(folded))
        # The minute said right after it ("tres minutos después, al 12"), or the
        # first player of an event named after it in the same sentence.
        right = _RIGHT_AFTER.match(folded, m.end())
        stated = int(right.group(1)) if right else None
        named = sorted((a, minute) for minute, player in events
                       for a, _ in _all_name_spans(player, folded) if m.end() <= a < hi)
        told = [minute for a, minute in named if a == named[0][0]] if named else []
        # Added time is said many ways ("90+2", "en el descuento"): not checked.
        if expected > 90 or any("+" in str(x) for x in told):
            current = None
            continue
        if stated is not None:
            wrong = stated != expected
            current = stated
        elif told:
            wrong = expected not in {minute_num(x) for x in told}
            current = expected if not wrong else minute_num(told[0])
        else:
            current = expected
            continue
        if wrong:
            issues.append(f"'{m.group(0)}' after the {expected - n}' makes {expected}', "
                          "which is not the minute of what follows — say each event's "
                          "own minute ('al 12', 'en el 66')")
    return issues


_MINUTE_SAID = re.compile(r"\b(?:minuto|al|el|del|a los)\s+(\d{1,3})\b(?!\s*[-:]\s*\d)")


def _anticipation_issues(match: Match, text: str) -> list[str]:
    """A minute said before anything happens, and then again at its event:
    "desde el minuto 33, el equipo verdiblanco tomó las riendas", then "al
    minuto 33, tras un córner…". Read up to the sentence that names the first
    player of an event; a minute said there once is the event's own lead-in
    ("¡al minuto 1, GOOOL del Atlético!" before naming Barrios)."""
    from pipeline.scene_timeline import minute_num
    folded = _fold(text)
    players = [*(g.player for g in match.goals), *(c.player for c in match.cards),
               *(p.player for p in match.missed_pens), *(w.player for w in match.woodwork)]
    starts = [s for p in players for s, _ in _all_name_spans(p, folded)]
    if not starts:
        return []
    first = min(starts)
    head = folded[:max([m.start() + 1 for m in _SENT_END.finditer(folded, 0, first)],
                       default=0)]
    minutes = {str(minute_num(m)) for m in
               [*(g.minute for g in match.goals), *(c.minute for c in match.cards),
                *(p.minute for p in match.missed_pens), *(w.minute for w in match.woodwork)]}
    again = {m.group(1) for m in _MINUTE_SAID.finditer(folded, len(head))}
    said = next((m.group(1) for m in _MINUTE_SAID.finditer(head)
                 if m.group(1) in minutes and m.group(1) in again), None)
    if said is None:
        return []
    return [f"the {said}' is said before its event — say each minute once, "
            "at its event"]


# How many goals one player needs for each word. A team's "manita" is not here.
_TALLY = {"doblete": 2, "hat-trick": 3, "hat trick": 3, "hattrick": 3, "triplete": 3,
          "poker": 4, "repoker": 5}
_TALLY_SAID = re.compile(r"\b(" + "|".join(re.escape(k) for k in _TALLY) + r")\b")


def _tally_issues(match: Match):
    """A hat-trick nobody scored. Zaragoza 0-3 Barcelona had Gabriel Jesus
    "completando el hat-trick" with his second goal — the third was Adeyemi's —
    and the judge let it through."""
    scored: dict[str, int] = {}
    for g in match.goals:
        if "Own" not in (g.kind or ""):
            scored[g.player] = scored.get(g.player, 0) + 1
    most = max(scored.values(), default=0)

    def check(text: str) -> list[str]:
        return [f"'{m.group(1)}' needs {_TALLY[m.group(1)]} goals by one player, "
                f"and nobody scored more than {most}"
                for m in _TALLY_SAID.finditer(_fold(text)) if _TALLY[m.group(1)] > most]
    return check


# An ellipsis right after a word that cannot end a phrase: the sentence was cut
# off. "El árbitro muestra la amarilla a… Y termina 0-3" went out that way; a
# pause before a shout ("y… ¡AL PALO!", "es… ¡Senne Lammens!") is style.
_CUT_OFF = re.compile(r"\b(?:a|al|de|del|el|la|los|las|un|una|por|para|con|sin|sobre|"
                      r"en|entre|hacia|hasta|desde)\s*(?:…|\.\.\.)(?!\s*¡)")


def _unfinished_issues(text: str) -> list[str]:
    m = _CUT_OFF.search(_fold(text))
    if m is None:
        return []
    return [f"an unfinished sentence ('{m.group(0).strip()}') — finish every sentence"]


def facts_check(match: Match, text: str, language: str = "es", *,
                ordered_score: bool = True, summary: bool = False) -> dict:
    """Cheap, deterministic verification against the raw match data.

    `ordered_score`: when True (a play-by-play narration), the LAST score-shaped
    token must be the final. Set False for YouTube title+description, where the
    title carries the final FIRST and the description may recount a running
    score ('se adelantó 1-0') last — there the 'last token = final' rule would
    false-fail. The 'final must appear at least once' rule still applies.

    `summary`: set alongside it for the same title+description. A summary is
    not a transcript, so it is not required to LABEL every penalty and own
    goal; it is still forbidden to invent one, to miscolour a card, to name the
    wrong body part or to state a wrong score."""
    issues = []

    # Language first: the parameter was accepted here and never used, so a
    # description generated in the wrong writing system passed every other check
    # (the scores and names it quoted were correct) and was published.
    wrong = _wrong_script(text, language)
    if wrong:
        issues.append(f"text is not written in {language} "
                      f"(found non-Latin characters: {wrong})")
    else:
        other = _wrong_latin_language(text, language)
        if other:
            issues.append(f"text reads as '{other}', not {language}")

    # Verify the FINAL score. A play-by-play narration states running scores as
    # it goes, so "the correct pair appears somewhere" is not enough — a wrong
    # invented final could slip past while a true running score matches. So we
    # check the LAST score-shaped token in the text equals the real final, and
    # that no OTHER score appears in a full-time context.
    # Normalise unicode dashes (‑ – —) to a plain hyphen first.
    norm = text.translate({0x2010: "-", 0x2011: "-", 0x2012: "-",
                           0x2013: "-", 0x2014: "-", 0x2212: "-"})
    norm = _digitise_scores(norm)
    h, a = match.home_goals, match.away_goals
    # A goalless draw is narrated as "empate sin goles" far more often than as a
    # literal "0-0", so the score-token check would false-fail almost every real
    # 0-0 narration. Only enforce the token when at least one goal was scored.
    if h is not None and a is not None and (h or a):
        sep = r"\s*(?:[-:x]|\s(?:a|to)\s)\s*"
        score_re = re.compile(rf"\b(\d{{1,2}}){sep}(\d{{1,2}})\b")
        # A sorted PAIR, not a set: order-agnostic either way, but a set
        # collapses a draw to a single element and then reports a 1-1 as
        # 'the last score stated (1)', which reads like a bug to the human the
        # hold is asking to review it.
        target = tuple(sorted((h, a)))         # order-agnostic final score
        # Both scans run over the SAME folded text so their positions are
        # comparable: "2-1" and "Racing 2, Alaves 1" are the same statement
        # written two ways and have to be ordered against each other.
        folded = _fold(norm)
        # Each hit carries how it was WRITTEN as well as the order-agnostic
        # pair, so the message a human reads quotes the text back to them
        # ("the last score stated (0-1)") instead of a re-sorted version of it.
        found = [(m.start(), tuple(sorted((int(m.group(1)), int(m.group(2))))),
                  f"{m.group(1)}-{m.group(2)}")
                 for m in score_re.finditer(folded)]
        found += _team_anchored_scores(match, folded)
        pairs = sorted(found, key=lambda t: t[0])
        final_str = f"{h}-{a}"                 # as it was actually played

        # 1) The correct final must appear at least once.
        if target not in [pair for _, pair, _w in pairs]:
            issues.append(f"final score {h}-{a} not clearly stated")
        # 2) The LAST score-shaped token that equals a PLAUSIBLE football score
        #    must be the final. Football prose freely contains minute ranges
        #    ("los 90-95 minutos", "el 10-15"), so we ignore trailing pairs whose
        #    numbers are both too large to be a scoreline (>9) before deciding —
        #    otherwise a legitimate range after the score would false-fail.
        elif ordered_score:
            # A SHOOTOUT score lands last by construction: the facts block
            # orders the narrator to state it, so "Final: 1-1 ... y Egipto se
            # impuso 4-2 en los penaltis" ends on (2,4) and every future
            # shootout would be held for "the last score stated is not the
            # final". The two in the archive escaped only by luck.
            allowed = {target}
            if match.home_pens is not None and match.away_pens is not None:
                allowed.add(tuple(sorted((match.home_pens, match.away_pens))))
            # A range has BOTH numbers past nine; a scoreline can have one. The
            # filter used to drop any pair with a number over nine, so a real
            # 10-0 never counted as a score at all and the 9-0 before it was
            # read as the final: Rōnin FC 10-0 San Lorenzo was held — and, with
            # no held videos kept, deleted — for a narration that ended on
            # "diez a cero" and that the LLM judge had found fully grounded.
            scorelike = [(pair, written) for _, pair, written in pairs
                         if pair in allowed or min(pair) <= 9]
            if scorelike and scorelike[-1][0] not in allowed:
                issues.append(f"the last score stated ({scorelike[-1][1]}) "
                              f"is not the final {final_str}")

    # Everything the data states exactly IS checked exactly. Each of these
    # caught (or would have caught) a real shipped mistake: a red card narrated
    # as yellow, a right-footed goal described as 'de zurda', 'César Montaes'.
    issues += _card_color_issues(match, norm)
    issues += _goal_detail_issues(match, norm)
    issues += _goal_type_issues(match, norm, summary=summary)
    issues += _name_spelling_issues(match, text)
    issues += _invented_name_issues(match, text)
    issues += _garbled_team_issues(match, text)
    issues += _tally_issues(match)(norm)
    # _base_lang, not a raw startswith: a profile configured as "spanish" or
    # "castellano" is Spanish everywhere else in this file and was silently
    # losing the grammar check here alone.
    if _base_lang(language) == "es":
        issues += _grammar_issues(norm)
    # A narration, not a title and description: what it may not add to the facts.
    if not summary:
        issues += _origin_issues(match, norm)
        issues += _woodwork_issues(match, norm)
        issues += _missed_pen_scored_issues(match, norm)
        issues += _var_issues(match, norm)
        issues += _relative_minute_issues(match, norm)
        issues += _anticipation_issues(match, norm)
        issues += _unfinished_issues(norm)

    # Free-prose invention beyond these (a player neither scoring nor carded,
    # invented causes) is left to the LLM-judge layer below.
    # One issue per DISTINCT problem: _goal_type_issues appends per goal, so a
    # player who scored two penalties produced the identical sentence twice in
    # the held-back report a human has to read.
    issues = list(dict.fromkeys(issues))
    return {"ok": not issues, "issues": issues}


# ── Layer 2: LLM-as-judge ────────────────────────────────────────────
_JUDGE_SYS = (
    "You are a strict fact-checking judge. Given the MATCH FACTS and a generated "
    "NARRATION, decide if the narration is grounded in the facts (no invented "
    "scores, scorers, minutes; every card keeps its EXACT colour from the facts — "
    "a red card narrated as yellow, or yellow as red, is NOT grounded; a penalty "
    "the facts say was NOT SCORED is never told as a goal; in a substitution who "
    "comes on and who goes off are never swapped; every goal "
    "keeps its exact type — penalty and own goal must be narrated as such — and "
    "its body part: a header never becomes a shot, a right foot never becomes a "
    "left foot, and no body part may be invented), is written "
    "in the expected LANGUAGE, and stays respectful.\n"
    # Without this, the judge reads "grounded" as "complete" and rejects correct
    # prose for what it leaves out. That is the wrong test twice over: a digest
    # segment is a ~20-second condensation that CANNOT list nine bookings, and
    # even a full reel is edited, not a transcript. Judging omission here burned
    # all three regeneration attempts on narrations that invented nothing, and
    # shipped them flagged anyway. Completeness is the narrator prompt's job;
    # this layer exists to catch fabrication and contradiction.
    "IMPORTANT: the narration is an edited summary, not a transcript. Leaving an "
    "event out is NOT a grounding failure — judge ONLY what the narration "
    "actually asserts. Mark grounded=false only when it states something the "
    "facts contradict or never mention. Never mark it false for being "
    "incomplete, condensed, or for omitting cards, goals or statistics.\n"
    # The lower-tier sources report a FINAL SCORE and nothing else. The facts
    # block says so in words, and a judge that reads "no event detail" as "the
    # match finished 0-0" then marks a perfectly correct 4-0 recap ungrounded
    # for stating the very score the facts state at the top. A judge verdict is
    # frozen into the record forever, so this misreading costs the video
    # permanently.
    "Some matches come from a source that reports ONLY the final score. When "
    "the facts say no goal-scorer, minute or card detail is available, that is "
    "MISSING DATA and NOT a 0-0: judge the narration against the Final score "
    "line, and never mark it ungrounded for stating a score the facts state.\n"
    "Respond as JSON only: "
    '{"grounded": bool, "language_ok": bool, "tone_ok": bool, "reason": str}.'
)


# The judge runs on a REASONING model, which spends tokens thinking before it
# answers. 300 was enough for the older non-reasoning judge but truncates a
# reasoning one mid-thought: the completion then carries no `content`, the LLM
# wrapper falls back to the `reasoning` text, and the judge "fails to parse" on
# every single call — silently disabling this whole layer while `verify()` keeps
# passing narrations on the facts check alone. The budget must clear the
# reasoning plus the verdict.
_JUDGE_MAX_TOKENS = 1200


def llm_judge(match: Match, text: str, language: str, *, provider: str | None = None,
              model: str | None = None) -> dict:
    from pipeline.narrator import _facts_block

    user = (
        f"MATCH FACTS:\n{_facts_block(match)}\n\n"
        f"EXPECTED LANGUAGE: {language}\n\n"
        f"NARRATION:\n{text}"
    )
    raw = call_llm(
        [{"role": "system", "content": _JUDGE_SYS}, {"role": "user", "content": user}],
        provider=provider, model=model, max_tokens=_JUDGE_MAX_TOKENS,
        label="Guardrail",
    )
    try:
        data = json.loads(repair_json(extract_json(raw)))
        if not isinstance(data, dict) or "grounded" not in data:
            raise ValueError("judge returned no usable verdict")
    except Exception as e:
        # Unparseable judge output must NOT fail closed: a judge model that
        # answers in prose would otherwise flag every clean narration and burn
        # the whole retry budget. Signal "unknown" so verify() falls back to
        # the deterministic facts layer, exactly like a transport error does.
        return {"parsed": False, "error": str(e)}
    return {
        "parsed": True,
        "grounded": bool(data.get("grounded", False)),
        "language_ok": bool(data.get("language_ok", False)),
        "tone_ok": bool(data.get("tone_ok", True)),
        "reason": data.get("reason", "no reason returned"),
    }


def verify(match: Match, text: str, language: str, *,
           judge_provider: str | None = None, judge_model: str | None = None,
           use_judge: bool = True) -> dict:
    """Combined verdict. `passed` is True only if both layers agree.

    When the judge is unreachable OR returns unparseable output, we fall back
    to the deterministic facts layer (fail-open on the judge) rather than
    blocking a clean narration on a flaky judge model."""
    facts = facts_check(match, text, language)
    result = {"facts": facts, "passed": facts["ok"]}
    if use_judge:
        try:
            judge = llm_judge(match, text, language, provider=judge_provider,
                              model=judge_model)
            result["judge"] = judge
            if judge.get("parsed"):
                result["passed"] = (facts["ok"] and judge["grounded"]
                                    and judge["language_ok"])
            # else: judge unusable -> keep facts-only verdict (already set)
        except Exception as e:  # noqa: BLE001
            result["judge"] = {"error": str(e)}
    return result
