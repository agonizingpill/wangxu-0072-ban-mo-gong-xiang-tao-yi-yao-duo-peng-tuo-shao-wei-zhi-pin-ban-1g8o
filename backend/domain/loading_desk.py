"""Witness actual per-shelf placement before signing the shared slot's handoff."""
from pydantic import BaseModel, Field
from core.errors import DomainError
from domain import actual_weight, kiln_inventory as kilns, permit_book


class LoadWitness(BaseModel):
    shelf: kilns.Code
    ware: kilns.Code
    pieces: int = Field(ge=1, le=200, strict=True)
    witness_ref: kilns.Code


class FireCard(BaseModel):
    card_ref: kilns.Code


def ledger(conn, slot):
    return conn.execute(
        "SELECT r.shelf,r.ware,r.permit,l.witness_ref,l.pieces FROM reserved_shelves r "
        "LEFT JOIN live_loads l USING(slot,shelf) WHERE r.slot=%s ORDER BY r.shelf", (slot,),
    ).fetchall()


def observe(conn, code, data, actor):
    permit = permit_book.load(conn, code)
    firing = kilns.slot(conn, permit["slot"], change=True)
    reserved = next((r for r in ledger(conn, firing["code"]) if r["shelf"] == data.shelf), None)
    if reserved is None or (reserved["permit"],reserved["ware"]) != (code,data.ware):
        raise DomainError(409, "Witnessed ware and shelf must match this signed permit")
    if data.pieces != kilns.ware(conn,data.ware)["pieces"]:
        raise DomainError(409, "Live loading needs the entire declared same-ware consignment")
    return conn.execute(
        "INSERT INTO live_loads(slot,shelf,pieces,witness_ref,loaded_by) VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (firing["code"],data.shelf,data.pieces,data.witness_ref,actor),
    ).fetchone()


def acknowledge(conn, slot, data, actor):
    firing = kilns.slot(conn, slot, change=True)
    reservations = ledger(conn, slot)
    if not reservations or any(r["witness_ref"] is None for r in reservations):
        raise DomainError(409, "Each permitted shelf must have a live loading witness")
    outlook = actual_weight.settle_locked(conn, firing)
    if outlook["status"] != "ready" or any(
            s.get("within_required") is not True for s in outlook["shelves"]):
        raise DomainError(409, "Handoff cannot be signed until every permitted shelf's actual weight quotes a slot setpoint")
    frozen = list(outlook["shelves"])
    row = conn.execute(
        "INSERT INTO firing_cards(slot,card_ref,acknowledged_by,setpoint_c,soak_min,original_setpoint_c) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
        (slot,data.card_ref,actor,outlook["setpoint_c"],outlook["soak_min"],outlook["original_setpoint_c"]),
    ).fetchone()
    for reservation in conn.execute(
            "SELECT shelf,ware FROM reserved_shelves WHERE slot=%s ORDER BY shelf", (slot,)).fetchall():
        item = kilns.ware(conn, reservation["ware"])
        estimate = next(s for s in frozen if s["shelf"] == reservation["shelf"])
        conn.execute(
            "INSERT INTO card_shelves(slot,shelf,ware,mass_g,pieces,estimated_c,within_required) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (slot,reservation["shelf"],reservation["ware"],estimate["mass_g"],item["pieces"],
             estimate["estimated_c"],estimate["within_required"]),
        )
    conn.execute("UPDATE firing_slots SET ready=true, setpoint_c=%s WHERE code=%s",
                 (outlook["setpoint_c"], slot))
    return row
