"""
Shared, deterministic helpers for the SYNTHETIC data (demo source and CDR feed).

Everything here is simulated. The same input always gives the same output, so a
run can be reproduced exactly (useful for tests, CI and debugging).
"""

import csv
import hashlib
from functools import lru_cache

from pipeline import config


def unit(*parts) -> float:
    """A stable pseudo-random number in [0, 1) from any values (same input -> same number)."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


@lru_cache(maxsize=1)
def cell_towers() -> list[dict]:
    with open(config.CELL_TOWERS_CSV, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@lru_cache(maxsize=1)
def cells_by_city() -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for cell in cell_towers():
        result.setdefault(cell["city"], []).append(cell["cell_id"])
    return result


def cities() -> list[str]:
    return list(cells_by_city())


def cell_drop_rate(cell_id: str) -> float:
    """
    Hidden "true" call-drop rate of a cell. About 1 in 6 cells is a problem
    cell (4-7% drops); the rest drop 0.5-1.5% of calls. The warehouse never
    sees this number - analysts have to discover it from the events.
    """
    u = unit("cell-quality", cell_id)
    if u < 0.16:
        return 0.04 + 0.03 * unit("bad-cell", cell_id)
    return 0.005 + 0.01 * unit("good-cell", cell_id)


def home_cell(city: str, key) -> str:
    """The cell a SIM mostly uses: one in the customer's city (any city if unknown)."""
    cells = cells_by_city().get(city) or [c["cell_id"] for c in cell_towers()]
    return cells[int(unit("home-cell", key) * len(cells))]


def appetite(key) -> float:
    """Share of the plan's data a SIM normally uses (about 0.1 - 1.2)."""
    u = unit("appetite", key)
    if u < 0.12:
        return 0.08 + 0.12 * unit("light", key)        # light users (may feel the plan is too big)
    return 0.35 + 0.85 * unit("normal", key)
