# Rides answer road queries from DCS's road file when it's been cached (campaign/roadnet.py,
# tools/extract_roads.py); tests don't read a real cache.
from pathlib import Path as _Path

from campaign import roadnet as _roadnet

_roadnet.CACHE_DIR = _Path("/nonexistent/roads")
