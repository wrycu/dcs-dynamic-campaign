"""The airframes players' squadrons can fly, and picking them (settings: ``[squadrons]``).

A scenario's player squadrons each have an airframe; the operator may give any of them another, for a
new campaign: ``squadron_1 = "JF-17"``. Its base, strength and id stay the scenario's; what it's called
and the missions it flies follow the airframe. Here are only types the campaign knows enough about:
their speed, range and refuelling (campaign/catalog.py), runway (campaign/basing.py), how well they do
when the engine fights for them (campaign/combat.py), and a loadout for each mission.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Airframe:
    type: str                  # DCS's name for it
    label: str                 # what pilots, and the settings file, call it
    nickname: str              # its squadron's name: "Vipers (F-16C)"
    roles: tuple[str, ...]     # best first
    aliases: tuple[str, ...] = ()
    loadouts: Mapping[str, str] = field(default_factory=dict)   # mission -> loadout (else planner.pick_loadout's)


_JF17_BOMBS = "PL-5Ex2, 2*GBU-12x2, 1100L Tank, WMD7"
_PAVE_SPIKE = "AN/AVQ-23 Pave Spike*1, ALE-40 (30-60)*1, Sargent Fletcher Fuel Tank 600 GAL*1"
_F4_GUIDED = f"ATGM + GUIDED: AGM-65D*4, GBU-12*2, Aim-7E2*3, {_PAVE_SPIKE}"
_F14_BOMBS = "AIM-7M*1, AIM-9M*2, XT*2, GBU-12*2, LANTIRN"

AIRFRAMES: tuple[Airframe, ...] = (
    Airframe("F-16C_50", "F-16C", "Vipers", ("CAP", "SEAD", "STRIKE", "CAS", "RECON"), ("F-16", "Viper")),
    Airframe("FA-18C_hornet", "F/A-18C", "Hornets", ("CAP", "STRIKE", "CAS", "SEAD", "RECON"), ("F-18", "F-18C", "F/A-18", "Hornet")),
    Airframe("A-10C_2", "A-10C", "Hogs", ("CAS",), ("A-10", "A-10C II", "Warthog", "Hog")),
    Airframe("F-15ESE", "F-15E", "Strike Eagles", ("STRIKE",), ("Strike Eagle",)),
    Airframe("F-15C", "F-15C", "Eagles", ("CAP",), ("Eagle",)),
    Airframe("F-14B", "F-14B", "Tomcats", ("CAP", "STRIKE", "RECON"), ("F-14", "Tomcat"),
             {"CAP": "AIM-54C-MK47*4, AIM-7M*2, AIM-9M*2, XT*2", "STRIKE": _F14_BOMBS, "DEAD": _F14_BOMBS,
              "RECON": "TARPS, AIM-7M*2"}),
    Airframe("AV8BNA", "AV-8B", "Harriers", ("CAS", "STRIKE"), ("Harrier", "AV-8B N/A"),
             {"STRIKE": "PGM (H-H-H-H): GBU-12x4, TPOD, Fuel Tankx2",
              "DEAD": "Stand Off: AIM-9M, AGM-122, AGM-65Fx4, Jammer Pod, GAU-12"}),
    Airframe("F-4E-45MC", "F-4E", "Phantoms", ("CAP", "STRIKE", "CAS", "SEAD"), ("F-4", "Phantom"),
             {"CAP": "A2A LONG RANGE: Aim-7M*4, Aim-9M*4, ALE-40 (30-60)*1, Sargent Fletcher Fuel Tank 600 GAL*1, "
                     "Sargent Fletcher Fuel Tank 370 GAL*2",
              "CAS": _F4_GUIDED, "DEAD": _F4_GUIDED,
              "STRIKE": f"GUIDED: GBU-10*2, GBU-12*4, Aim-7E2*3, Aim-9L*4, {_PAVE_SPIKE}",
              "SEAD": "SEAD: AGM-45A*4, Aim-7E2*3, Aim-9L*4, ALQ-131*1, ALE-40 (30-60)*1, Sargent Fl. Fuel Tank 600 Gal*1"}),
    # It can't aim its GBU-12s itself (no targeting pod): plain bombs.
    Airframe("M-2000C", "M-2000C", "Mirages", ("CAP", "STRIKE"), ("Mirage 2000", "Mirage 2000C"),
             {"STRIKE": "Bravo / 4xMk-82 / Magic"}),
    Airframe("JF-17", "JF-17", "Thunders", ("CAP", "STRIKE", "CAS", "SEAD", "RECON"), ("Thunder",),
             {"CAS": _JF17_BOMBS, "STRIKE": _JF17_BOMBS, "DEAD": _JF17_BOMBS,
              "SEAD": "PL-5Ex2, 2*LD-10x2, 1100L Tankx2, SPJ", "RECON": "PL-5Ex2, 1100L Tankx2, WMD7"}),
)
BY_TYPE = {a.type: a for a in AIRFRAMES}
JOBS = {"CAP": "air patrols and escort", "SEAD": "suppressing air defences (SEAD)", "STRIKE": "strikes",
        "CAS": "close air support", "RECON": "reconnaissance"}


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


_NAMES = {_key(n): a for a in AIRFRAMES for n in (a.type, a.label, *a.aliases)}


def find(name: str) -> Airframe:
    """The airframe of that name, however it's written: "F-16C", "f16c", "Viper", "F-16C_50"."""
    try:
        return _NAMES[_key(name)]
    except KeyError:
        raise ValueError(f"no airframe {name!r}; known: {', '.join(a.label for a in AIRFRAMES)}") from None


def player_squadrons(squadrons: Iterable[dict]) -> list[dict]:
    """A scenario's player squadrons in its order: squadron 1, 2... of the settings."""
    return [q for q in squadrons if q.get("player")]


def choose(squadrons: list[dict], picks: Mapping[int, str]) -> list[dict]:
    """A scenario's ``[[squadrons]]`` with the player squadrons in ``picks`` (their number from 1 ->
    airframe) given those airframes. One picked with the airframe it has stays as the scenario wrote it."""
    ours = player_squadrons(squadrons)
    if bad := sorted(n for n in picks if not 1 <= n <= len(ours)):
        raise ValueError(f"no squadron_{bad[0]}: this scenario has {len(ours)} player squadrons")
    frames = {q["id"]: find(picks[n]) for n, q in enumerate(ours, 1) if n in picks}
    frames = {q["id"]: frames[q["id"]] for q in ours if q["id"] in frames and frames[q["id"]].type != q["type"]}
    taken = {(q["side"], q.get("name", q["id"])) for q in squadrons if q["id"] not in frames}
    out = []
    for q in squadrons:
        a = frames.get(q["id"])
        if a is not None:
            name, n = f"{a.nickname} ({a.label})", 1
            while (q["side"], name) in taken:
                n += 1
                name = f"{a.nickname} {n} ({a.label})"
            taken.add((q["side"], name))
            q = {**q, "type": a.type, "name": name, "roles": list(a.roles)}
        out.append(q)
    return out


def missing_jobs(before: list[dict], after: list[dict], side: str) -> list[str]:
    """What a side's squadrons could do and now can't, in words."""
    def roles(qs: list[dict]) -> set[str]:
        return {r for q in qs if q["side"] == side for r in q.get("roles") or []}
    lost = roles(before) - roles(after)
    return [words for r, words in JOBS.items() if r in lost]
