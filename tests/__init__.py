# Rides answer road queries from DCS's road file when it's been cached (campaign/roadnet.py,
# tools/extract_roads.py); tests don't read a real cache.
from pathlib import Path as _Path

from campaign import roadnet as _roadnet

_roadnet.CACHE_DIR = _Path("/nonexistent/roads")

# The server caches DCS's airbases when it connects (campaign/server.py): the tests' engines write
# theirs to a scratch folder, not over the real cache a new campaign's mission reads
# (campaign/base_mission.py).
import tempfile as _tempfile

from campaign import base_mission as _base_mission, server as _server

_server.AIRBASES_CACHE = _Path(_tempfile.mkdtemp(prefix="campaign-tests-airbases-"))
_base_mission.AIRBASES_CACHE = _Path("/nonexistent/airbases")

# The comms plan keeps clear of the map's airfield towers (campaign/comms.py): tests don't read DCS's files.
from campaign import comms as _comms

_comms.map_towers = lambda theatre, dcs_dir=None: (250.1, 122.1)


def over_the_network(op, data):
    """The tests' Hooks call this: a remote player's PC gets a table with a field called "n" empty (docs/protocol.md, ``client_rpc``)."""
    def look(v, where):
        if isinstance(v, dict):
            assert "n" not in v, f"{where} has a field called n: DCS empties it on the way to a player's PC"
            for k, x in v.items():
                look(x, f"{where}.{k}")
        elif isinstance(v, (list, tuple)):
            for i, x in enumerate(v):
                look(x, f"{where}[{i}]")
    if op == "client_rpc":
        look(data.get("args"), data["method"])


# No player's PC answers here that it has the briefing room's map: don't wait for it.
from campaign import room as _room

_room.MAP_WAIT_S = 0.0
