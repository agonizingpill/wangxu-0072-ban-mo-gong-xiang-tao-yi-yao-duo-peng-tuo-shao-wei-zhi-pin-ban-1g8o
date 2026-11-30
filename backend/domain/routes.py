"""Shared kiln position studies, reservations, and physical loading."""
from fastapi import APIRouter, Depends
from core.access import allow
from core.db import transaction
from domain import firing_plan, kiln_inventory as kilns, loading_desk, permit_book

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
        return {"slot": row, "shelves": loading_desk.ledger(conn,code), "card": card}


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
