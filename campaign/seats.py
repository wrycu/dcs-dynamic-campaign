"""Players' seats in flights, and the times around getting into the jet (campaign/session.py).

Shared by the briefing room (its buttons) and the session (commit, fly, the deadline).
"""
from __future__ import annotations

from .model import CampaignState, Flight, FlightState

FLY_OPEN_S = 20 * 60   # Fly opens this long before take-off (asked 2026-11-27)
CAN_GET_IN = (FlightState.PLANNED, FlightState.TAXI, FlightState.ENROUTE, FlightState.ON_STATION)   # late too, or back after a lost connection
LATE_S = 10 * 60       # nobody in the jets this long after take-off: the AI flies it
MAX_FLIGHT = 4         # the most jets a player flight grows to (a DCS group's flight; [server] max_flight_size)


def seat_of(f: Flight, ucid: str | None) -> int | None:
    """The player's seat in the flight (1-based), or None."""
    if ucid is None:
        return None
    return next((seat for seat, who in sorted(f.player_seats.items()) if who == ucid), None)


def seat_name(f: Flight, seat: int) -> str:
    """The seat's callsign, as its unit is named in the session mission: "Uzi 4-1"."""
    return f"{f.callsign}-{seat}"


def group_label(f: Flight) -> str:
    """The flight's Client group in the session mission: "Uzi 4 SEAD"."""
    return f"{f.callsign} {f.mission}"


def free_seats(f: Flight) -> list[int]:
    """Seats a player can still join: any empty one, or once committed only its Client seats (the
    others are AI in the mission)."""
    seats = sorted(f.slots) if f.committed else range(1, f.aircraft + 1)
    return [s for s in seats if not f.player_seats.get(s)]


def spare_jets(st: CampaignState, f: Flight) -> int:
    """Its squadron's ready jets not planned for any flight yet: what a player flight can grow by."""
    sq = st.squadrons.get(f.squadron_id)
    if sq is None:
        return 0
    planned = sum(o.aircraft for o in st.flights.values()
                  if o.squadron_id == sq.id and o.state is FlightState.PLANNED and not o.mid_air)
    return sq.aircraft_ready - planned


def grow_block(st: CampaignState, f: Flight, limit: int = MAX_FLIGHT) -> str | None:
    """Why a full player flight can't take another jet for one more player, or None if it can
    (asked 2026-12-03: flights grow to fit their players, up to ``limit``)."""
    if f.committed:
        return f"{f.callsign} is committed: its other seats are AI"
    if f.state is not FlightState.PLANNED:
        return f"{f.callsign} has taken off"
    if f.aircraft >= limit:
        return f"{f.callsign} is full ({limit} jets, the most a flight can have)"
    if spare_jets(st, f) <= 0:
        sq = st.squadrons.get(f.squadron_id)
        return f"{f.callsign} is full, and {sq.name if sq else 'its squadron'} has no more jets ready"
    return None


def grow(f: Flight) -> int:
    """One more jet for one more player (``grow_block`` said it can): its new seat."""
    if not f.planned_size:
        f.planned_size = f.aircraft
    f.aircraft += 1
    return f.aircraft


def leave_seat(f: Flight, seat: int) -> None:
    """A player gives up their seat. An uncommitted flight grown for players gives back the empty
    jets at its end, down to the size it was planned at (a seat in the middle stays: the AI's)."""
    f.player_seats[seat] = None
    shrink(f)
    if not f.committed and not any(f.player_seats.values()):
        f.pylons = None        # nobody's any more: as planned


def shrink(f: Flight) -> None:
    """Back to its planned size, as far as its last seats are empty (not once committed: its jets
    are in the session mission)."""
    if f.committed or not f.planned_size:
        return
    while f.aircraft > f.planned_size and not f.player_seats.get(f.aircraft):
        f.player_seats.pop(f.aircraft, None)
        f.aircraft -= 1
    del f.airframes[f.aircraft:]
    if f.aircraft == f.planned_size:
        f.planned_size = 0
