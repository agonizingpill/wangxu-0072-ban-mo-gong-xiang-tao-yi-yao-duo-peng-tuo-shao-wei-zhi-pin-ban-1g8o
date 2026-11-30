"""Run shelf-specific monotonic thermal fitting."""
from core.errors import DomainError
from domain.firing_plan import score


def run(conn, kind, payload):
    if kind == "forecast_shelf_heat":
        return score(conn, payload["code"])
    raise DomainError(422, "Unknown kiln position task")
