"""Reconcile declared shelf loads with actual tray weights and re-quote the slot.

A slot's setpoint is chosen again after every permitted shelf has been weighed.
Shelf positions and the soak duration stay untouched; only the whole-degree
setpoint may move, and only inside each shelf's monitored thermal envelope.
"""
from typing import Annotated

from pydantic import AliasChoices, BaseModel, Field, StringConstraints

from core.errors import DomainError
from domain import kiln_inventory as kilns, thermal_regression

MIN_SETPOINT = 800
MAX_SETPOINT = 1300
# Idempotency key for one weighing submission; clients may use any stable ID.
WeighRef = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{3,64}$")]


class WeighInput(BaseModel):
    shelf: kilns.Code
    mass_g: Annotated[int, Field(
        ge=1, le=1_000_000, strict=True,
        validation_alias=AliasChoices("mass_g", "actual_mass_g", "weight_g", "weighed_g"))]
    weigh_ref: Annotated[WeighRef, Field(
        validation_alias=AliasChoices("weigh_ref", "weighing_ref", "reference", "ref"))]


def _latest_weighings(conn, slot):
    return conn.execute(
        "SELECT DISTINCT ON (shelf) shelf, mass_g, weigh_ref, recorded_by, recorded_at, permit "
        "FROM shelf_weighings WHERE slot=%s ORDER BY shelf, id DESC",
        (slot,),
    ).fetchall()


def _reservations(conn, slot):
    return conn.execute(
        "SELECT r.slot,r.shelf,r.ware,r.permit,c.glaze,c.pieces,c.low_c,c.high_c,k.max_load_g "
        "FROM reserved_shelves r "
        "JOIN firing_slots f ON f.code=r.slot "
        "JOIN consignments c ON c.code=r.ware "
        "JOIN kiln_shelves k ON k.kiln=f.kiln AND k.shelf=r.shelf "
        "WHERE r.slot=%s ORDER BY r.shelf",
        (slot,),
    ).fetchall()


def _forecast_row(conn, slot):
    row = conn.execute("SELECT * FROM slot_forecasts WHERE slot=%s", (slot,)).fetchone()
    if row is None:
        return None
    row = dict(row)
    reserved = {r["shelf"]: r for r in _reservations(conn, slot)}
    row["shelves"] = []
    for item in conn.execute(
        "SELECT shelf,mass_g,estimated_c,within_required FROM forecast_shelves "
        "WHERE slot=%s ORDER BY shelf", (slot,),
    ).fetchall():
        shelf = dict(item)
        ware = reserved.get(shelf["shelf"])
        if ware is not None:
            shelf["ware"] = ware["ware"]
            shelf["low_c"] = ware["low_c"]
            shelf["high_c"] = ware["high_c"]
            shelf["max_load_g"] = ware["max_load_g"]
        row["shelves"].append(shelf)
    return row


def forecast(conn, slot):
    row = _forecast_row(conn, slot)
    if row is not None:
        return row
    card = conn.execute("SELECT * FROM firing_cards WHERE slot=%s", (slot,)).fetchone()
    if card is not None:
        return _card_forecast(conn, card)
    firing = conn.execute("SELECT * FROM firing_slots WHERE code=%s", (slot,)).fetchone()
    if firing is None:
        return None
    weighed = {r["shelf"]: r for r in _latest_weighings(conn, slot)}
    shelves = [{"shelf": r["shelf"], "mass_g": weighed[r["shelf"]]["mass_g"],
                "estimated_c": None, "within_required": None}
               for r in _reservations(conn, slot) if r["shelf"] in weighed]
    return {
        "slot": slot, "status": "pending",
        "reason": "Weigh every permitted shelf to settle this slot's setpoint",
        "setpoint_c": None, "soak_min": firing["soak_min"],
        "original_setpoint_c": firing["original_setpoint_c"],
        "shelves": shelves,
    }


def invalidate(conn, slot):
    """A newly permitted shelf makes any earlier quote stale."""
    conn.execute("DELETE FROM slot_forecasts WHERE slot=%s", (slot,))
    conn.execute(
        "UPDATE firing_slots SET setpoint_c=COALESCE(original_setpoint_c, setpoint_c) "
        "WHERE code=%s AND NOT ready", (slot,),
    )


def _card_forecast(conn, card):
    """The signed card's frozen setpoint and weights, shaped like a resolved quote."""
    return {
        "slot": card["slot"], "status": "ready", "reason": None,
        "setpoint_c": card["setpoint_c"], "soak_min": card["soak_min"],
        "original_setpoint_c": card["original_setpoint_c"],
        "shelves": [dict(r) for r in conn.execute(
            "SELECT shelf,mass_g,estimated_c,within_required FROM card_shelves "
            "WHERE slot=%s ORDER BY shelf", (card["slot"],),
        ).fetchall()],
    }


def _store(conn, slot, *, status, reason, setpoint_c, soak_min, original, shelves):
    conn.execute(
        "INSERT INTO slot_forecasts(slot,status,reason,setpoint_c,soak_min,original_setpoint_c,computed_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,now()) "
        "ON CONFLICT (slot) DO UPDATE SET status=excluded.status,reason=excluded.reason,"
        "setpoint_c=excluded.setpoint_c,soak_min=excluded.soak_min,"
        "original_setpoint_c=excluded.original_setpoint_c,computed_at=excluded.computed_at",
        (slot, status, reason, setpoint_c, soak_min, original),
    )
    conn.execute("DELETE FROM forecast_shelves WHERE slot=%s", (slot,))
    for shelf in shelves:
        conn.execute(
            "INSERT INTO forecast_shelves(slot,shelf,mass_g,estimated_c,within_required) "
            "VALUES (%s,%s,%s,%s,%s)",
            (slot, shelf["shelf"], shelf["mass_g"], shelf.get("estimated_c"), shelf.get("within_required")),
        )


def _select_setpoint(wares, calibrations, masses, soak, original):
    """Return (setpoint, estimates) or (None, reason).

    Candidate setpoints are whole degrees shared by every shelf's monitored
    history.  A candidate survives only if every batch's estimate lands in its
    required heat interval.  Among survivors the one nearest the original
    setpoint wins, and an equal distance keeps the lower degree.
    """
    low = MIN_SETPOINT
    high = MAX_SETPOINT
    for cal in calibrations.values():
        low = max(low, int(cal["low"][0]))
        high = min(high, int(cal["high"][0]))
    if low > high:
        return None, "No whole-degree setpoint lies inside every shelf's monitored history"
    candidates = list(range(low, high + 1))
    estimates = {}
    for shelf, cal in calibrations.items():
        estimates[shelf] = thermal_regression.predict_many(cal, soak, masses[shelf], candidates)
    winners = []
    for index, candidate in enumerate(candidates):
        if all(wares[shelf]["low_c"] <= estimates[shelf][index] <= wares[shelf]["high_c"]
               for shelf in calibrations):
            winners.append((abs(candidate - original), candidate))
    if not winners:
        return None, "No common whole-degree setpoint keeps every batch within its required heat interval"
    chosen = min(winners)[1]
    index = candidates.index(chosen)
    return chosen, {shelf: values[index] for shelf, values in estimates.items()}


def settle_locked(conn, firing):
    """Requires the caller to hold the firing slot row lock. Never discards weights."""
    slot = firing["code"]
    original = firing["original_setpoint_c"]
    if original is None:
        original = firing["setpoint_c"]
        conn.execute("UPDATE firing_slots SET original_setpoint_c=%s WHERE code=%s AND original_setpoint_c IS NULL",
                     (original, slot))
    # A signed card replays the setpoint and the weights frozen at signing.
    card = conn.execute("SELECT * FROM firing_cards WHERE slot=%s", (slot,)).fetchone()
    if card is not None:
        return _card_forecast(conn, card)
    reservations = _reservations(conn, slot)
    weighed = {row["shelf"]: row for row in _latest_weighings(conn, slot)}
    if not reservations:
        return _write(conn, slot, "pending", "No permitted shelf is waiting for actual weight", None, firing, original, [])
    missing = [r["shelf"] for r in reservations if r["shelf"] not in weighed]
    if missing:
        shelves = [
            {"shelf": r["shelf"], "mass_g": weighed[r["shelf"]]["mass_g"], "estimated_c": None, "within_required": None}
            for r in reservations if r["shelf"] in weighed
        ]
        return _write(conn, slot, "pending", "Waiting for actual weights on: " + ", ".join(missing),
                      None, firing, original, shelves)
    return _quote(conn, slot, firing, original, reservations, weighed)


def _quote(conn, slot, firing, original, reservations, weighed):
    """Check capacity, envelope and pick a common setpoint from the latest weights."""
    shelves = [{"shelf": r["shelf"], "mass_g": weighed[r["shelf"]]["mass_g"]} for r in reservations]
    for r in reservations:
        if weighed[r["shelf"]]["mass_g"] > r["max_load_g"]:
            return _write(conn, slot, "blocked", f"Actual weight exceeds {r['shelf']} shelf capacity",
                          None, firing, original, shelves)
    calibrations = {}
    for r in reservations:
        try:
            calibrations[r["shelf"]] = thermal_regression.calibrate(conn, firing, r["shelf"])
        except DomainError as exc:
            return _write(conn, slot, "blocked", exc.detail, None, firing, original, shelves)
    soak = firing["soak_min"]
    for r in reservations:
        cal = calibrations[r["shelf"]]
        mass = weighed[r["shelf"]]["mass_g"]
        if mass < cal["low"][2] or mass > cal["high"][2]:
            return _write(conn, slot, "blocked",
                          f"Actual weight on {r['shelf']} is outside its monitored load history",
                          None, firing, original, shelves)
        if soak < cal["low"][1] or soak > cal["high"][1]:
            return _write(conn, slot, "blocked", "Soak duration is outside the shelves' monitored history",
                          None, firing, original, shelves)
    masses = {r["shelf"]: weighed[r["shelf"]]["mass_g"] for r in reservations}
    wares = {r["shelf"]: r for r in reservations}
    chosen, estimates = _select_setpoint(wares, calibrations, masses, soak, original)
    if chosen is None:
        return _write(conn, slot, "blocked", estimates, None, firing, original, shelves)
    shelves = [dict(s) for s in shelves]
    for s in shelves:
        value = estimates[s["shelf"]]
        s["estimated_c"] = value
        s["within_required"] = wares[s["shelf"]]["low_c"] <= value <= wares[s["shelf"]]["high_c"]
    conn.execute("UPDATE firing_slots SET setpoint_c=%s WHERE code=%s", (chosen, slot))
    return _write(conn, slot, "ready", None, chosen, firing, original, shelves)


def _write(conn, slot, status, reason, setpoint, firing, original, shelves):
    # A deferred or incomplete quote must not leave an unvalidated setpoint behind.
    conn.execute("UPDATE firing_slots SET setpoint_c=%s WHERE code=%s AND NOT ready", (original, slot))
    _store(conn, slot, status=status, reason=reason, setpoint_c=setpoint,
           soak_min=firing["soak_min"], original=original, shelves=shelves)
    return _forecast_row(conn, slot)


def _lock_slot(conn, code):
    row = conn.execute("SELECT * FROM firing_slots WHERE code=%s FOR UPDATE", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Firing slot not reserved")
    return row


def weigh(conn, slot_code, data, actor, permit_code=None):
    # The slot row lock serializes a re-weigh against a card signing: whichever
    # commits first decides.  A booked re-weigh is always replayed idempotently.
    firing = _lock_slot(conn, slot_code)
    prior = conn.execute("SELECT * FROM shelf_weighings WHERE weigh_ref=%s", (data.weigh_ref,)).fetchone()
    if prior is not None:
        return _replay(conn, firing, data, permit_code, prior)
    if conn.execute("SELECT 1 FROM firing_cards WHERE slot=%s", (firing["code"],)).fetchone() is not None:
        raise DomainError(409, "Firing slot has a signed handoff card")
    if conn.execute("SELECT 1 FROM loading_permits WHERE slot=%s", (firing["code"],)).fetchone() is None:
        raise DomainError(409, "Actual weighing is only accepted after a loading permit is signed")
    reservation = conn.execute(
        "SELECT slot,shelf,permit FROM reserved_shelves WHERE slot=%s AND shelf=%s",
        (firing["code"], data.shelf),
    ).fetchone()
    if reservation is None:
        raise DomainError(409, "Shelf does not carry a loading permit in this firing slot")
    if permit_code is not None and reservation["permit"] != permit_code:
        raise DomainError(409, "Shelf is not reserved on this loading permit")
    row = conn.execute(
        "INSERT INTO shelf_weighings(slot,shelf,permit,mass_g,weigh_ref,recorded_by) "
        "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (weigh_ref) DO NOTHING RETURNING *",
        (firing["code"], data.shelf, reservation["permit"], data.mass_g, data.weigh_ref, actor),
    ).fetchone()
    if row is None:
        prior = conn.execute("SELECT * FROM shelf_weighings WHERE weigh_ref=%s", (data.weigh_ref,)).fetchone()
        return _replay(conn, firing, data, permit_code, prior)
    # Recording the weight wins; a re-quote that cannot satisfy every batch blocks
    # the card but never discards the measurement.
    return {"weighing": row, "duplicate": False, "forecast": settle_locked(conn, firing)}


def _replay(conn, firing, data, permit_code, prior):
    """Acknowledge the same measurement again without booking a second row."""
    if prior["slot"] != firing["code"] or prior["shelf"] != data.shelf or prior["mass_g"] != data.mass_g:
        raise DomainError(409, "Weighing reference already booked for a different measurement")
    if permit_code is not None and prior["permit"] != permit_code:
        raise DomainError(409, "Weighing reference belongs to another loading permit")
    return {"weighing": prior, "duplicate": True, "forecast": settle_locked(conn, firing)}
