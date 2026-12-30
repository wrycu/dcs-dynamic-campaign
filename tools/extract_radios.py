"""Write data/radios.json: the radios of the jets players can fly (campaign/airframes.py), from their files in DCS: each radio's
preset channels (MHz) as DCS has them, their modulations (0 AM, 1 FM), whether it takes the whole UHF band (225 MHz up), and whether
its channels have names (which the mission file then has for every one of them).

    uv run python -m tools.extract_radios
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from tools.extract_theater import DCS_DIR

OUT = Path(__file__).parent.parent / "data" / "radios.json"
FILES = {"F-16C_50": "F-16C/F-16C.lua", "FA-18C_hornet": "FA-18C/FA-18C_hornet.lua", "A-10C_2": "A-10/A-10C_2.lua", "F-15ESE": "F-15E/F-15E.lua",
         "F-14B": "F14/Entry/F-14B.lua", "AV8BNA": "AV8BNA/AV8BNA.lua", "F-4E-45MC": "F-4E/Entry/F-4E.lua", "M-2000C": "M-2000C/M-2000C.lua",
         "JF-17": "ChinaAssetPack/Entries/Aircrafts/JF-17.lua"}      # the F-15C has no radio with channels


def table(text: str, start: int) -> str:
    """The {...} at or after ``start``."""
    start, depth = text.index("{", start), 0
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if not depth:
            return text[start:i + 1]
    raise ValueError("a table with no end")


def radios(text: str) -> list[dict[str, Any]]:
    text = re.sub(r"--[^\n]*", "", text)
    m = re.search(r"\bpanelRadio\s*=", text)
    if m is None:
        return []
    panel, out = table(text, m.end()), []
    for name in re.finditer(r"\bname\s*=\s*_\(\"([^\"]+)\"\)\s*,\s*range\s*=", panel):
        chans = panel.index("channels", name.end())
        bands = [(float(a), float(b), mod or "") for a, b, mod in
                 re.findall(r"min\s*=\s*([\d.]+)\s*,\s*max\s*=\s*([\d.]+)(?:\s*,\s*modulation\s*=\s*(\w+))?", panel[name.end():chans])]
        found = {int(n): float(f) for n, f in re.findall(r"\[(\d+)\]\s*=\s*\{[^{}]*?default\s*=\s*([\d.]+)", table(panel, chans))}
        channels = [found[n] for n in range(1, len(found) + 1)]
        fm = [any(a <= c <= b and mod == "MODULATION_FM" for a, b, mod in bands) or c < 88 for c in channels]
        out.append({"name": name[1], "uhf": any(a <= 225 and b >= 399.9 for a, b, _ in bands), "channels": channels, "modulations": [int(f) for f in fm],
                    "named": bool(re.search(r"editableName\s*=\s*true", table(panel, chans)))})
    return out


def main() -> None:
    found = {}
    for kind, path in FILES.items():
        found[kind] = radios((DCS_DIR / "CoreMods" / "aircraft" / path).read_text(encoding="utf-8", errors="replace"))
        print(kind, [(r["name"], "UHF" if r["uhf"] else "-", len(r["channels"])) for r in found[kind]])
    OUT.write_text("{\n" + ",\n".join(f" {json.dumps(k)}: [\n  " + ",\n  ".join(json.dumps(r) for r in v) + "\n ]" for k, v in found.items()) + "\n}\n",
                   encoding="utf-8")


if __name__ == "__main__":
    main()
