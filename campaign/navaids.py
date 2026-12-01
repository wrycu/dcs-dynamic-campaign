"""Airfield radios and navaids, read from the DCS install's terrain files (for the kneeboard's
airfield page, backlog item 39).

``Mods/terrains/<theatre>/radio.lua``: each airfield's tower (``radioId = 'airfield<id>_0'``),
with its UHF and VHF frequencies. ``beacons.lua``: TACANs, ILS localizers, VORs and NDBs; an
airfield's own have ``beaconId = 'airfield<id>_<n>'``. Both are Lua tables; this reads the fields it
needs with patterns, a record being the text from one ``radioId`` / ``beaconId`` to the next (the
records nest braces three deep), which is robust to the rest (read 2026-11-30 from Syria).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

# The beacon types worth a pilot's while, as the kneeboard names them.
KINDS = {
    "BEACON_TYPE_TACAN": "TACAN",
    "BEACON_TYPE_VORTAC": "VORTAC",
    "BEACON_TYPE_VOR_DME": "VOR/DME",
    "BEACON_TYPE_VOR": "VOR",
    "BEACON_TYPE_ILS_LOCALIZER": "ILS",
    "BEACON_TYPE_AIRPORT_HOMER": "NDB",
    "BEACON_TYPE_AIRPORT_HOMER_WITH_MARKER": "NDB",
}


@dataclass(frozen=True)
class Navaid:
    kind: str                  # one of KINDS' values
    ident: str
    freq_mhz: float | None     # VOR, ILS (MHz); NDB in kHz is freq_mhz * 1000
    channel: int | None = None  # TACAN channel (X)
    course: float | None = None  # ILS: the localizer's direction, degrees true


@dataclass
class Airfield:
    uhf_mhz: float | None = None
    vhf_mhz: float | None = None
    navaids: list[Navaid] = field(default_factory=list)
    name: str = ""             # radio.lua's comment above its record ("Prince_Hassan")


def _norm(name: str) -> str:
    return "".join(c for c in name.lower() if c.isalnum())


def by_name(airfields: dict[int, Airfield], dcs_name: str) -> Airfield | None:
    """An airfield by its DCS name, when its id isn't known (offline previews; a mission gives ids).
    radio.lua's names are close ("Adana" for "Adana Sakirpasa", "Dumayr" for "Al-Dumayr"): the best
    of an exact match, one name starting the other, or one inside the other, then the nearest in
    length. Not its tower's callsign: some are another field's ("Aleppo" matched Nejrab)."""
    want = _norm(dcs_name)
    best: tuple[int, int, Airfield] | None = None
    for a in airfields.values():
        for n in {_norm(a.name)} - {""}:
            rank = 0 if n == want else 1 if (n.startswith(want) or want.startswith(n)) else 2 if (n in want or want in n) else 9
            if rank < 9 and (best is None or (rank, abs(len(n) - len(want))) < best[:2]):
                best = (rank, abs(len(n) - len(want)), a)
    return best[2] if best else None


def records(text: str, key: str) -> list[tuple[str, str]]:
    """(the key's value, the text after it up to the next one)."""
    ms = list(re.finditer(rf"\b{key}\s*=\s*['\"]([^'\"]*)['\"]", text))
    return [(m.group(1), text[m.end():ms[i + 1].start() if i + 1 < len(ms) else len(text)]) for i, m in enumerate(ms)]


def _field(rec: str, name: str) -> str | None:
    m = re.search(rf"\b{name}\s*=\s*([^;\n]+)", rec)
    return m.group(1).strip().rstrip(",") if m else None


def _num(v: str | None) -> float | None:
    try:
        return float(v) if v is not None else None
    except ValueError:
        return None


def _str(v: str | None) -> str:
    if v is None:
        return ""
    m = re.search(r"['\"]([^'\"]*)['\"]", v)
    return m.group(1) if m else ""


def _airdrome(ident: str) -> int | None:
    m = re.match(r"airfield(\d+)_", ident)
    return int(m.group(1)) if m else None


def parse_radio(text: str) -> dict[int, Airfield]:
    out: dict[int, Airfield] = {}
    for rid, rec in records(text, "radioId"):
        aid = _airdrome(rid)
        if aid is None:
            continue
        def band(name: str) -> float | None:
            b = re.search(rf"\[{name}\]\s*=\s*\{{[^,}}]*,\s*([0-9.]+)", rec)
            return float(b.group(1)) / 1e6 if b else None
        out[aid] = Airfield(uhf_mhz=band("UHF"), vhf_mhz=band("VHF_HI"))
    for m in re.finditer(r"--\s*([^\n]+)\n\s*radioId\s*=\s*'airfield(\d+)_", text):
        if int(m.group(2)) in out:
            out[int(m.group(2))].name = m.group(1).strip()
    return out


def parse_beacons(text: str, airfields: dict[int, Airfield]) -> dict[int, Airfield]:
    for bid, rec in records(text, "beaconId"):
        aid = _airdrome(bid)
        kind = KINDS.get((_field(rec, "type") or "").strip())
        if aid is None or kind is None:
            continue
        hz = _num(_field(rec, "frequency"))
        ch = _num(_field(rec, "channel"))
        course = _num(_field(rec, "direction"))
        nav = Navaid(kind, _str(_field(rec, "callsign")), hz / 1e6 if hz else None,
                     int(ch) if ch is not None and kind in ("TACAN", "VORTAC") else None,
                     course % 360 if course is not None and kind == "ILS" else None)
        airfields.setdefault(aid, Airfield()).navaids.append(nav)
    return airfields


@lru_cache(maxsize=4)
def load(dcs_dir: Path, theatre: str) -> dict[int, Airfield]:
    """Airdrome id -> its tower and navaids; empty if the files aren't there."""
    base = dcs_dir / "Mods" / "terrains" / theatre
    try:
        radios = parse_radio((base / "radio.lua").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        radios = {}
    try:
        return parse_beacons((base / "beacons.lua").read_text(encoding="utf-8", errors="replace"), radios)
    except OSError:
        return radios
