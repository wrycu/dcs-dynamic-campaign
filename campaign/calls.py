"""What players say to GROUND and to OPS: the words each may hear (``WORDS``, ``OPS_WORDS``, ``TROOPS_WORDS``), and what they
ask (``parse``, ``answer``, ``to_troops``).

The words are few on purpose: every one more is another that a call's own can be mistaken for (Burble's lesson).
"""
from __future__ import annotations

from dataclasses import dataclass

from .flight_spawn import CALLSIGN_NAMES

DIGITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "niner": 9}
WORDS = (*DIGITS, *(n.lower() for n in CALLSIGN_NAMES), "ground", "ready", "request", "taxi", "to", "say", "again", "repeat", "instructions",
         "which", "what", "runway", "where", "am", "i", "going", "lost", "copy", "wilco", "roger", "radio", "check", "hold", "short", "cross",
         "clear", "parking")
OPS_WORDS = (*DIGITS, *(n.lower() for n in CALLSIGN_NAMES), "ops", "accept", "affirm", "affirmative", "wilco", "decline", "negative", "unable",
             "say", "again", "repeat", "coordinates", "give", "it", "back", "cancel", "tasking", "copy", "roger", "radio", "check")
TROOPS_WORDS = (*DIGITS, *(n.lower() for n in CALLSIGN_NAMES), "on", "off", "station", "check", "checking", "in", "out", "leaving", "here", "yes", "affirm",
                "affirmative", "no", "negative", "say", "again", "repeat", "radio", "copy", "roger", "wilco", "with", "you", "for", "to", "help")
YES, NO = {"accept", "affirm", "affirmative", "wilco"}, {"decline", "negative", "unable"}


@dataclass(frozen=True)
class Call:
    text: str
    ground: bool                     # it says "Ground"
    ask: str = ""                    # "taxi", "again", "runway", "lost" (departures.ASKS), "check", "ready" (at the runway?), "ack", or "": unclear
    callsign: str = ""               # "Pontiac 6-1", as far as it was said: "Pontiac 6", "Pontiac"
    runways: tuple[int, ...] = ()    # their numbers, read back


def parse(text: str) -> Call:
    words = [w for w in text.lower().split() if w != "[unk]"]
    has = set(words)
    runways, callsign = [], ""
    for i, w in enumerate(words):
        digits = []
        for d in words[i + 1:]:
            if d not in DIGITS:
                break
            digits.append(DIGITS[d])
        if w == "runway":
            for a in range(0, len(digits), 2):            # "one five three three" is 15/33
                n = int("".join(map(str, digits[a:a + 2])))
                if 1 <= n <= 36:
                    runways.append(n)
        elif w.capitalize() in CALLSIGN_NAMES and not callsign:
            callsign = w.capitalize() + (f" {digits[0]}" if digits else "") + (f"-{digits[1]}" if len(digits) > 1 else "")
    if {"radio", "check"} <= has:
        ask = "check"
    elif {"say", "again"} <= has or "repeat" in has:
        ask = "again"
    elif "runway" in has and has & {"which", "what"}:
        ask = "runway"
    elif "lost" in has or "where" in has:
        ask = "lost"
    elif has & {"ready", "request"}:
        ask = "taxi" if "taxi" in has or "request" in has else "ready"
    elif runways or has & {"copy", "wilco", "roger", "hold"}:
        ask = "ack"
    elif has & {"taxi", "clear", "parking"}:       # "clear of the runway": they want to know the way
        ask = "taxi"
    else:
        ask = ""
    return Call(text, "ground" in has, ask, callsign, tuple(runways))


@dataclass(frozen=True)
class Answer:
    ops: bool                        # it says "Ops"
    what: str                        # "accept", "decline", "again", "coordinates", "back", "check", "ack", or "": unclear
    named: bool                      # it says who's talking, or something that may be


def answer(text: str) -> Answer:
    """What a player says to OPS about a divert (campaign/diverts.py). Somebody who wants to hear it again hasn't decided, whatever else
    they say; nor has somebody who says yes and no."""
    has = set(text.lower().split())
    if {"radio", "check"} <= has:
        what = "check"
    elif "coordinates" in has:
        what = "coordinates"
    elif "again" in has or "repeat" in has:
        what = "again"
    elif "cancel" in has or {"give", "back"} <= has:
        what = "back"
    elif has & YES and has & NO:
        what = ""
    elif has & YES:
        what = "accept"
    elif has & NO:
        what = "decline"
    else:
        what = "ack" if has & {"copy", "roger"} else ""
    return Answer("ops" in has, what, bool(has & {"[unk]", *DIGITS, *(n.lower() for n in CALLSIGN_NAMES)}))


def to_troops(text: str) -> tuple[str, str]:
    """What a player says to our troops in a battle: ("in", "out", "again", "check", "yes", "no", "ack", "hail": only who they are, or "":
    unclear; their callsign, as far as it was said)."""
    has, who = set(text.lower().split()), parse(text).callsign
    if {"radio", "check"} <= has:
        what = "check"
    elif "again" in has or "repeat" in has:
        what = "again"
    elif "leaving" in has or has & {"off", "out"} and has & {"station", "check", "checking"}:
        what = "out"
    elif has & NO or "no" in has:
        what = "no"
    elif "station" in has or "in" in has and has & {"check", "checking"} or "here" in has:
        what = "in"
    elif has & YES - {"wilco"} or "yes" in has:
        what = "yes"
    elif has & {"copy", "roger", "wilco"}:
        what = "ack"
    else:
        what = "hail" if who else ""
    return what, who
