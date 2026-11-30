"""Shared kiln position studies, reservations, and physical loading."""
from fastapi import APIRouter, Depends
from core.access import allow
from core.db import transaction
from domain import actual_weight, firing_plan, kiln_inventory as kilns, loading_desk, permit_book

router = APIRouter(tags=["Community kiln scheduling"])


@router.post("/ware", status_code=201)
def put_ware(data: kilns.Consignment, _user=Depends(allow("admin","operator"))):
    with transaction() as conn:
        return kilns.register_ware(conn,data)


@router.post("/slots", status_code=201)
def create_slot(data: kilns.SlotInput, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return kilns.reserve_time(conn,data)


@router.get("/slots/{code}")
def slot(code: kilns.Code, _user=Depends(allow())):
    with transaction() as conn:
        row = kilns.slot(conn,code)
        card = conn.execute("SELECT * FROM firing_cards WHERE slot=%s", (code,)).fetchone()
        card_shelves = conn.execute("SELECT * FROM card_shelves WHERE slot=%s ORDER BY shelf", (code,)).fetchall()
        weighings = conn.execute(
            "SELECT shelf,mass_g,weigh_ref,recorded_by,recorded_at FROM shelf_weighings "
            "WHERE slot=%s ORDER BY shelf, id", (code,),
        ).fetchall()
        return {
            "slot": row,
            "shelves": loading_desk.ledger(conn,code),
            "card": card,
            "card_shelves": card_shelves,
            "weighings": weighings,
            "forecast": actual_weight.forecast(conn, code),
        }


@router.post("/slots/{code}/weighings", status_code=201)
@router.post("/slots/{code}/weights", status_code=201, include_in_schema=False)
def weigh(code: kilns.Code, data: actual_weight.WeighInput, user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return actual_weight.weigh(conn, code, data, user["username"])


@router.post("/permits/{code}/weighings", status_code=201)
@router.post("/permits/{code}/weights", status_code=201, include_in_schema=False)
def weigh_on_permit(code: kilns.Code, data: actual_weight.WeighInput, user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        permit = permit_book.load(conn, code)
        return actual_weight.weigh(conn, permit["slot"], data, user["username"], permit_code=code)


@router.post("/placements", status_code=202)
def propose(data: firing_plan.StudyInput, _user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        return firing_plan.propose(conn,data)


@router.get("/placements/{code}")
def details(code: kilns.Code, _user=Depends(allow())):
    with transaction() as conn:
        return {"plan": firing_plan.find(conn,code), "placements": firing_plan.report(conn,code)}


@router.post("/placements/{code}/permit", status_code=201)
def permit(code: kilns.Code, data: permit_book.PermitInput, user=Depends(allow("admin"))):
    with transaction() as conn:
        return permit_book.issue(conn,code,data,user["username"])


@router.post("/permits/{code}/loadings", status_code=201)
def witness(code: kilns.Code, data: loading_desk.LoadWitness, user=Depends(allow("operator"))):
    with transaction() as conn:
        return loading_desk.observe(conn,code,data,user["username"])


@router.post("/slots/{code}/ready", status_code=201)
def ready(code: kilns.Code, data: loading_desk.FireCard, user=Depends(allow("admin"))):
    with transaction() as conn:
        return loading_desk.acknowledge(conn,code,data,user["username"])
