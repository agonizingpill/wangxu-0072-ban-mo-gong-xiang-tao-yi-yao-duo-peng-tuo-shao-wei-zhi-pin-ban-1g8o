"""Witness actual per-shelf placement before signing the shared slot's handoff."""
from pydantic import BaseModel, Field
from core.errors import DomainError
from domain import kiln_inventory as kilns, permit_book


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
    kilns.slot(conn, slot, change=True)
    reservations = ledger(conn, slot)
    if not reservations or any(r["witness_ref"] is None for r in reservations):
        raise DomainError(409, "Each permitted shelf must have a live loading witness")
    row = conn.execute(
        "INSERT INTO firing_cards(slot,card_ref,acknowledged_by) VALUES (%s,%s,%s) RETURNING *",
        (slot,data.card_ref,actor),
    ).fetchone()
    conn.execute("UPDATE firing_slots SET ready=true WHERE code=%s", (slot,))
    return row
