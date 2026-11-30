"""Evaluate a multi-studio shelf arrangement and freeze its heat estimates."""
from pydantic import BaseModel, Field
from core.errors import DomainError
from core.jobs import enqueue
from domain import kiln_inventory as kilns, thermal_regression


class Placement(BaseModel):
    shelf: kilns.Code
    ware: kilns.Code


class StudyInput(BaseModel):
    code: kilns.Code
    slot: kilns.Code
    placements: list[Placement] = Field(min_length=1, max_length=12)


def find(conn, code, *, change=False):
    row = conn.execute("SELECT * FROM placement_studies WHERE code=%s" + (" FOR UPDATE" if change else " FOR SHARE"),
                       (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Shelf study not registered")
    return row


def report(conn, code):
    return conn.execute("SELECT * FROM proposed_shelves WHERE study=%s ORDER BY shelf", (code,)).fetchall()


def propose(conn, data):
    firing = kilns.slot(conn, data.slot)
    if firing["ready"]:
        raise DomainError(409, "Firing slot has a signed handoff card")
    limits = {r["shelf"]: r["max_load_g"] for r in conn.execute(
        "SELECT shelf,max_load_g FROM kiln_shelves WHERE kiln=%s", (firing["kiln"],),
    )}
    if len(set(p.shelf for p in data.placements)) != len(data.placements) or len(set(p.ware for p in data.placements)) != len(data.placements):
        raise DomainError(409, "Reserve one consignment per physical shelf and place each consignment once")
    glazes = set()
    for p in data.placements:
        item = kilns.ware(conn, p.ware)
        if p.shelf not in limits or item["mass_g"] > limits[p.shelf]:
            raise DomainError(409, "Ware exceeds a registered shelf capacity or the shelf is absent from this kiln")
        glazes.add(item["glaze"])
    kilns.require_compatible(conn, glazes)
    plan = conn.execute("INSERT INTO placement_studies(code,slot) VALUES (%s,%s) RETURNING *",
                        (data.code, data.slot)).fetchone()
    for p in data.placements:
        conn.execute("INSERT INTO proposed_shelves(study,shelf,ware) VALUES (%s,%s,%s)", (data.code,p.shelf,p.ware))
    return {"plan": plan, "job": enqueue(conn, "forecast_shelf_heat", {"code": data.code})}


def score(conn, code):
    plan = find(conn, code, change=True)
    firing = kilns.slot(conn, plan["slot"])
    for p in report(conn, code):
        item = kilns.ware(conn, p["ware"])
        prediction, digest = thermal_regression.estimate(conn, firing, p["shelf"], item["mass_g"])
        conn.execute(
            "UPDATE proposed_shelves SET estimated_c=%s,training_digest=%s,within_envelope=%s "
            "WHERE study=%s AND shelf=%s",
            (prediction,digest,item["low_c"]<=prediction<=item["high_c"],code,p["shelf"]),
        )
    conn.execute("UPDATE placement_studies SET phase='scored' WHERE code=%s", (code,))
    return {"placements": report(conn, code)}
