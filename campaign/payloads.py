"""Aircraft loadouts: DCS's stock ones (data/payloads.json, made by tools/extract_payloads.py from the
install) and the campaign's own (data/custom_payloads.json: stock ones with some pylons changed, e.g.
the DEAD loads), which a re-extraction doesn't touch."""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path

PAYLOADS_JSON = Path(__file__).resolve().parent.parent / "data" / "payloads.json"
CUSTOM_JSON = PAYLOADS_JSON.parent / "custom_payloads.json"

# Countermeasures loaded with every payload; DCS doesn't put them in UnitPayloads files.
COUNTERMEASURES: dict[str, tuple[int, int]] = {  # type -> (chaff, flare)
    "F-16C_50": (60, 60), "FA-18C_hornet": (60, 60), "F-15C": (120, 60),
    "MiG-29A": (30, 30), "MiG-29S": (30, 30), "Su-27": (96, 96), "MiG-21Bis": (18, 32),
}
DEFAULT_COUNTERMEASURES = (30, 30)


class UnknownPayload(KeyError):
    pass


@lru_cache(maxsize=1)
def _catalog(path: Path = PAYLOADS_JSON, custom: Path = CUSTOM_JSON) -> dict[str, dict[str, dict]]:
    out = json.loads(path.read_text())
    if custom.exists():
        for t, los in json.loads(custom.read_text()).items():
            if not t.startswith("_"):
                out.setdefault(t, {}).update(los)
    return out


def loadouts(aircraft_type: str) -> list[str]:
    return sorted(_catalog().get(aircraft_type, {}))


def dcs_payload(aircraft_type: str, name: str | None, fuel: float = 1.0) -> dict:
    """The DCS ``payload`` table for a unit: pylons from the named stock loadout ("" or None = clean).

    ``fuel_fraction`` is resolved to kilograms by the mission bridge, which knows each type's tank size.
    """
    pylons: dict[str, dict] = {}
    if name:
        entry = _catalog().get(aircraft_type, {}).get(name)
        if entry is None:
            raise UnknownPayload(f"no loadout {name!r} for {aircraft_type}; known: {loadouts(aircraft_type)[:8]}...")
        pylons = {num: {"CLSID": clsid} for num, clsid in entry["pylons"].items()}
    chaff, flare = COUNTERMEASURES.get(aircraft_type, DEFAULT_COUNTERMEASURES)
    return {"pylons": pylons, "fuel_fraction": max(0.0, min(1.0, fuel)), "chaff": chaff, "flare": flare, "gun": 100}


def air_to_air_score(aircraft_type: str, name: str) -> float:
    """How good a loadout is for a fighter mission, from what's on its pylons (DCS's store names,
    data/stores.json): air-to-air missiles count (radar-guided ones more), fuel tanks a little,
    anything for the ground (bombs, rockets, air-to-surface missiles, pods for them) counts
    against. Loadout names can't be trusted for this: the MiG-21's are descriptions ("Patrol,
    medium range"), and the Hornet's AMRAAM-and-Harpoon one reads like an air-to-air one."""
    entry = _catalog().get(aircraft_type, {}).get(name)
    if entry is None:
        return -math.inf
    known = _stores()
    score = 0.0
    for clsid in entry["pylons"].values():
        info = known.get(clsid) or {}
        store = str(info.get("name") or "")
        low = store.lower()
        n = int(info.get("count") or 0) or max(1, rack_count(clsid), rack_count(store))
        if not store or clsid == "<CLEAN>":
            continue
        if any(w in low for w in AG_STORE_WORDS):
            score -= 3 * n
        elif "aam" in low or "infra red" in low or AA_FAMILY.match(low):
            score += n * (1.5 if any(w in low for w in AA_RADAR) else 0.7 if "r-60" in low else 1.0)
        elif any(w in low for w in FUEL_WORDS):
            score += 0.2
    if any(w in name.lower() for w in ("aerobatic", "nuclear", "catm", "caim", "training", "clean")):
        score -= 10
    return score


AA_FAMILY = re.compile(r"(?:.*\b)?(aim-\d|r-\d|pl-\d|magic|super 530|mica|sd-10|python|derby|aa-\d)")
AA_RADAR = ("radar", "rdr", "amraam", "sarh", "active", "semi-act", "aim-7", "aim-54", "r-27r", "r-27er", "r-77",
            "r-24r", "super 530", "mica-em", "sd-10")
AG_STORE_WORDS = ("asm", "bomb", "rocket", "cbu", "cluster", "agm", "gbu", "kh-", "harpoon", "slam", "jsow",
                  "targeting pod", "tgt pod", "illuminat", "smoke", "nuclear", "dispenser", "upk", "gun pod")


# ----- what's on the pylons, as a pilot reads it (the kneeboard) -----

STORES_JSON = PAYLOADS_JSON.parent / "stores.json"   # clsid -> {name, count} (tools/extract_stores.py)
FUEL_WORDS = ("fuel", "tank", "ptb")


@lru_cache(maxsize=1)
def _stores(path: Path = STORES_JSON) -> dict[str, dict]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _norm(s: str) -> str:
    return "".join(c for c in s.lower() if c.isalnum())


def _common(a: str, b: str) -> int:
    """The longest run of characters ``a`` and ``b`` share."""
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
            best = max(best, k)
    return best


def loadout_items(name: str) -> list[str]:
    """The stores a loadout's name lists, without their counts: "AIM-9X*2, AGM-88C*2, FUEL" ->
    ["AIM-9X", "AGM-88C", "FUEL"]. The names are DCS's and readable; their counts aren't reliable."""
    out = []
    for part in (x.strip() for x in (name or "").split(",")):
        m = re.match(r"^(.+?)\s*(?:\*|\s+x\s+)\s*\d+$", part, re.IGNORECASE)
        if part:
            out.append(m.group(1) if m else part)
    return out


RACKS = ("LAU", "TER", "MER", "BRU", "MBD", "CLB", "SUU", "MAK", "CBLS", "APU", "AKU", "BRD")


def short_name(name: str) -> str:
    """The weapon in DCS's name for a store, as a pilot calls it: "TER-9/A - 2 x GBU-12 - 500lb
    Laser Guided Bomb" GBU-12, "LAU-117 - AGM-65D - Maverick D (IIR ASM)" AGM-65D, "AIM-120C AMRAAM -
    Active Radar AAM" AIM-120C AMRAAM, "BDU-50LGB * 2" BDU-50LGB, "6x Mk-82 - 500lb GP Bomb LD
    (MER)" Mk-82."""
    parts = [p.strip() for p in re.sub(r"^\d+\s*[x*]\s*", "", name.strip()).split(" - ") if p.strip()]
    if not parts:
        return name
    pick = parts[0]
    for p in parts[1:]:
        m = re.match(r"^\d+\s*x\s*(.+)$", p)
        if m:   # "2 x GBU-12": what the rack holds
            pick = m.group(1)
            break
    else:
        if len(parts) > 1 and parts[0].upper().startswith(RACKS):   # a launcher, then what's on it
            pick = parts[1]
    pick = re.sub(r"\s*[*x]\s*\d+$", "", pick)          # "BDU-50LGB * 2"
    pick = re.sub(r"\s*\((?:MER|TER|[A-Z]{3}-\d+[A-Z/]*)\)$", "", pick)   # "(MER)", "(LAU-34)"
    return pick.strip() or name


def rack_count(text: str) -> int:
    """Weapons on one pylon, from a store's id or name: "{BRU57_2*GBU-38}" 2, "{CFT_L_GBU_12_x_4}" 4,
    "LAU_88_AGM_65H_3" 3; else 1."""
    t = text.strip("{}")
    for pat in (r"(\d+)\s*\*", r"[_ ]x_?(\d+)\b", r"_(\d+)$", r"\*\s*(\d+)$"):
        m = re.search(pat, t, re.IGNORECASE)
        if m and 1 < int(m.group(1)) <= 12:
            return int(m.group(1))
    return 1


GPS_WEAPON = re.compile(r"AGM-154|JSOW|GBU-3[128]|GBU-54|JDAM", re.IGNORECASE)


def gps_stations(aircraft_type: str, loadout: str | None) -> list[int]:
    """The stations with GPS-guided bombs (JSOW, JDAM) on one jet with the loadout, in order: each has
    its own pre-planned (PP) missions in the jet."""
    entry = _catalog().get(aircraft_type, {}).get(loadout or "")
    if entry is None:
        return []
    known = _stores()
    out = []
    for st, clsid in entry["pylons"].items():
        name = str((known.get(clsid) or {}).get("name") or "")
        if GPS_WEAPON.search(name + clsid):
            out.append(int(st))
    return sorted(out)


def stores(aircraft_type: str, loadout: str | None) -> list[tuple[str, int]] | None:
    """Each kind of store on one jet with the loadout and how many: [("AIM-9X", 2), ("AGM-88C", 4),
    ("fuel tank", 1)], counted from its pylons (the loadout's name can be wrong: Run 56's "AGM-88C*2"
    had four). Named as the loadout's name spells it where it matches DCS's name for the store.
    None if a store isn't known (data/stores.json): the caller falls back to the loadout's name."""
    if not loadout:
        return []
    entry = _catalog().get(aircraft_type, {}).get(loadout)
    if entry is None:
        return None
    items = loadout_items(loadout)
    known = _stores()
    counts: dict[str, int] = {}
    for clsid in entry["pylons"].values():
        if not clsid or clsid == "<CLEAN>":
            continue
        info = known.get(clsid)
        base = str(info.get("name") or "") if info else ""
        if not base:
            return None
        n = int(info.get("count") or 0) or max(rack_count(clsid), rack_count(base))
        if any(w in (base + clsid).lower() for w in FUEL_WORDS):
            name = "fuel tank"
        else:
            nb = _norm(base)
            scored = [(_common(_norm(it), nb), it) for it in items if not any(w in it.lower() for w in FUEL_WORDS)]
            score, best = max(scored, default=(0, ""))
            # A loadout item matches when most of it is in DCS's name ("AGM-88C" in "LAU-118 + AGM-88").
            name = best if best and score >= 4 and score >= len(_norm(best)) - 2 else short_name(base)
        counts[name] = counts.get(name, 0) + n
    order = {it: i for i, it in enumerate(items)}
    return sorted(counts.items(), key=lambda kv: (kv[0] == "fuel tank", order.get(kv[0], len(order))))


# ----- the briefing room's LOADOUT page (campaign/room.py), laid out as DCS's rearm window -----

# Stations DCS shows elsewhere than by their number, or under another name: type -> (station, name), from station 1's
# side to the other. Other types' go by number.
STATIONS: dict[str, list[tuple[int, str]]] = {
    "F-16C_50": [(1, "1"), (2, "2"), (3, "3"), (4, "4"), (10, "5L"), (5, "5"), (11, "5R"), (6, "6"), (7, "7"), (8, "8"), (9, "9")],
    "F-15ESE": list(enumerate(("2A", "2", "2B", "L-CFT", "3C", "4C", "TGP", "5", "NVP", "6C", "7C", "R-CFT", "8A", "8", "8B"), 1)),
    "FA-18C_hornet": [(i, str(i)) for i in range(1, 10)],
    "A-10C_2": [(i, str(i)) for i in range(1, 12)],
}
WEAPON = re.compile(r"(?:AIM|AGM|TGM|CATM|GBU|CBU|BDU|BLU|MXU)-\d+[A-Z]*(?:2/L)?|Mk-\d+(?: (?:AIR|Snakeye|Rockeye))?|ALQ-\d+|AAQ-\d+ \w+"
                    r"|ASQ-\d+ \w+|AWW-\d+|SUU-\d+")
# The picture DCS's rearm window has for a store (MissionEditor/data/images/Loadout/Weapon, tools/room_install.py),
# by how its name starts. The board's CAMPAIGN_ROOM_STORES are these.
PICTURES = {
    "AIM-120B": "us_AIM-120B", "AIM-120": "us_AIM-120C", "AIM-9X": "us_AIM-9X", "AIM-9": "us_AIM-9L", "Captive": "us_AIM-9L",
    "AIM-7": "us_AIM-7", "AGM-65": "agm65", "TGM-65": "agm65", "CATM-65": "agm65", "AGM-88": "agm88", "AGM-154": "agm154",
    "AGM-84": "agm84d", "GBU-10": "gbu10", "GBU-12": "gbu12", "GBU-24": "gbu24", "GBU-31": "gbu31", "GBU-38": "gbu38",
    "GBU-54": "gbu54", "CBU-97": "cbu97b", "CBU-105": "cbu97b", "CBU": "CBU", "Mk-20": "Mk20", "Mk-82 AIR": "mk82AIR",
    "Mk-82 Snakeye": "mk82AIR", "Mk-82": "mk82", "Mk-83": "mk83", "Mk-84": "mk84", "BDU-33": "bdu-33", "BDU-50HD": "BDU-50HD",
    "BDU-50": "BDU-50LD", "BLU-107": "blu107", "Fuel": "ptb", "ALQ-131": "alq131", "ALQ-184": "alq184", "AAQ-28": "AAQ-28",
    "AAQ-13": "AAQ-13", "AAQ-14": "AAQ-14", "ASQ-228": "ASQ-228", "ASQ-213": "HTS", "LAU": "lau68",
}


def store_label(name: str) -> tuple[str, int]:
    """DCS's name for what's on a station, as a pilot says it, and how many: "BRU-42 - 3 x Mk-82 - 500lb GP Bomb LD"
    ("Mk-82", 3), "LAU-131 - 7 x UnGd Rkts, 70 mm Hydra 70 M151 HE" ("LAU-131 rockets, M151 HE", 1)."""
    if "Rkts" in name:
        pod = re.search(r"(?:(\d+) x )?(LAU-\d+) - \d+ x", name)
        if pod:
            kind = re.sub(r"^.*(?:Hydra 70|mm)\s*", "", name).strip()
            return f"{pod[2]} rockets, {kind}", int(pod[1] or 1)
    if any(w in name.lower() for w in FUEL_WORDS):
        size = re.search(r"\d+(?= gal)", name)
        return f"Fuel tank{f', {size[0]} gal' if size else ''}", 1
    m = WEAPON.search(name)
    if m is None:
        return short_name(name), rack_count(name)
    before, after = re.search(r"(\d+) x (?:Captive )?(?:AN/)?$", name[:m.start()]), re.search(r"\* (\d+)$", name)
    n = int(before[1]) if before else int(after[1]) if after else 1
    label = {"AWW-13": "AWW-13 datalink pod", "SUU-25": "SUU-25 flares"}.get(m[0], m[0])
    if m[0].startswith("ALQ"):
        label += " jammer"
    return ("Captive " if "Captive AIM" in name else "") + label, n


def picture(label: str) -> str:
    """The picture for a store of that name, or "" (its place stays empty)."""
    return next((p for start, p in PICTURES.items() if label.startswith(start)), "")


def station_list(aircraft_type: str, loadout: str | None) -> list[tuple[str, str, int]]:
    """Every station of the type as DCS's rearm window shows them, from the left (seen from the front, so the last
    first): its name, what's on it with the loadout ("" for nothing) and how many."""
    entry = _catalog().get(aircraft_type, {}).get(loadout or "") or {"pylons": {}}
    on = {int(k): v for k, v in entry["pylons"].items() if v and v != "<CLEAN>"}
    places = STATIONS.get(aircraft_type) or [(i, str(i)) for i in range(1, max(
        (int(k) for e in _catalog().get(aircraft_type, {}).values() for k in e["pylons"]), default=0) + 1)]
    known = _stores()
    out = []
    for number, name in reversed(places):
        store, n = "", 0
        if number in on:
            store, n = store_label(str((known.get(on[number]) or {}).get("name") or "Unknown store"))
        out.append((name, store, n))
    return out
