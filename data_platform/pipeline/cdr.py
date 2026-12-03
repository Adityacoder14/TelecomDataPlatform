"""
CDR FEED GENERATOR (synthetic)
==============================

A real operator receives Call Detail Records (CDRs) from the network: one row per
data session, call or SMS. The app has no such feed, so this module SIMULATES it:
one gzipped CSV per day lands in

    data/landing/cdr/cdr_YYYYMMDD.csv.gz

Columns: event_id, sim_number, event_type (DATA / VOICE / SMS), event_start,
         duration_sec, data_mb, cell_id, call_result (COMPLETED / DROPPED / FAILED)

The events are based on the SIM cards and plans extracted from the source for that
day (only Active SIMs produce traffic). Like a real feed, it is not perfectly clean -
on purpose, so the pipeline has to deal with it:

  * ~1.5% late-arriving events (timestamped the previous day)
  * ~0.1% duplicate rows (the same event_id sent twice)
  * ~0.15% malformed rows (bad timestamp, negative duration, unknown event type,
    missing SIM, non-numeric data volume) -> quarantined by ingestion
  * ~0.05% events from SIM numbers that do not exist  -> caught by dbt tests
  * ~1% lower-case event types                        -> normalised in staging
"""

import gzip
from datetime import date, datetime, timedelta

import duckdb
import numpy as np
import pandas as pd

from pipeline import config, demo_source, simulation

# Share of traffic per hour of the day (quiet at night, busy in the evening)
HOUR_WEIGHTS = np.array([1, .6, .4, .3, .3, .5, 1.2, 2.5, 3.5, 4, 4, 4.2,
                         4.5, 4.3, 4, 4, 4.3, 4.8, 5.5, 6, 6.2, 5.5, 4, 2.2])
HOUR_WEIGHTS = HOUR_WEIGHTS / HOUR_WEIGHTS.sum()

COLUMNS = ["event_id", "sim_number", "event_type", "event_start", "duration_sec", "data_mb", "cell_id", "call_result"]


def file_for(day: date):
    return config.LANDING_DIR / "cdr" / f"cdr_{day:%Y%m%d}.csv.gz"


def _active_sims(day: date) -> pd.DataFrame:
    """SIMs, plans and cities from the bronze snapshot extracted for this day."""

    snap = lambda t: (config.BRONZE_DIR / "oltp" / t / f"snapshot_date={day}" / "data.parquet").as_posix()

    con = duckdb.connect()
    try:
        return con.execute(f"""
            SELECT s.SIMID, s.SIMNumber, s.Status, s.ActivationDate, p.DataAllowanceGB, c.City
            FROM read_parquet('{snap("sim_cards")}') s
            JOIN read_parquet('{snap("plans")}') p ON p.PlanID = s.PlanID
            JOIN read_parquet('{snap("customers")}') c ON c.CustomerID = s.CustomerID
            WHERE s.Status = 'Active' AND s.ActivationDate <= DATE '{day}'
            ORDER BY s.SIMID
        """).df()
    finally:
        con.close()


def generate_day(day: date, overwrite: bool = False) -> dict:
    """Writes the CDR file for one day. Deterministic: the same day always gives the same file."""

    path = file_for(day)
    if path.exists() and not overwrite:
        return {"file": path.name, "rows": None, "skipped": True}

    sims = _active_sims(day)
    rng = np.random.default_rng(day.toordinal() * 7 + 11)
    known = demo_source.behaviour() if config.source_mode() == "demo" else {}

    n = len(sims)
    appetite = np.empty(n)
    home = []
    churn_factor = np.ones(n)

    for i, s in enumerate(sims.itertuples()):
        b = known.get(s.SIMID)
        appetite[i] = b["Appetite"] if b else simulation.appetite(s.SIMID)
        home.append(b["HomeCell"] if b else simulation.home_cell(s.City, s.SIMID))
        if b and b["ChurnAt"]:
            days_left = (date.fromisoformat(b["ChurnAt"]) - day).days
            if days_left < 21:                         # usage fades in the weeks before leaving
                churn_factor[i] = max(0.08, days_left / 21)

    weekend = 1.15 if day.weekday() >= 5 else 1.0
    factor = appetite * churn_factor * weekend * rng.lognormal(0, 0.25, n)

    daily_mb = sims["DataAllowanceGB"].to_numpy(float) * 1024 / 30 * factor
    n_data = rng.poisson(2 + 6 * np.minimum(factor, 1.3))
    n_voice = rng.poisson(0.4 + 4.5 * np.minimum(factor, 1.2))
    n_sms = rng.poisson(0.2 + 1.2 * factor)

    counts = n_data + n_voice + n_sms
    total = int(counts.sum())
    sim_idx = np.repeat(np.arange(n), counts)

    # Event type per row, in blocks per SIM: DATA..., VOICE..., SMS...
    types = np.concatenate([np.repeat(["DATA", "VOICE", "SMS"], [a, b, c]) for a, b, c in zip(n_data, n_voice, n_sms)]) \
        if n else np.array([], dtype=str)

    # Data volume: split each SIM's daily MB across its sessions
    is_data = types == "DATA"
    weights = rng.gamma(1.0, 1.0, total) * is_data
    weight_sum = np.bincount(sim_idx, weights=weights, minlength=n)
    data_mb = np.where(is_data, daily_mb[sim_idx] * weights / np.maximum(weight_sum[sim_idx], 1e-9), 0.0)

    duration = np.where(types == "VOICE", np.minimum(rng.lognormal(4.7, 0.9, total), 7200),
               np.where(is_data, rng.uniform(30, 3600, total), 0)).round().astype(int)

    # Mostly the home cell; sometimes another cell in the city, or another city
    all_cells = [c["cell_id"] for c in simulation.cell_towers()]
    city_cells = simulation.cells_by_city()
    where = rng.random(total)
    cells = []
    for i, w in zip(sim_idx, where):
        if w < 0.80:
            cells.append(home[i])
        elif w < 0.95:
            options = city_cells.get(sims.at[i, "City"], all_cells)
            cells.append(options[int((w - 0.80) / 0.15 * len(options)) % len(options)])
        else:
            cells.append(all_cells[int((w - 0.95) / 0.05 * len(all_cells)) % len(all_cells)])
    cells = np.array(cells, dtype=object)

    drop = np.array([simulation.cell_drop_rate(c) for c in cells]) if total else np.array([])
    u = rng.random(total)
    result = np.where(types == "VOICE",
                      np.where(u < drop, "DROPPED", np.where(u < drop + 0.008, "FAILED", "COMPLETED")),
             np.where(is_data, np.where(u < drop * 0.5, "DROPPED", "COMPLETED"),
                      np.where(u < 0.003, "FAILED", "COMPLETED")))

    seconds = rng.choice(24, total, p=HOUR_WEIGHTS) * 3600 + rng.integers(0, 3600, total)
    late = rng.random(total) < 0.015
    start_day = datetime.combine(day, datetime.min.time())
    starts = [start_day - timedelta(days=1) * bool(l) + timedelta(seconds=int(s)) for s, l in zip(seconds, late)]

    df = pd.DataFrame({
        "event_id": [f"{day:%Y%m%d}-{i:07d}" for i in range(total)],
        "sim_number": sims["SIMNumber"].to_numpy(object)[sim_idx] if n else [],
        "event_type": types,
        "event_start": [s.strftime("%Y-%m-%d %H:%M:%S") for s in starts],
        "duration_sec": duration.astype(str),
        "data_mb": np.round(data_mb, 3).astype(str),
        "cell_id": cells,
        "call_result": result,
    }, columns=COLUMNS).astype(str)

    df = _make_messy(df, rng)

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", newline="", encoding="utf-8") as f:
        df.to_csv(f, index=False)
    tmp.replace(path)

    return {"file": path.name, "rows": len(df), "skipped": False}


def _make_messy(df: pd.DataFrame, rng) -> pd.DataFrame:
    """Adds the kinds of problems real feeds have (see the module docstring)."""

    n = len(df)
    if n == 0:
        return df

    # How many rows get each problem: random, in proportion to the file size
    # (a small file is often perfectly clean, like a real feed)
    def pick(share):
        k = min(n, int(rng.binomial(n, share)))
        return rng.choice(n, k, replace=False)

    df.loc[pick(0.01), "event_type"] = df["event_type"].str.lower()

    for i, row in enumerate(pick(0.0015)):
        problem = i % 5
        if problem == 0:
            df.at[row, "event_start"] = "2026-13-45 99:00:00"
        elif problem == 1:
            df.at[row, "duration_sec"] = "-" + str(rng.integers(1, 500))
        elif problem == 2:
            df.at[row, "event_type"] = "MMS"
        elif problem == 3:
            df.at[row, "sim_number"] = ""
        else:
            df.at[row, "data_mb"] = "n/a"

    unknown = pick(0.0005)
    df.loc[unknown, "sim_number"] = [f"99{rng.integers(0, 10**8):08d}" for _ in range(len(unknown))]

    duplicates = df.iloc[pick(0.001)]
    df = pd.concat([df, duplicates], ignore_index=True)

    return df.iloc[rng.permutation(len(df))].reset_index(drop=True)
