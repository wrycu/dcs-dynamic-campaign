"""Big messages to a player's PC, in pieces.

DCS's RPC carries small messages, but a big one never arrives, and neither side hears of it (2026-12-31: the briefing
room's map, 88 to 99 kB, while its 1 to 3 kB updates came). So the arguments of a ``client_rpc`` that are bigger than ``PART``
go as text, cut up, in ``campaignPart`` events; the client script puts them together and does what the whole would have.
"""
from __future__ import annotations

import itertools
import json
import time
from typing import Any

PARTS_VERSION = 57    # the client script's first version with campaignPart
PART = 3000           # characters: as much as is known to arrive
_ids = itertools.count(int(time.time()))   # not the ones of the engine before this one


def parts(data: dict[str, Any]) -> list[dict[str, Any]]:
    """A ``client_rpc``'s data as those of its pieces, or as it is if it's small."""
    text = json.dumps(data.get("args") or [], separators=(",", ":"))   # ASCII, so it can be cut anywhere
    if len(text) <= PART:
        return [data]
    cut = [text[i:i + PART] for i in range(0, len(text), PART)]
    of = next(_ids)
    return [{"player_id": data["player_id"], "method": "campaignPart",
             "args": [{"id": of, "part": i, "parts": len(cut), "method": data["method"], "text": t}]} for i, t in enumerate(cut, 1)]
