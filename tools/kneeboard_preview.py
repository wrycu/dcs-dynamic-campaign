"""Draw flights' kneeboard pages (campaign/kneeboard.py) from the campaign save, without DCS.

    python3 -m tools.kneeboard_preview                 # every planned player flight
    python3 -m tools.kneeboard_preview "Enfield 7"     # flights by callsign or id
    python3 -m tools.kneeboard_preview --all           # every planned flight

Writes PNGs to build/kneeboards/ (``--out``), as the session mission would carry them. Airfield ids,
runways and elevations, the weather, and the mission clock, come from the engine's cache of the last mission it
saw (build/cache/airbases/<map>.json); without it, airfields are matched by name for their radios
and navaids, and times are on the campaign clock.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from campaign import kneeboard, navaids, persist
from campaign.geography import load_geography
from campaign.model import FlightState
from campaign.scenario_file import load_scenario_def
from campaign.server import AIRBASES_CACHE
from campaign.settings import ServerConfig
from campaign.theater import load_theater, theater_dir
from tools.extract_theater import DCS_DIR

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("flights", nargs="*", help="callsigns or flight ids (default: the planned player flights)")
    ap.add_argument("--all", action="store_true", help="every planned flight")
    ap.add_argument("--save", type=Path, default=Path(ServerConfig().save))
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "kneeboards")
    args = ap.parse_args()
    snap = persist.load(args.save)
    st = snap.state
    scenario = str(snap.extra.get("scenario") or "")
    sd = load_scenario_def(ROOT / "data" / "scenarios" / f"{scenario}.toml") if scenario else None
    map_name = sd.map if sd else st.theater_map
    th = load_theater(theater_dir(map_name) / "map.json")
    theatre = next((k for k in kneeboard.geo.TERRAINS if k.lower() == map_name.lower()), map_name)
    cache = AIRBASES_CACHE / f"{(st.theater_map or 'map').lower()}.json"
    cached = json.loads(cache.read_text()) if cache.exists() else {}
    if not cached:
        print(f"no {cache} (start a mission with the server once): times are on the campaign clock, "
              "airfields without runways or elevation")
    ctx = kneeboard.Context(st, th, theatre, magvar=sd.magvar if sd else 0.0,
                            tod_offset=float(cached.get("tod_offset") or 0.0), airbases=cached.get("airbases") or {},
                            weather=cached.get("weather"),
                            navaids=navaids.load(DCS_DIR, theatre), geography=load_geography(theater_dir(map_name)))
    want = {w.lower() for w in args.flights}
    flights = [f for f in st.flights.values()
               if (f.id.lower() in want or f.callsign.lower() in want) if want] if want else \
        [f for f in st.flights.values() if f.state is FlightState.PLANNED and (args.all or f.player_preferred)]
    if not flights:
        raise SystemExit("no such flights" if want else "no planned flights")
    kb = kneeboard.Kneeboard(ctx)
    args.out.mkdir(parents=True, exist_ok=True)
    for f in sorted(flights, key=lambda f: f.takeoff_time):
        sq = st.squadrons[f.squadron_id]
        for name, data in kb.pages(f, sq.aircraft_type).items():
            p = args.out / Path(name).name
            p.write_bytes(data)
            print(p)


if __name__ == "__main__":
    main()
