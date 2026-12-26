from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .storage import Store


def load_universe(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as file:
        companies = json.load(file)
    if len(companies) < 10:
        raise ValueError("The configured universe must contain at least 10 symbols.")
    return companies


def install_synthetic_demo(store: Store, companies: list[dict[str, str]]) -> None:
    dates = pd.bdate_range(end=date.today(), periods=504)
    for company in companies:
        symbol = company["symbol"]
        if store.has_bars(symbol):
            continue
        seed = int(hashlib.sha256(symbol.encode("utf-8")).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        daily = rng.normal(0.00025, 0.014, len(dates))
        closes = 1000 * np.exp(np.cumsum(daily))
        opens = np.r_[closes[0], closes[:-1]] * (1 + rng.normal(0, 0.003, len(dates)))
        high = np.maximum(opens, closes) * (1 + rng.uniform(0.001, 0.012, len(dates)))
        low = np.minimum(opens, closes) * (1 - rng.uniform(0.001, 0.012, len(dates)))
        volume = rng.integers(100_000, 2_500_000, len(dates)).astype(float)
        frame = pd.DataFrame(
            {"Date": dates, "Open": opens, "High": high, "Low": low, "Close": closes, "Volume": volume}
        )
        store.save_bars(symbol, frame, "SYNTHETIC DEMO - not NSE market data")
