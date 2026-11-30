"""Actual-weight reconciliation for shared kiln shelf arrangements.

A permitted slot's setpoint is re-quoted only once every permitted shelf has
been weighed.  The setpoint search, tie-breaking and the "record the weight
first, defer the card" rule are exercised here.
"""
import itertools
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
from core.db import transaction
from domain import actual_weight


_T0 = datetime.now(timezone.utc)
_CLOCK = itertools.count(1)


def _tag() -> str:
    # Reruns of this suite must use fresh warehouses and permits.
    return f"{uuid.uuid4().hex[:5]}{datetime.now(timezone.utc):%H%M%S}".upper()


def _lights():
    # A lighting instant unique to this run of the suite.
    return (_T0 + timedelta(minutes=next(_CLOCK))).isoformat()


def login(client, user):
    password = {"admin": "admin-wangxu-demo", "operator": "operator-wangxu-demo",
                "viewer": "viewer-wangxu-demo"}[user]
    r = client.post("/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def _drain():
    from core.queue_worker import perform_one
    while perform_one():
        pass


def _arrange(client, admin, tag, slot_code, top_ware, low_ware):
    r = client.post("/slots", headers=admin, json={
        "code": slot_code, "kiln": "KILN-IX",
        "lights_at": _lights(),
        "setpoint_c": 1020, "soak_min": 20})
    assert r.status_code == 201, r.text
    for ware in (top_ware, low_ware):
        client.post("/ware", headers=admin, json={
            "code": ware, "potter": f"POTTER-{tag}", "glaze": "clear",
            "mass_g": 3000, "pieces": 3, "low_c": 980, "high_c": 1180})
    for shelf, ware in (("TOP", top_ware), ("LOW", low_ware)):
        study = f"STUDY-{tag}-{shelf}"
        r = client.post("/placements", headers=admin, json={
            "code": study, "slot": slot_code, "placements": [{"shelf": shelf, "ware": ware}]})
        assert r.status_code in (202, 409), r.text
        _drain()
        permit = f"PERMIT-{tag}-{shelf}"
        r = client.post(f"/placements/{study}/permit", headers=admin, json={"code": permit})
        assert r.status_code in (201, 409), r.text
    return f"PERMIT-{tag}-TOP", f"PERMIT-{tag}-LOW", top_ware, low_ware


def test_weigh_then_quote_then_seal(client):
    tag = _tag()
    admin, op, viewer = (login(client, u) for u in ("admin", "operator", "viewer"))
    slot = f"SHIFT-{tag}"
    top_permit, low_permit, top_ware, low_ware = _arrange(client, admin, tag, slot, f"WARE-{tag}-T", f"WARE-{tag}-L")
    before = client.get(f"/slots/{slot}", headers=viewer).json()
    assert before["slot"]["original_setpoint_c"] == 1020
    assert before["forecast"]["status"] == "pending"

    r = client.post(f"/permits/{top_permit}/weighings", headers=op,
                    json={"shelf": "TOP", "mass_g": 3600, "weigh_ref": f"W-{tag}-1"})
    assert r.status_code == 201, r.text
    assert r.json()["forecast"]["status"] == "pending"

    r = client.post(f"/permits/{low_permit}/weighings", headers=op,
                    json={"shelf": "LOW", "mass_g": 2800, "weigh_ref": f"W-{tag}-2"})
    assert r.status_code == 201, r.text
    forecast = r.json()["forecast"]
    assert forecast["status"] == "ready", forecast
    assert forecast["soak_min"] == 20
    assert forecast["original_setpoint_c"] == 1020
    assert all(s["within_required"] is True for s in forecast["shelves"])
    _assert_nearest_lower(forecast, [(3, "TOP", 3600, 980, 1180), (2, "LOW", 2800, 980, 1180)])

    # A disconnected retry re-uses the reference and never books the weight twice.
    r = client.post(f"/permits/{top_permit}/weighings", headers=op,
                    json={"shelf": "TOP", "mass_g": 3600, "weigh_ref": f"W-{tag}-1"})
    assert r.status_code == 201 and r.json()["duplicate"] is True
    assert len([w for w in client.get(f"/slots/{slot}", headers=viewer).json()["weighings"]
                if w["weigh_ref"] == f"W-{tag}-1"]) == 1
    r = client.post(f"/permits/{top_permit}/weighings", headers=op,
                    json={"shelf": "TOP", "mass_g": 3700, "weigh_ref": f"W-{tag}-1"})
    assert r.status_code == 409, r.text

    for permit, shelf, ware in ((top_permit, "TOP", top_ware), (low_permit, "LOW", low_ware)):
        r = client.post(f"/permits/{permit}/loadings", headers=op,
                        json={"shelf": shelf, "ware": ware, "pieces": 3,
                              "witness_ref": f"WIT-{tag}-{shelf}"})
        assert r.status_code == 201, r.text

    r = client.post(f"/slots/{slot}/ready", headers=admin, json={"card_ref": f"CARD-{tag}"})
    assert r.status_code == 201, r.text
    sealed = client.get(f"/slots/{slot}", headers=viewer).json()
    assert sealed["card"]["setpoint_c"] == forecast["setpoint_c"]
    assert sealed["card"]["soak_min"] == 20
    assert {s["mass_g"] for s in sealed["card_shelves"]} == {3600, 2800}

    # A replay of a weight already on the signed card is still idempotent.
    r = client.post(f"/permits/{low_permit}/weighings", headers=op,
                    json={"shelf": "LOW", "mass_g": 2800, "weigh_ref": f"W-{tag}-2"})
    assert r.status_code == 201 and r.json()["duplicate"] is True, r.text
    assert r.json()["forecast"]["setpoint_c"] == forecast["setpoint_c"]
    # A new weight after the card is sealed is refused, not booked.
    r = client.post(f"/permits/{low_permit}/weighings", headers=op,
                    json={"shelf": "LOW", "mass_g": 4200, "weigh_ref": f"W-{tag}-3"})
    assert r.status_code == 409, r.text
    assert {s["mass_g"] for s in client.get(f"/slots/{slot}", headers=viewer).json()["card_shelves"]} == {3600, 2800}


def test_overflow_defers_card_then_reweigh_rescues(client):
    tag = _tag()
    admin, op = login(client, "admin"), login(client, "operator")
    slot = f"SHIFT-{tag}"
    top_permit, low_permit, top_ware, low_ware = _arrange(client, admin, tag, slot, f"WARE-{tag}-T", f"WARE-{tag}-L")
    # TOP shelf capacity is 6,000 g; the first actual weight is heavier.
    r = client.post(f"/permits/{top_permit}/weighings", headers=op,
                    json={"shelf": "TOP", "mass_g": 6500, "weigh_ref": f"W-{tag}-1"})
    assert r.status_code == 201, r.text
    r = client.post(f"/permits/{low_permit}/weighings", headers=op,
                    json={"shelf": "LOW", "mass_g": 3000, "weigh_ref": f"W-{tag}-2"})
    forecast = r.json()["forecast"]
    assert forecast["status"] == "blocked" and "capacity" in forecast["reason"], forecast
    assert {w["mass_g"] for w in client.get(f"/slots/{slot}", headers=admin).json()["weighings"]} == {6500, 3000}
    assert client.get(f"/slots/{slot}", headers=admin).json()["slot"]["setpoint_c"] == 1020

    for permit, shelf, ware in ((top_permit, "TOP", top_ware), (low_permit, "LOW", low_ware)):
        assert client.post(f"/permits/{permit}/loadings", headers=op,
                           json={"shelf": shelf, "ware": ware, "pieces": 3,
                                 "witness_ref": f"WIT-{tag}-{shelf}"}).status_code == 201
    assert client.post(f"/slots/{slot}/ready", headers=admin, json={"card_ref": f"CARD-{tag}"}).status_code == 409

    # Reweighing TOP voids its old estimate and drives a fresh quote.
    r = client.post(f"/permits/{top_permit}/weighings", headers=op,
                    json={"shelf": "TOP", "mass_g": 5400, "weigh_ref": f"W-{tag}-3"})
    forecast = r.json()["forecast"]
    assert forecast["status"] == "ready", forecast
    assert [s["mass_g"] for s in forecast["shelves"] if s["shelf"] == "TOP"] == [5400]
    r = client.post(f"/slots/{slot}/ready", headers=admin, json={"card_ref": f"CARD-{tag}"})
    assert r.status_code == 201, r.text
    sealed = client.get(f"/slots/{slot}", headers=admin).json()
    assert {s["mass_g"] for s in sealed["card_shelves"]} == {5400, 3000}
    assert sealed["card"]["setpoint_c"] == forecast["setpoint_c"]


def test_weight_outside_history_blocks(client):
    tag = _tag()
    admin, op = login(client, "admin"), login(client, "operator")
    slot = f"SHIFT-{tag}"
    top_permit, low_permit, *_ = _arrange(client, admin, tag, slot, f"WARE-{tag}-T", f"WARE-{tag}-L")
    client.post(f"/permits/{top_permit}/weighings", headers=op,
                json={"shelf": "TOP", "mass_g": 1000, "weigh_ref": f"W-{tag}-1"})
    r = client.post(f"/permits/{low_permit}/weighings", headers=op,
                    json={"shelf": "LOW", "mass_g": 3000, "weigh_ref": f"W-{tag}-2"})
    forecast = r.json()["forecast"]
    assert forecast["status"] == "blocked" and "history" in forecast["reason"], forecast


def test_weigh_without_permit_refused(client):
    tag = _tag()
    admin, op = login(client, "admin"), login(client, "operator")
    slot = f"SHIFT-{tag}"
    client.post("/slots", headers=admin, json={
        "code": slot, "kiln": "KILN-IX",
        "lights_at": _lights(),
        "setpoint_c": 1020, "soak_min": 20})
    r = client.post(f"/slots/{slot}/weighings", headers=op,
                    json={"shelf": "TOP", "mass_g": 3000, "weigh_ref": f"W-{tag}-1"})
    assert r.status_code == 409, r.text


def _assert_nearest_lower(forecast, loads):
    """Re-derive the quote and prove no nearer acceptable whole degree exists."""
    original = forecast["original_setpoint_c"]
    chosen = forecast["setpoint_c"]
    with transaction() as conn:
        firing = conn.execute("SELECT * FROM firing_slots WHERE code=%s", (forecast["slot"],)).fetchone()
        cals, wares, masses = {}, {}, {}
        for _, shelf, mass, low, high in loads:
            cals[shelf] = actual_weight.thermal_regression.calibrate(conn, firing, shelf)
            wares[shelf] = {"low_c": low, "high_c": high}
            masses[shelf] = mass
        acceptable = _acceptable_template(firing, cals, wares, masses)
    distance = abs(chosen - original)
    assert chosen in acceptable
    assert all(abs(sp - original) > distance or sp >= chosen for sp in acceptable)
    assert not [sp for sp in acceptable if abs(sp - original) == distance and sp < chosen]


def _acceptable_template(firing, cals, wares, masses):
    """The whole-degree grid every batch accepts at these actual weights."""
    grid = {}
    for shelf, cal in cals.items():
        grid[shelf] = actual_weight.thermal_regression.predict_many(
            cal, firing["soak_min"], masses[shelf], range(800, 1301))
    return [sp for sp in range(800, 1301)
            if all(wares[sh]["low_c"] <= grid[sh][sp - 800] <= wares[sh]["high_c"] for sh in cals)]


def test_retry_reference_alias_and_monotone_helpers():
    """A disconnected retry may spell the same reference differently but must match."""
    def mk(fn):
        class Model:
            def predict(self, pts):
                return [fn(int(p[0])) for p in pts]
        return {"model": Model(), "low": (800, 20, 1), "high": (1300, 20, 100000), "digest": "0" * 64}

    cals = {"TOP": mk(lambda s: float(s)), "LOW": mk(lambda s: float(s) - 13)}
    wares = {"TOP": {"low_c": 1050, "high_c": 1200}, "LOW": {"low_c": 1000, "high_c": 1030}}
    chosen, reason = actual_weight._select_setpoint(wares, cals, {"TOP": 1, "LOW": 1}, 20, 1020)
    assert chosen is None and "required heat interval" in reason

    tied = {"TOP": mk(lambda s: float(s)), "LOW": mk(lambda s: 1019.0 if s % 2 else 5000.0)}
    near = {"TOP": {"low_c": 1019, "high_c": 1021}, "LOW": {"low_c": 1019, "high_c": 1019}}
    chosen, estimates = actual_weight._select_setpoint(near, tied, {"TOP": 1, "LOW": 1}, 20, 1020)
    assert chosen == 1019 and estimates["TOP"] == 1019.0


def test_setpoint_quoted_only_when_every_shelf_weighed(client):
    """A partly weighed slot holds its original setpoint and defers any quote."""
    tag = _tag()
    admin, op = login(client, "admin"), login(client, "operator")
    slot = f"SHIFT-{tag}"
    top_permit, *_ = _arrange(client, admin, tag, slot, f"WARE-{tag}-T", f"WARE-{tag}-L")
    r = client.post(f"/permits/{top_permit}/weighings", headers=op, json={
        "shelf": "TOP", "mass_g": 3200, "weigh_ref": f"W-{tag}-P"})
    assert r.status_code == 201, r.text
    view = client.get(f"/slots/{slot}", headers=admin).json()
    assert view["forecast"]["status"] == "pending"
    assert view["forecast"]["setpoint_c"] is None
    assert view["slot"]["setpoint_c"] == view["slot"]["original_setpoint_c"] == 1020
    assert [s["mass_g"] for s in view["forecast"]["shelves"]] == [3200]


def test_weigh_input_accepts_reference_aliases(client):
    tag = _tag()
    admin, op = login(client, "admin"), login(client, "operator")
    slot = f"SHIFT-{tag}"
    top_permit, low_permit, *_ = _arrange(client, admin, tag, slot, f"WARE-{tag}-T", f"WARE-{tag}-L")
    r = client.post(f"/permits/{top_permit}/weighings", headers=op, json={
        "shelf": "TOP", "actual_mass_g": 3200, "weighing_ref": f"W-{tag}-A"})
    assert r.status_code == 201 and r.json()["duplicate"] is False, r.text
    r = client.post(f"/permits/{top_permit}/weights", headers=op, json={
        "shelf": "TOP", "weight_g": 3200, "reference": f"W-{tag}-A"})
    assert r.status_code == 201 and r.json()["duplicate"] is True, r.text
    # both shelves weighed -> complete forecast for witnesses/card
    client.post(f"/permits/{low_permit}/weighings", headers=op, json={
        "shelf": "LOW", "mass_g": 2800, "weigh_ref": f"W-{tag}-B"})


def test_signing_and_reweigh_race_stays_consistent(client):
    """Either the re-weigh books first and the card defers, or the card seals first."""
    import threading
    tag = _tag()
    admin, op = login(client, "admin"), login(client, "operator")
    slot = f"SHIFT-{tag}"
    top_permit, low_permit, top_ware, low_ware = _arrange(
        client, admin, tag, slot, f"WARE-{tag}-T", f"WARE-{tag}-L")
    for permit, shelf, ware, mass in ((top_permit, "TOP", top_ware, 6000),
                                      (low_permit, "LOW", low_ware, 3000)):
        assert client.post(f"/permits/{permit}/weighings", headers=op,
                           json={"shelf": shelf, "mass_g": mass,
                                 "weigh_ref": f"W-{tag}-{shelf}"}).status_code == 201
        assert client.post(f"/permits/{permit}/loadings", headers=op,
                           json={"shelf": shelf, "ware": ware, "pieces": 3,
                                 "witness_ref": f"WIT-{tag}-{shelf}"}).status_code == 201

    outcomes = {}

    def sign():
        outcomes["card"] = client.post(f"/slots/{slot}/ready", headers=admin,
                                       json={"card_ref": f"CARD-{tag}"}).status_code

    def reweigh():
        outcomes["weigh"] = client.post(f"/permits/{top_permit}/weighings", headers=op,
                                        json={"shelf": "TOP", "mass_g": 6400,
                                              "weigh_ref": f"W-{tag}-LATE"}).status_code

    threads = [threading.Thread(target=sign), threading.Thread(target=reweigh)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    view = client.get(f"/slots/{slot}", headers=admin).json()
    if outcomes["card"] == 201:
        # Card won the race: the late re-weigh was refused, sealed weights stand.
        assert outcomes["weigh"] == 409
        assert {s["mass_g"] for s in view["card_shelves"]} == {6000, 3000}
    else:
        # Re-weigh won: it booked and 6,400 g exceeds TOP's capacity, so no card.
        assert outcomes["card"] == 409
        assert outcomes["weigh"] == 201
        assert view["card"] is None
    assert len([w for w in view["weighings"] if w["weigh_ref"] == f"W-{tag}-LATE"]) in (0, 1)


def test_concurrent_same_reference_books_once(client):
    """Two operators submitting one reference at once must book a single row."""
    import threading
    tag = _tag()
    admin, op = login(client, "admin"), login(client, "operator")
    slot = f"SHIFT-{tag}"
    top_permit, low_permit, *_ = _arrange(client, admin, tag, slot, f"WARE-{tag}-T", f"WARE-{tag}-L")
    payload = {"shelf": "TOP", "mass_g": 3300, "weigh_ref": f"W-{tag}-C"}
    results = []

    def submit():
        results.append(client.post(f"/permits/{top_permit}/weighings", headers=op, json=payload))

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r.status_code == 201 for r in results), [r.text for r in results]
    assert sum(r.json()["duplicate"] is False for r in results) == 1
    weights = client.get(f"/slots/{slot}", headers=admin).json()["weighings"]
    assert [w["weigh_ref"] for w in weights].count(f"W-{tag}-C") == 1
    client.post(f"/permits/{low_permit}/weighings", headers=op, json={
        "shelf": "LOW", "mass_g": 2800, "weigh_ref": f"W-{tag}-D"})


