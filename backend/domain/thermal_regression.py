"""Learn physically monotone shelf response from independent kiln history."""
from hashlib import sha256
import json

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from core.errors import DomainError

COLUMNS = ("setpoint_c", "soak_min", "load_g")


def estimate(conn, firing, shelf, mass):
    history = conn.execute(
        "SELECT ref,setpoint_c,soak_min,load_g,measured_c FROM shelf_heat_history WHERE kiln=%s AND shelf=%s "
        "ORDER BY ref LIMIT 200", (firing["kiln"], shelf),
    ).fetchall()
    x = np.array([[item[k] for k in COLUMNS] for item in history])
    if len(x) < 24 or min(len(set(x[:, i])) for i in range(3)) < 3:
        raise DomainError(409, "Each shelf needs representative monitored heat cycles")
    point = np.array([[firing["setpoint_c"], firing["soak_min"], mass]])
    if np.any(point < x.min(axis=0)) or np.any(point > x.max(axis=0)):
        raise DomainError(409, "Proposed slot or shelf loading would extrapolate beyond calibration")
    model = HistGradientBoostingRegressor(monotonic_cst=[1, 1, -1], min_samples_leaf=4,
                                          max_iter=120, random_state=102)
    model.fit(x, [r["measured_c"] for r in history])
    digest = sha256(json.dumps(history, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return round(float(model.predict(point)[0]), 3), digest
