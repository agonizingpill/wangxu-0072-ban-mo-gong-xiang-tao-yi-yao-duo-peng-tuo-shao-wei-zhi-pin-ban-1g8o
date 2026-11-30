"""Allocate actual shelves atomically and prevent conflicting neighbouring glazed ware."""
from pydantic import BaseModel
from core.errors import DomainError
from domain import actual_weight, firing_plan, kiln_inventory as kilns


class PermitInput(BaseModel):
    code: kilns.Code


def issue(conn, study, data, actor):
    plan = firing_plan.find(conn, study, change=True)
    firing = kilns.slot(conn, plan["slot"], change=True)
    proposals = firing_plan.report(conn, study)
    if plan["phase"] != "scored" or any(p["within_envelope"] is not True for p in proposals):
        raise DomainError(409, "All shelves require acceptable learned thermal placement before permission")
    reserved = conn.execute(
        "SELECT s.shelf,c.glaze FROM reserved_shelves s JOIN consignments c ON s.ware=c.code WHERE s.slot=%s",
        (firing["code"],),
    ).fetchall()
    if {r["shelf"] for r in reserved} & {p["shelf"] for p in proposals}:
        raise DomainError(409, "One or more physical shelves already have a permit in this slot")
    glazes = {r["glaze"] for r in reserved} | {kilns.ware(conn,p["ware"])["glaze"] for p in proposals}
    kilns.require_compatible(conn, glazes)
    permit = conn.execute(
        "INSERT INTO loading_permits(code,study,slot,signed_by) VALUES (%s,%s,%s,%s) RETURNING *",
        (data.code,study,firing["code"],actor),
    ).fetchone()
    for p in proposals:
        conn.execute("INSERT INTO reserved_shelves(slot,shelf,ware,permit) VALUES (%s,%s,%s,%s)",
                     (firing["code"],p["shelf"],p["ware"],data.code))
    conn.execute("UPDATE placement_studies SET phase='permitted' WHERE code=%s", (study,))
    actual_weight.invalidate(conn, firing["code"])
    return permit


def load(conn, code):
    row = conn.execute("SELECT * FROM loading_permits WHERE code=%s", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Loading permit not signed")
    return row
