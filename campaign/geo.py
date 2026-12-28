"""DCS map coordinates from latitude/longitude, without DCS.

Each DCS terrain is a transverse Mercator projection on WGS84, with map x = northing and
y = easting (metres). The parameters are per terrain (the same ones pydcs and other tools use),
and are checked against DCS's own ``coord.LLtoLO`` in tests/test_geo.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .model import Pos

A = 6378137.0                 # WGS84
F = 1 / 298.257223563
E2 = F * (2 - F)
EP2 = E2 / (1 - E2)


@dataclass(frozen=True)
class TM:
    lon0: float          # central meridian, degrees
    k0: float
    false_easting: float
    false_northing: float


TERRAINS = {
    "Syria": TM(39.0, 0.9996, 282801.00000003993, -3879865.9999999935),
    "Caucasus": TM(33.0, 0.9996, -99516.9999999732, -4998114.999999984),
    "PersianGulf": TM(57.0, 0.9996, 75755.99999999645, -2894933.0000000377),
    "MarianaIslands": TM(147.0, 0.9996, 238417.99999989968, -1491840.000000048),
    "Nevada": TM(-117.0, 0.9996, -193996.80999964548, -4410028.063999966),
    "SinaiMap": TM(33.0, 0.9996, 169221.9999999585, -3325312.9999999693),
    "Kola": TM(21.0, 0.9996, -62702.00000000087, -7543624.999999979),
    "Afghanistan": TM(63.0, 0.9996, -300149.9999999864, -3759657.000000049),
}


def _meridian_arc(phi: float) -> float:
    e4, e6 = E2 * E2, E2 * E2 * E2
    return A * ((1 - E2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi
                - (3 * E2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * math.sin(2 * phi)
                + (15 * e4 / 256 + 45 * e6 / 1024) * math.sin(4 * phi)
                - (35 * e6 / 3072) * math.sin(6 * phi))


def ll_to_xy(terrain: str, lat: float, lon: float) -> Pos:
    """Map position (x north, y east) of a latitude/longitude, as DCS's coord.LLtoLO gives it."""
    p = TERRAINS[terrain]
    phi, lam = math.radians(lat), math.radians(lon - p.lon0)
    n = A / math.sqrt(1 - E2 * math.sin(phi) ** 2)
    t = math.tan(phi) ** 2
    c = EP2 * math.cos(phi) ** 2
    a = lam * math.cos(phi)
    easting = p.k0 * n * (a + (1 - t + c) * a ** 3 / 6 + (5 - 18 * t + t * t + 72 * c - 58 * EP2) * a ** 5 / 120)
    northing = p.k0 * (_meridian_arc(phi) + n * math.tan(phi) * (
        a * a / 2 + (5 - t + 9 * c + 4 * c * c) * a ** 4 / 24
        + (61 - 58 * t + t * t + 600 * c - 330 * EP2) * a ** 6 / 720))
    return Pos(northing + p.false_northing, easting + p.false_easting)


def mgrs(lat: float, lon: float, digits: int = 4) -> str:
    """A military grid, "37S BT 1234 5678": ``digits`` of easting and northing each (4: to 10 m). Not for the poles, nor
    the zones round Norway that break the pattern."""
    zone = int((lon + 180) // 6) + 1
    phi, lam = math.radians(lat), math.radians(lon - (zone * 6 - 183))
    n = A / math.sqrt(1 - E2 * math.sin(phi) ** 2)
    t, c, a = math.tan(phi) ** 2, EP2 * math.cos(phi) ** 2, lam * math.cos(phi)
    east = 500_000 + 0.9996 * n * (a + (1 - t + c) * a ** 3 / 6 + (5 - 18 * t + t * t + 72 * c - 58 * EP2) * a ** 5 / 120)
    north = 0.9996 * (_meridian_arc(phi) + n * math.tan(phi) * (
        a * a / 2 + (5 - t + 9 * c + 4 * c * c) * a ** 4 / 24 + (61 - 58 * t + t * t + 600 * c - 330 * EP2) * a ** 6 / 720))
    north += 10_000_000 if lat < 0 else 0
    band = "CDEFGHJKLMNPQRSTUVWX"[min(19, int((lat + 80) // 8))]
    col = ("ABCDEFGH", "JKLMNPQR", "STUVWXYZ")[(zone - 1) % 3][int(east // 100_000) - 1]
    row = "ABCDEFGHJKLMNPQRSTUV"[(int(north // 100_000) + (5 if zone % 2 == 0 else 0)) % 20]
    step = 10 ** (5 - digits)
    return f"{zone}{band} {col}{row} {int(east % 100_000 // step):0{digits}d} {int(north % 100_000 // step):0{digits}d}"


def xy_to_ll(terrain: str, pos: Pos) -> tuple[float, float]:
    """Latitude and longitude (degrees) of a map position: the inverse of ``ll_to_xy``."""
    p = TERRAINS[terrain]
    m = (pos.x - p.false_northing) / p.k0
    mu = m / (A * (1 - E2 / 4 - 3 * E2 ** 2 / 64 - 5 * E2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - E2)) / (1 + math.sqrt(1 - E2))
    phi1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu)
            + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
            + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    n1 = A / math.sqrt(1 - E2 * math.sin(phi1) ** 2)
    t1 = math.tan(phi1) ** 2
    c1 = EP2 * math.cos(phi1) ** 2
    r1 = A * (1 - E2) / (1 - E2 * math.sin(phi1) ** 2) ** 1.5
    d = (pos.y - p.false_easting) / (n1 * p.k0)
    lat = phi1 - (n1 * math.tan(phi1) / r1) * (
        d * d / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 * c1 - 9 * EP2) * d ** 4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1 * t1 - 252 * EP2 - 3 * c1 * c1) * d ** 6 / 720)
    lon = (d - (1 + 2 * t1 + c1) * d ** 3 / 6
           + (5 - 2 * c1 + 28 * t1 - 3 * c1 * c1 + 8 * EP2 + 24 * t1 * t1) * d ** 5 / 120) / math.cos(phi1)
    return math.degrees(lat), p.lon0 + math.degrees(lon)
