"""Learn physically monotone shelf response from independent kiln history."""
from hashlib import sha256
import json

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from core.errors import DomainError

COLUMNS = ("setpoint_c", "soak_min", "load_g")


def history(conn, firing, shelf):
    return conn.execute(
        "SELECT ref,setpoint_c,soak_min,load_g,measured_c FROM shelf_heat_history WHERE kiln=%s AND shelf=%s "
        "ORDER BY ref LIMIT 200", (firing["kiln"], shelf),
    ).fetchall()


def calibrate(conn, firing, shelf):
    """Fit one shelf's monotone model and expose its calibrated input envelope."""
    rows = history(conn, firing, shelf)
    x = np.array([[item[k] for k in COLUMNS] for item in rows])
    if len(x) < 24 or min(len(set(x[:, i])) for i in range(3)) < 3:
        raise DomainError(409, "Each shelf needs representative monitored heat cycles")
    model = HistGradientBoostingRegressor(monotonic_cst=[1, 1, -1], min_samples_leaf=4,
                                          max_iter=120, random_state=102)
    model.fit(x, [r["measured_c"] for r in rows])
    digest = sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {
        "model": model,
        "digest": digest,
        "low": x.min(axis=0),
        "high": x.max(axis=0),
    }


def predict_many(cal, soak, mass, setpoints):
    """Estimate heat at each whole-degree setpoint for a fixed soak and actual load."""
    points = np.array([[float(s), float(soak), float(mass)] for s in setpoints])
    return [round(float(value), 3) for value in cal["model"].predict(points)]


def predict_one(cal, soak, mass, setpoint):
    point = np.array([[float(setpoint), float(soak), float(mass)]])
    return round(float(cal["model"].predict(point)[0]), 3)


def estimate(conn, firing, shelf, mass):
    cal = calibrate(conn, firing, shelf)
    point = np.array([[firing["setpoint_c"], firing["soak_min"], mass]])
    if np.any(point < cal["low"]) or np.any(point > cal["high"]):
        raise DomainError(409, "Proposed slot or shelf loading would extrapolate beyond calibration")
    return predict_one(cal, firing["soak_min"], mass, firing["setpoint_c"]), cal["digest"]
