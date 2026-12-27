"""Name the stores on the stock loadouts' pylons (data/stores.json), for the kneeboard's payload.

    python3 -m tools.extract_stores [--dcs PATH] [--saved PATH] [--out data/stores.json]

A pylon holds a store by its CLSID ("{B06DD79A-...}": a LAU-118 with an AGM-88C). DCS's own table
of them is compiled into the game; lua/devtools/stores_probe.lua dumps it from the mission editor's
database to Saved Games/DCS/Logs/campaign_stores.json, which this reads first. Ids it doesn't have
are named from the comments the install's aircraft files put beside them ("-- LAU-118 + AGM-88"),
which cover about two thirds. Only the ids data/payloads.json, data/custom_payloads.json and data/stations.json use are kept:
{clsid: {"name": ..., "count": weapons on it (racks) or null, "source": "dcs" | "comment"}}.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from tools.extract_payloads import DEFAULT_DCS

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAVED = Path.home() / "Games" / "dcs-world" / "drive_c" / "users" / Path.home().name / "Saved Games" / "DCS"
COMMENT = re.compile(r'''(?:CLSID|\bid)\s*=\s*"([^"]+)"[^\n]*?--\s*([^\n]*)''')


def comments(dcs: Path) -> dict[str, str]:
    """CLSID -> the comment most often beside it in the aircraft files."""
    seen: dict[str, Counter] = defaultdict(Counter)
    for root in ("CoreMods", "Mods"):
        for f in (dcs / root).rglob("*.lua"):
            if "UnitPayloads" in f.parts:
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in COMMENT.finditer(text):
                c = m.group(2).split("--")[-1].strip()
                if c and len(c) < 60:
                    seen[m.group(1)][c] += 1
    return {k: v.most_common(1)[0][0] for k, v in seen.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dcs", type=Path, default=DEFAULT_DCS)
    ap.add_argument("--saved", type=Path, default=DEFAULT_SAVED)
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "stores.json")
    args = ap.parse_args()
    used = {c for f in ("payloads.json", "custom_payloads.json") if (ROOT / "data" / f).exists()
            for t, lo in json.loads((ROOT / "data" / f).read_text()).items() if not t.startswith("_")
            for entry in lo.values() for c in entry["pylons"].values()}
    if (ROOT / "data" / "stations.json").exists():   # what else the players' jets can carry (tools/extract_stations.py)
        used |= {c for st in json.loads((ROOT / "data" / "stations.json").read_text()).values() for s in st.values() for c in s}
    used -= {"<CLEAN>"}
    dump = args.saved / "Logs" / "campaign_stores.json"
    dcs = json.loads(dump.read_text()) if dump.exists() else {}
    if not dcs:
        print(f"no {dump}: run lua/devtools/stores_probe.lua in DCS first for DCS's own names")
    notes = comments(args.dcs)
    out = {}
    for c in sorted(used):
        d = dcs.get(c) or {}
        if d.get("name"):
            out[c] = {"name": d["name"], "count": d.get("count") or d.get("elements"), "source": "dcs"}
        elif c in notes:
            out[c] = {"name": notes[c], "count": None, "source": "comment"}
    args.out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    src = Counter(v["source"] for v in out.values())
    print(f"{args.out}: {len(out)} of {len(used)} stores named ({dict(src)}); {len(used) - len(out)} unnamed")


if __name__ == "__main__":
    main()
