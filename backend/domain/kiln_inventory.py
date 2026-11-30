"""Kiln shifts and physical consignment constraints."""
from datetime import datetime
from typing import Annotated, Literal
from pydantic import BaseModel, Field, StringConstraints
from core.errors import DomainError

Code = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{2,35}$")]
Glaze = Literal["salt", "clear", "copper"]


class Consignment(BaseModel):
    code: Code
    potter: Code
    glaze: Glaze
    mass_g: int = Field(ge=100, le=25_000, strict=True)
    pieces: int = Field(ge=1, le=200, strict=True)
    low_c: int = Field(ge=750, le=1299, strict=True)
    high_c: int = Field(ge=751, le=1300, strict=True)


class SlotInput(BaseModel):
    code: Code
    kiln: Code
    lights_at: datetime
    setpoint_c: int = Field(ge=800, le=1300, strict=True)
    soak_min: int = Field(ge=5, le=90, strict=True)


def ware(conn, key):
    row = conn.execute("SELECT * FROM consignments WHERE code=%s", (key,)).fetchone()
    if row is None:
        raise DomainError(404, "Ware consignment does not exist")
    return row


def register_ware(conn, data):
    if data.high_c <= data.low_c:
        raise DomainError(422, "Specify a nonempty allowed heat interval")
    return conn.execute(
        "INSERT INTO consignments(code,potter,glaze,mass_g,pieces,low_c,high_c) "
        "VALUES (%(code)s,%(potter)s,%(glaze)s,%(mass_g)s,%(pieces)s,%(low_c)s,%(high_c)s) RETURNING *",
        data.model_dump(),
    ).fetchone()


def reserve_time(conn, data):
    if data.lights_at.tzinfo is None:
        raise DomainError(422, "Firing slot requires an explicit time offset")
    return conn.execute(
        "INSERT INTO firing_slots(code,kiln,lights_at,setpoint_c,soak_min,original_setpoint_c) "
        "VALUES (%(code)s,%(kiln)s,%(lights_at)s,%(setpoint_c)s,%(soak_min)s,%(setpoint_c)s) RETURNING *",
        data.model_dump(),
    ).fetchone()


def slot(conn, key, *, change=False):
    row = conn.execute("SELECT * FROM firing_slots WHERE code=%s" + (" FOR UPDATE" if change else " FOR SHARE"),
                       (key,)).fetchone()
    if row is None:
        raise DomainError(404, "Firing slot not reserved")
    if change and row["ready"]:
        raise DomainError(409, "Firing slot has a signed handoff card")
    return row


def require_compatible(conn, glazes):
    prohibitions = conn.execute("SELECT * FROM incompatible_glazes").fetchall()
    if any(pair["first_glaze"] in glazes and pair["second_glaze"] in glazes for pair in prohibitions):
        raise DomainError(409, "These glaze families cannot coexist in one kiln slot")
