"""What DCS lets the players' jets carry on each station (data/stations.json), for the briefing room's loadout tab.

    python3 -m tools.extract_stations [--dcs PATH]      (needs luajit; then python3 -m tools.extract_stores, for the names)

Read from the aircraft's own files in the install (CoreMods/aircraft), run with lua/devtools/stations.lua. Written:
{type: {station: {clsid: {"forbidden": {station: [clsids]}, "required": {...}}}}}, the rules left out where there
are none: a store that can't be (or has to be) with one of those on that other station.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from tools.extract_payloads import DEFAULT_DCS

ROOT = Path(__file__).resolve().parent.parent
FILES = {"A-10C_2": "A-10/A-10C_2", "F-15ESE": "F-15E/F-15E", "F-16C_50": "F-16C/F-16C", "FA-18C_hornet": "FA-18C/FA-18C_hornet"}


def stations(path: Path) -> dict[str, dict[str, dict]]:
    out = subprocess.run([shutil.which("luajit") or "luajit", str(ROOT / "lua/devtools/stations.lua"), str(path)],
                         capture_output=True, text=True, check=True).stdout
    res: dict[str, dict[str, dict]] = {}
    for ln in out.splitlines():
        p = json.loads(ln)
        res[str(p["station"])] = here = {}
        for s in p["stores"]:
            here[s["id"]] = rules = {}
            for kind in ("forbidden", "required"):
                for r in s[kind]:
                    rules.setdefault(kind, {}).setdefault(str(r["station"]), []).extend(r["loadout"])
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dcs", type=Path, default=DEFAULT_DCS)
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "stations.json")
    args = ap.parse_args()
    out = {t: stations(args.dcs / "CoreMods/aircraft" / f"{f}.lua") for t, f in FILES.items()}
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    for t, st in out.items():
        print(t, {n: len(s) for n, s in st.items()})


if __name__ == "__main__":
    main()
