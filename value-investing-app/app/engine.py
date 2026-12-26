from __future__ import annotations

from dataclasses import dataclass
from math import exp, sqrt
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd


DISCONTINUITY_THRESHOLD = 0.20
PRICE_FACTOR_WEIGHTS = {"trend": 35.0, "volume": 15.0, "risk": 15.0}
FULL_MOMENTUM_COVERAGE = sum(PRICE_FACTOR_WEIGHTS.values())
MISSING_PRINCIPLE_DATA = {
    "Value": ["Financial statements", "Cash flow", "Valuation history"],
    "Momentum": ["Earnings revisions", "Catalyst evidence"],
    "Growth": ["Revenue and EPS history", "Management guidance"],
    "Quality": ["Cash conversion", "Balance sheet", "Governance and moat evidence"],
    "GARP": ["Forward growth estimates", "Valuation and earnings history"],
    "Dividend / Income": ["Dividend history", "Payout and free-cash-flow coverage"],
    "Contrarian": ["Fundamental recovery evidence", "Solvency", "Catalyst and governance evidence"],
}


@dataclass(frozen=True)
class Analysis:
    metrics: dict[str, float | int | str | None]
    score: float | None
    rating: float | None
    available_weight: float
    data_coverage: float
    confidence: str
    band_low: float | None
    band_high: float | None
    flags: tuple[str, ...]


def _safe_float(value: object) -> float | None:
    if value is None or pd.isna(value):
        return None
    result = float(value)
    return result if np.isfinite(result) else None


def prepare_bars(frame: pd.DataFrame) -> pd.DataFrame:
    required = {"Date", "Open", "High", "Low", "Close", "Volume"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(f"CSV is missing required columns: {', '.join(sorted(missing))}")

    bars = frame.copy()
    bars["Date"] = pd.to_datetime(bars["Date"], errors="coerce")
    for column in ("Open", "High", "Low", "Close", "Volume"):
        bars[column] = pd.to_numeric(bars[column], errors="coerce")
    bars = bars.dropna(subset=["Date", "Open", "High", "Low", "Close", "Volume"])
    bars = bars[bars[["Open", "High", "Low", "Close", "Volume"]].gt(0).all(axis=1)]
    bars = bars.sort_values("Date").drop_duplicates("Date", keep="last").reset_index(drop=True)
    if bars.empty:
        raise ValueError("No valid daily OHLCV rows were found.")
    if (bars["High"] < bars["Low"]).any():
        raise ValueError("CSV contains rows where High is below Low.")
    return bars


def analyze_bars(frame: pd.DataFrame, benchmark: pd.DataFrame | None = None) -> Analysis:
    bars = prepare_bars(frame)
    close = bars["Close"]
    volume = bars["Volume"]
    returns = np.log(close / close.shift(1))
    discontinuities = returns.abs() > DISCONTINUITY_THRESHOLD
    flags = tuple(
        f"Possible corporate-action discontinuity on {bars.loc[index, 'Date']:%Y-%m-%d}: "
        f"{(close.iloc[index] / close.iloc[index - 1] - 1) * 100:.1f}% close change. "
        "Review adjusted-price data before relying on trend or drawdown."
        for index in np.flatnonzero(discontinuities.to_numpy())
    )
    clean_returns = returns.mask(discontinuities)
    sma50 = close.rolling(50, min_periods=50).mean()
    sma200 = close.rolling(200, min_periods=200).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    relative_strength = gain / loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + relative_strength)
    rsi = rsi.mask((loss == 0) & (gain > 0), 100).mask((gain == 0) & (loss > 0), 0)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    macd_signal = macd.ewm(span=9, adjust=False).mean()

    previous_close = close.shift(1)
    true_range = pd.concat(
        [(bars["High"] - bars["Low"]), (bars["High"] - previous_close).abs(),
         (bars["Low"] - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    atr14 = true_range.rolling(14, min_periods=14).mean()
    vol20 = clean_returns.rolling(20, min_periods=15).std(ddof=1) * sqrt(252)
    vol60 = clean_returns.rolling(60, min_periods=40).std(ddof=1) * sqrt(252)
    last_252 = close.tail(252)
    high_52w = _safe_float(last_252.max())
    low_52w = _safe_float(last_252.min())
    latest = _safe_float(close.iloc[-1])
    drawdown_path = (close / close.cummax()) - 1
    max_drawdown = _safe_float(drawdown_path.tail(252).min() * 100)
    volume20 = _safe_float(volume.tail(20).mean())
    volume60 = _safe_float(volume.tail(60).mean())
    obv = (np.sign(close.diff()).fillna(0) * volume).cumsum()
    obv_slope = _safe_float(obv.diff(20).iloc[-1])
    beta = None
    if benchmark is not None:
        index_bars = prepare_bars(benchmark)
        stock_returns = pd.Series(clean_returns.to_numpy(), index=bars["Date"], name="stock")
        index_returns = pd.Series(
            np.log(index_bars["Close"] / index_bars["Close"].shift(1)).to_numpy(),
            index=index_bars["Date"],
            name="index",
        )
        aligned = pd.concat([stock_returns, index_returns], axis=1).dropna()
        if len(aligned) >= 60 and aligned["index"].var() > 0:
            beta = _safe_float(aligned["stock"].cov(aligned["index"]) / aligned["index"].var())

    recent_discontinuity = bool(discontinuities.tail(200).any())
    trend_score = None
    if not recent_discontinuity and latest is not None and _safe_float(sma50.iloc[-1]) and _safe_float(sma200.iloc[-1]):
        trend_score = (
            40 * (latest > sma50.iloc[-1])
            + 40 * (latest > sma200.iloc[-1])
            + 20 * (sma50.iloc[-1] > sma200.iloc[-1])
        )
    volume_ratio = volume20 / volume60 if volume20 is not None and volume60 else None
    volume_score = None if volume_ratio is None else float(np.clip(volume_ratio / 1.5, 0, 1) * 100)
    latest_vol = _safe_float(vol60.iloc[-1])
    latest_drawdown = _safe_float(drawdown_path.iloc[-1] * 100)
    risk_score = None
    if latest_vol is not None and latest_drawdown is not None:
        vol_component = np.clip(1 - latest_vol / 1.0, 0, 1)
        drawdown_component = np.clip(1 - abs(latest_drawdown) / 50, 0, 1)
        risk_score = float((vol_component * 0.6 + drawdown_component * 0.4) * 100)

    factor_scores = {"trend": trend_score, "volume": volume_score, "risk": risk_score}
    available = [(name, value) for name, value in factor_scores.items() if value is not None]
    available_weight = sum(PRICE_FACTOR_WEIGHTS[name] for name, _ in available)
    score = (
        sum(float(value) * PRICE_FACTOR_WEIGHTS[name] for name, value in available) / available_weight
        if available_weight
        else None
    )
    data_coverage = available_weight / FULL_MOMENTUM_COVERAGE if FULL_MOMENTUM_COVERAGE else 0
    band_low = band_high = None
    if latest is not None and latest_vol is not None:
        dispersion = 1.28 * latest_vol * sqrt(1)
        band_low, band_high = latest * exp(-dispersion), latest * exp(dispersion)

    def pct_from(value: float | None, reference: float | None) -> float | None:
        return None if value is None or not reference else (value / reference - 1) * 100

    metrics: dict[str, float | int | str | None] = {
        "as_of": bars["Date"].iloc[-1].strftime("%Y-%m-%d"),
        "observations": len(bars),
        "close": latest,
        "sma50": _safe_float(sma50.iloc[-1]),
        "sma200": _safe_float(sma200.iloc[-1]),
        "price_vs_sma50_pct": pct_from(latest, _safe_float(sma50.iloc[-1])),
        "price_vs_sma200_pct": pct_from(latest, _safe_float(sma200.iloc[-1])),
        "rsi14": _safe_float(rsi.iloc[-1]),
        "macd": _safe_float(macd.iloc[-1]),
        "macd_signal": _safe_float(macd_signal.iloc[-1]),
        "volume20": volume20,
        "volume_ratio": volume_ratio,
        "obv_slope20": obv_slope,
        "atr14": _safe_float(atr14.iloc[-1]),
        "volatility20_pct": _safe_float(vol20.iloc[-1] * 100),
        "volatility60_pct": None if latest_vol is None else latest_vol * 100,
        "beta": beta,
        "high52w": high_52w,
        "low52w": low_52w,
        "position52w_pct": (
            None if latest is None or high_52w is None or low_52w == high_52w
            else (latest - low_52w) / (high_52w - low_52w) * 100
        ),
        "drawdown_pct": latest_drawdown,
        "max_drawdown252_pct": max_drawdown,
        "trend_factor": trend_score,
        "volume_factor": volume_score,
        "risk_factor": risk_score,
        "factor_weights": PRICE_FACTOR_WEIGHTS.copy(),
    }
    return Analysis(
        metrics=metrics,
        score=score,
        rating=None if score is None else round(float(np.clip(score / 10, 1, 10)), 1),
        available_weight=available_weight,
        data_coverage=data_coverage,
        confidence="Low",
        band_low=band_low,
        band_high=band_high,
        flags=flags,
    )


def analyze_close_history(frame: pd.DataFrame) -> Analysis:
    if not {"Date", "Close"}.issubset(frame.columns):
        raise ValueError("Close-only history requires Date and Close columns.")
    closes = frame[["Date", "Close"]].copy()
    closes["Date"] = pd.to_datetime(closes["Date"], errors="coerce")
    closes["Close"] = pd.to_numeric(closes["Close"], errors="coerce")
    closes = closes.dropna(subset=["Date", "Close"])
    closes = closes[closes["Close"] > 0]
    closes = closes.sort_values("Date").drop_duplicates("Date", keep="last").reset_index(drop=True)
    if closes.empty:
        raise ValueError("No valid daily closing prices were found.")

    close = closes["Close"]
    returns = np.log(close / close.shift(1))
    discontinuities = returns.abs() > DISCONTINUITY_THRESHOLD
    flags = tuple(
        f"Possible corporate-action discontinuity on {closes.loc[index, 'Date']:%Y-%m-%d}: "
        f"{(close.iloc[index] / close.iloc[index - 1] - 1) * 100:.1f}% close change. "
        "Review adjusted-price data before relying on trend or drawdown."
        for index in np.flatnonzero(discontinuities.to_numpy())
    )
    clean_returns = returns.mask(discontinuities)
    sma50 = close.rolling(50, min_periods=50).mean()
    sma200 = close.rolling(200, min_periods=200).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    relative_strength = gain / loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + relative_strength)
    rsi = rsi.mask((loss == 0) & (gain > 0), 100).mask((gain == 0) & (loss > 0), 0)

    latest = _safe_float(close.iloc[-1])
    latest_sma50 = _safe_float(sma50.iloc[-1])
    latest_sma200 = _safe_float(sma200.iloc[-1])
    recent_discontinuity = bool(discontinuities.tail(200).any())
    trend_score = None
    if (
        not recent_discontinuity
        and latest is not None
        and latest_sma50 is not None
        and latest_sma200 is not None
    ):
        trend_score = (
            40 * (latest > latest_sma50)
            + 40 * (latest > latest_sma200)
            + 20 * (latest_sma50 > latest_sma200)
        )

    volatility20 = clean_returns.rolling(20, min_periods=15).std(ddof=1) * sqrt(252)
    volatility60 = clean_returns.rolling(60, min_periods=40).std(ddof=1) * sqrt(252)
    drawdown_path = (close / close.cummax()) - 1
    latest_volatility = _safe_float(volatility60.iloc[-1])
    latest_drawdown = _safe_float(drawdown_path.iloc[-1] * 100)
    risk_score = None
    if latest_volatility is not None and latest_drawdown is not None:
        volatility_component = np.clip(1 - latest_volatility, 0, 1)
        drawdown_component = np.clip(1 - abs(latest_drawdown) / 50, 0, 1)
        risk_score = float((volatility_component * 0.6 + drawdown_component * 0.4) * 100)

    factor_scores = {"trend": trend_score, "volume": None, "risk": risk_score}
    available = [
        (name, value) for name, value in factor_scores.items() if value is not None
    ]
    available_weight = sum(PRICE_FACTOR_WEIGHTS[name] for name, _ in available)
    score = (
        sum(float(value) * PRICE_FACTOR_WEIGHTS[name] for name, value in available)
        / available_weight
        if available_weight else None
    )
    high52 = _safe_float(close.tail(252).max())
    low52 = _safe_float(close.tail(252).min())
    latest_close = latest
    band_low = band_high = None
    if latest_close is not None and latest_volatility is not None:
        dispersion = 1.28 * latest_volatility
        band_low = latest_close * exp(-dispersion)
        band_high = latest_close * exp(dispersion)

    def pct_from(value: float | None, reference: float | None) -> float | None:
        return None if value is None or not reference else (value / reference - 1) * 100

    metrics: dict[str, float | int | str | None] = {
        "as_of": closes["Date"].iloc[-1].strftime("%Y-%m-%d"),
        "observations": len(closes),
        "close": latest_close,
        "sma50": latest_sma50,
        "sma200": latest_sma200,
        "price_vs_sma50_pct": pct_from(latest_close, latest_sma50),
        "price_vs_sma200_pct": pct_from(latest_close, latest_sma200),
        "rsi14": _safe_float(rsi.iloc[-1]),
        "macd": None,
        "macd_signal": None,
        "volume20": None,
        "volume_ratio": None,
        "obv_slope20": None,
        "atr14": None,
        "volatility20_pct": _safe_float(volatility20.iloc[-1] * 100),
        "volatility60_pct": None if latest_volatility is None else latest_volatility * 100,
        "beta": None,
        "high52w": high52,
        "low52w": low52,
        "position52w_pct": (
            None if latest_close is None or high52 is None or low52 == high52
            else (latest_close - low52) / (high52 - low52) * 100
        ),
        "drawdown_pct": latest_drawdown,
        "max_drawdown252_pct": _safe_float(drawdown_path.tail(252).min() * 100),
        "trend_factor": trend_score,
        "volume_factor": None,
        "risk_factor": risk_score,
        "factor_weights": PRICE_FACTOR_WEIGHTS.copy(),
    }
    return Analysis(
        metrics=metrics,
        score=score,
        rating=None if score is None else round(float(np.clip(score / 10, 1, 10)), 1),
        available_weight=available_weight,
        data_coverage=available_weight / FULL_MOMENTUM_COVERAGE,
        confidence="Low",
        band_low=band_low,
        band_high=band_high,
        flags=flags,
    )


def score_label(score: float | None) -> str:
    if score is None:
        return "Not scoreable"
    if score >= 75:
        return "Strong price-only evidence"
    if score >= 55:
        return "Moderate price-only evidence"
    return "Weak price-only evidence"


def _interpolate_score(value: float | None, points: list[tuple[float, float]]) -> float | None:
    if value is None or not np.isfinite(value):
        return None
    ordered = sorted(points)
    if value <= ordered[0][0]:
        return ordered[0][1]
    if value >= ordered[-1][0]:
        return ordered[-1][1]
    for (left_x, left_y), (right_x, right_y) in zip(ordered, ordered[1:]):
        if left_x <= value <= right_x:
            portion = (value - left_x) / (right_x - left_x)
            return left_y + portion * (right_y - left_y)
    return None


def _metric_score(value: object, points: list[tuple[float, float]]) -> float | None:
    numeric = _safe_float(value)
    return _interpolate_score(numeric, points)


def _three_year_cagr(values: list[float | None]) -> float | None:
    if len(values) < 16 or any(value is None for value in values[-16:]):
        return None
    old = sum(float(value) for value in values[-16:-12])
    latest = sum(float(value) for value in values[-4:])
    if old <= 0 or latest <= 0:
        return None
    return ((latest / old) ** (1 / 3) - 1) * 100


def _annual_three_year_cagr(values: list[float | None]) -> float | None:
    if len(values) < 4 or any(value is None for value in values[-4:]):
        return None
    old, latest = float(values[-4]), float(values[-1])
    if old <= 0 or latest <= 0:
        return None
    return ((latest / old) ** (1 / 3) - 1) * 100


def _dividend_events(snapshot: dict) -> list[tuple[date, float]]:
    events: list[tuple[date, float]] = []
    for action in snapshot.get("corporate_actions", []):
        if not isinstance(action, dict):
            continue
        purpose = str(action.get("purpose") or action.get("subject") or "")
        if "dividend" not in purpose.casefold():
            continue
        event_date = None
        for key in ("exDate", "ex_date", "date", "recordDate"):
            raw_date = action.get(key)
            if raw_date:
                event_date = pd.to_datetime(raw_date, errors="coerce")
                if not pd.isna(event_date):
                    event_date = event_date.date()
                    break
        amount = _safe_float(
            action.get("dividendPerShare")
            or action.get("dividend_per_share")
            or action.get("amountPerShare")
        )
        if amount is None:
            match = re.search(r"\bRs\.?\s*([0-9]+(?:\.[0-9]+)?)", purpose, re.IGNORECASE)
            amount = float(match.group(1)) if match else None
        if event_date and amount is not None and amount > 0:
            events.append((event_date, amount))
    return sorted(events)


def _pledge_percent(snapshot: dict) -> float | None:
    direct_value = _safe_float(snapshot.get("promoter_pledge_pct"))
    if direct_value is not None and 0 <= direct_value <= 100:
        return direct_value
    rows = snapshot.get("shareholding", [])
    for row in reversed(rows if isinstance(rows, list) else []):
        if not isinstance(row, dict):
            continue
        for key, raw_value in row.items():
            normalized = str(key).casefold().replace("_", "")
            if "pledge" not in normalized or not any(
                marker in normalized for marker in ("percent", "percentage", "pct")
            ):
                continue
            value = _safe_float(str(raw_value).replace("%", "") if raw_value is not None else None)
            if value is not None and 0 <= value <= 100:
                return value
    return None


def _promoter_stability_score(snapshot: dict) -> float | None:
    values: list[tuple[date, float]] = []
    for row in snapshot.get("shareholding", []):
        if not isinstance(row, dict):
            continue
        raw_date = row.get("date") or row.get("periodEnd")
        raw_value = row.get("pr_and_prgrp") or row.get("promoterShareholding")
        parsed_date = pd.to_datetime(raw_date, errors="coerce")
        value = _safe_float(raw_value)
        if not pd.isna(parsed_date) and value is not None and 0 <= value <= 100:
            values.append((parsed_date.date(), value))
    values.sort()
    if len(values) < 2:
        return None
    change = abs(values[-1][1] - values[-2][1])
    return _interpolate_score(change, [(0, 100), (1, 90), (3, 70), (5, 45), (10, 15), (20, 0)])


def score_fundamental_principles(
    snapshot: dict | None,
    current_price: float | None,
    bars: pd.DataFrame | None = None,
    sector: str = "",
) -> dict[str, dict[str, object]]:
    names = ("Value", "Growth", "Quality", "GARP", "Dividend / Income", "Contrarian")
    if not snapshot:
        return {
            name: {
                "score": None,
                "coverage": 0.0,
                "available_weight": 0.0,
                "missing": ["NSE filings have not been loaded"],
                "detail": "NSE financial filings have not been fetched.",
            }
            for name in names
        }

    financials = [
        row for row in snapshot.get("financials", [])
        if isinstance(row, dict)
    ]
    financials.sort(key=lambda row: str(row.get("period_end", "")))
    quarterly = [
        row for row in financials
        if row.get("period_kind", "quarterly") == "quarterly"
        and (row.get("period_days") is None or 45 <= int(row["period_days"]) <= 125)
    ]
    annual = [
        row for row in financials
        if row.get("period_kind") == "annual"
        and (row.get("period_days") is None or int(row["period_days"]) >= 250)
    ]

    def series(rows: list[dict], field: str) -> list[float | None]:
        return [_safe_float(row.get(field)) for row in rows]

    def ttm(field: str) -> float | None:
        values = series(quarterly, field)
        if len(values) < 4 or any(value is None for value in values[-4:]):
            annual_values = series(annual, field)
            return annual_values[-1] if annual_values else None
        return sum(float(value) for value in values[-4:])

    revenue_values = series(quarterly, "revenue")
    eps_values = series(quarterly, "eps")
    revenue_ttm = ttm("revenue")
    profit_ttm = ttm("net_profit")
    eps_ttm = ttm("eps")
    cfo_ttm = ttm("operating_cash_flow")
    capex_ttm = ttm("capex")
    revenue_cagr = _three_year_cagr(revenue_values)
    eps_cagr = _three_year_cagr(eps_values)
    if revenue_cagr is None:
        revenue_cagr = _annual_three_year_cagr(series(annual, "revenue"))
    if eps_cagr is None:
        eps_cagr = _annual_three_year_cagr(series(annual, "eps"))
    latest = max(
        financials,
        key=lambda row: (
            str(row.get("period_end", "")),
            row.get("period_kind") == "quarterly",
        ),
        default={},
    )
    equity = _safe_float(latest.get("equity"))
    debt = _safe_float(latest.get("total_debt"))
    shares = _safe_float(latest.get("shares_outstanding"))
    if shares is None or shares <= 0:
        face_value = _safe_float(latest.get("face_value"))
        share_capital = _safe_float(latest.get("share_capital"))
        shares = share_capital / face_value if share_capital and face_value and face_value > 0 else None
    book_value_per_share = equity / shares if equity and shares else None
    price = _safe_float(current_price)
    pe = price / eps_ttm if price and eps_ttm and eps_ttm > 0 else None
    pb = price / book_value_per_share if price and book_value_per_share and book_value_per_share > 0 else None
    roe = profit_ttm / equity * 100 if profit_ttm is not None and equity and equity > 0 else None
    debt_equity = debt / equity if debt is not None and equity and equity > 0 else None
    cfo_pat = cfo_ttm / profit_ttm if cfo_ttm is not None and profit_ttm and profit_ttm > 0 else None
    annual_latest = annual[-1] if annual else {}
    if cfo_pat is None:
        annual_cfo = _safe_float(annual_latest.get("operating_cash_flow"))
        annual_pat = _safe_float(annual_latest.get("net_profit"))
        if annual_cfo is not None and annual_pat and annual_pat > 0:
            cfo_pat = annual_cfo / annual_pat
    if cfo_ttm is None:
        cfo_ttm = _safe_float(annual_latest.get("operating_cash_flow"))
    if capex_ttm is None:
        capex_ttm = _safe_float(annual_latest.get("capex"))
    if revenue_ttm is None:
        revenue_ttm = _safe_float(annual_latest.get("revenue"))
    if profit_ttm is None:
        profit_ttm = _safe_float(annual_latest.get("net_profit"))
    if eps_ttm is None:
        eps_ttm = _safe_float(annual_latest.get("eps"))
    free_cash_flow = (
        cfo_ttm - abs(capex_ttm)
        if cfo_ttm is not None and capex_ttm is not None else None
    )
    fcf_margin = (
        free_cash_flow / revenue_ttm * 100
        if free_cash_flow is not None and revenue_ttm and revenue_ttm > 0 else None
    )
    events = _dividend_events(snapshot)
    today = date.today()
    dividends_12m = sum(
        amount for event_date, amount in events
        if today - timedelta(days=365) <= event_date <= today
    )
    payout = dividends_12m / eps_ttm * 100 if eps_ttm and eps_ttm > 0 else None
    dividend_yield = dividends_12m / price * 100 if price and dividends_12m > 0 else None
    dividend_cash_12m = dividends_12m * shares if dividends_12m and shares else None
    fcf_dividend_coverage = (
        free_cash_flow / dividend_cash_12m
        if free_cash_flow is not None and dividend_cash_12m and dividend_cash_12m > 0
        else None
    )
    annual_dividends: dict[int, float] = {}
    for event_date, amount in events:
        annual_dividends[event_date.year] = annual_dividends.get(event_date.year, 0) + amount
    dividend_cagr = None
    complete_years = sorted(
        year for year in annual_dividends
        if today.year - 4 <= year < today.year
    )
    if len(complete_years) >= 4:
        old, recent = annual_dividends[complete_years[0]], annual_dividends[complete_years[-1]]
        if old > 0 and recent > 0:
            dividend_cagr = ((recent / old) ** (1 / (complete_years[-1] - complete_years[0])) - 1) * 100

    drawdown_pct = None
    if bars is not None and not bars.empty:
        high = _safe_float(bars["Close"].tail(252).max())
        if high and price:
            drawdown_pct = (price / high - 1) * 100
    pledge = _pledge_percent(snapshot)
    promoter_stability = _promoter_stability_score(snapshot)
    bank_sector = any(word in sector.casefold() for word in ("bank", "nbfc", "financial"))
    leverage_score = (
        None if bank_sector else _metric_score(
            debt_equity, [(0, 100), (0.5, 85), (1, 65), (2, 35), (3, 15), (4, 0)]
        )
    )
    pe_score = _metric_score(pe, [(5, 95), (12, 90), (20, 75), (35, 50), (50, 20), (70, 0)])
    pb_score = _metric_score(pb, [(0.5, 95), (1, 85), (2, 70), (4, 45), (8, 15), (12, 0)])
    roe_score = _metric_score(roe, [(-10, 0), (0, 35), (5, 50), (10, 65), (15, 80), (25, 95), (35, 100)])
    growth_score = lambda value: _metric_score(
        value, [(-25, 0), (-10, 25), (0, 50), (10, 68), (20, 82), (35, 95), (50, 100)]
    )
    cash_conversion_score = _metric_score(cfo_pat, [(0, 0), (0.3, 30), (0.7, 65), (1, 85), (1.3, 100)])
    fcf_score = _metric_score(fcf_margin, [(-20, 0), (-5, 25), (0, 50), (5, 75), (15, 100)])
    pledge_score = (
        _metric_score(pledge, [(0, 100), (5, 90), (15, 65), (30, 30), (50, 0)])
        if pledge is not None else None
    )
    dividend_sustainability = (
        _metric_score(payout, [(0, 100), (30, 95), (50, 85), (75, 65), (100, 35), (150, 0)])
        if payout is not None else None
    )
    dividend_yield_score = _metric_score(
        dividend_yield, [(0, 0), (1, 45), (2, 70), (4, 90), (7, 75), (12, 30)]
    )
    fcf_dividend_score = _metric_score(
        fcf_dividend_coverage, [(0, 0), (0.5, 35), (1, 70), (1.5, 90), (2, 100)]
    )
    drawdown_score = _metric_score(drawdown_pct, [(-70, 100), (-50, 85), (-30, 65), (-15, 40), (0, 0)])
    eps_consistency = None
    if len(eps_values) >= 8 and all(value is not None for value in eps_values[-8:]):
        eps_consistency = sum(float(value) > 0 for value in eps_values[-8:]) / 8 * 100
    recovery_score = growth_score(eps_cagr)
    peg_growth = _safe_float(snapshot.get("forward_eps_growth_pct"))
    used_historical_eps_cagr = peg_growth is None
    if peg_growth is None:
        peg_growth = eps_cagr
    peg = pe / peg_growth if pe is not None and peg_growth is not None and peg_growth > 0 else None
    peg_score = _metric_score(peg, [(0, 100), (0.75, 95), (1, 90), (1.5, 75), (2.5, 50), (4, 20), (6, 0)])

    factors = {
        "Value": [
            ("P/E valuation", 15, pe_score),
            ("P/B valuation", 15, pb_score),
            ("ROE / quality", 20, roe_score),
            ("Earnings and cash conversion", 15, cash_conversion_score),
            ("Governance disclosure", 15, pledge_score),
            ("Ownership evidence (supporting)", 5, promoter_stability),
            ("Price dislocation (supporting)", 5, drawdown_score),
            ("Policy / macro evidence (supporting)", 10, None),
        ],
        "Growth": [
            ("Revenue CAGR (3y)", 15, growth_score(revenue_cagr)),
            ("EPS CAGR (3y)", 15, growth_score(eps_cagr)),
            ("Reinvestment proxy: ROE", 10, roe_score),
            ("Reinvestment proxy: FCF margin", 10, fcf_score),
            ("Earnings durability / consistency", 15, eps_consistency),
            ("Market share / TAM", 15, None),
            ("Valuation (supporting)", 10, pe_score),
            ("Governance / red flags (supporting)", 5, pledge_score),
            ("Ownership (supporting)", 5, promoter_stability),
        ],
        "Quality": [
            ("ROCE / ROE proxy", 25, roe_score),
            ("Cash conversion", 20, cash_conversion_score),
            ("Moat evidence", 20, None),
            ("Governance / promoter pledge", 20, pledge_score),
            ("Valuation (supporting)", 5, pb_score),
            ("Ownership (supporting)", 5, promoter_stability),
            ("News / policy (supporting)", 5, None),
        ],
        "GARP": [
            ("Growth: EPS CAGR", 25, growth_score(peg_growth)),
            ("Valuation: P/E", 15, pe_score),
            ("Valuation: PEG", 10, peg_score),
            ("Quality: ROE", 15, roe_score),
            ("Quality: cash conversion", 5, cash_conversion_score),
            ("Guidance / earnings revisions", 15, None),
            ("Governance / red flags (supporting)", 5, pledge_score),
            ("Ownership (supporting)", 5, promoter_stability),
            ("Technical context (supporting)", 5, drawdown_score),
        ],
        "Dividend / Income": [
            ("Dividend sustainability: payout", 20, dividend_sustainability),
            ("Dividend sustainability: yield", 10, dividend_yield_score),
            ("Free cash flow margin", 15, fcf_score),
            ("Free cash flow / dividend coverage", 10, fcf_dividend_score),
            ("Balance sheet: debt / equity", 20, leverage_score),
            ("Dividend history / growth", 15, growth_score(dividend_cagr)),
            ("Governance (supporting)", 5, pledge_score),
            ("Policy / macro (supporting)", 5, None),
        ],
        "Contrarian": [
            ("Valuation dislocation: P/E", 10, pe_score),
            ("Valuation dislocation: P/B", 10, pb_score),
            ("Valuation history / peers", 5, None),
            ("Solvency: debt / equity", 20, leverage_score),
            ("Catalyst proxy: earnings recovery", 20, recovery_score),
            ("Sentiment proxy: price drawdown", 15, drawdown_score),
            ("Governance / promoter pledge", 10, pledge_score),
            ("Ownership / insider activity (supporting)", 5, promoter_stability),
            ("News catalysts (supporting)", 5, None),
        ],
    }

    results: dict[str, dict[str, object]] = {}
    for name in names:
        entries = factors[name]
        available = [(label, weight, score) for label, weight, score in entries if score is not None]
        available_weight = sum(weight for _, weight, _ in available)
        coverage = available_weight / 100
        score = (
            sum(float(value) * weight for _, weight, value in available) / available_weight
            if available_weight > 0 else None
        )
        missing = [label for label, _, value in entries if value is None]
        details = [f"{label}: {float(value):.0f}" for label, _, value in available]
        if name == "GARP" and used_historical_eps_cagr and eps_cagr is not None:
            details.append("PEG growth uses historical 3-year EPS CAGR (no forward estimate)")
        cautions: list[str] = []
        if name in {"Value", "Growth"} and any(
            value is not None and value < 0 for value in (revenue_cagr, eps_cagr)
        ):
            cautions.append("Historical revenue or EPS contraction")
        if name in {"Value", "Quality", "GARP"} and cfo_pat is not None and cfo_pat < 0.7:
            cautions.append("Weak operating cash conversion")
        if name in {"Value", "Quality", "Dividend / Income", "Contrarian"}:
            if debt_equity is not None and debt_equity > 3:
                cautions.append("High debt / equity")
        if name == "Quality" and debt_equity is not None and debt_equity > 2 and roe is not None and roe > 15:
            cautions.append("High ROE may be leverage-driven")
        if name == "Dividend / Income":
            if payout is not None and payout > 100:
                cautions.append("Dividend payout exceeds reported earnings")
            if fcf_dividend_coverage is not None and fcf_dividend_coverage < 1:
                cautions.append("Free cash flow does not cover dividends")
        if name == "GARP" and (peg_growth is None or peg_growth <= 0):
            cautions.append("No positive EPS growth denominator for PEG")
        if name == "Contrarian":
            cautions.append("Catalyst and sentiment evidence is unavailable")
        results[name] = {
            "score": None if score is None else round(score, 1),
            "coverage": coverage,
            "available_weight": available_weight,
            "missing": missing,
            "cautions": cautions,
            "detail": (
                f"{available_weight:.0f}% profile evidence · " + " · ".join(details)
                if details else "No supported financial evidence loaded."
            ),
            "metrics": {
                "revenue_ttm": revenue_ttm,
                "profit_ttm": profit_ttm,
                "eps_ttm": eps_ttm,
                "revenue_cagr_3y_pct": revenue_cagr,
                "eps_cagr_3y_pct": eps_cagr,
                "pe_ratio": pe,
                "pb_ratio": pb,
                "peg_ratio": peg,
                "roe_pct": roe,
                "cash_conversion": cfo_pat,
                "free_cash_flow": free_cash_flow,
                "debt_equity": debt_equity,
                "dividend_yield_pct": dividend_yield,
                "dividend_payout_pct": payout,
                "drawdown_pct": drawdown_pct,
            },
        }
    return results


KEY_FINANCIAL_RATIOS = (
    {
        "key": "current_ratio",
        "name": "Current ratio",
        "unit": "times",
        "definition": "Current assets / current liabilities",
    },
    {
        "key": "quick_ratio",
        "name": "Quick ratio",
        "unit": "times",
        "definition": "(Current assets - inventories) / current liabilities",
    },
    {
        "key": "debt_equity",
        "name": "Debt-to-equity ratio",
        "unit": "times",
        "definition": "Total borrowings / total equity",
    },
    {
        "key": "assets_debt",
        "name": "Total assets-to-debt ratio",
        "unit": "times",
        "definition": "Total assets / total borrowings",
    },
    {
        "key": "proprietary_ratio",
        "name": "Proprietary ratio",
        "unit": "times",
        "definition": "Total equity / total assets",
    },
    {
        "key": "gross_profit_margin",
        "name": "Gross profit ratio",
        "unit": "percent",
        "definition": "Gross profit / revenue from operations",
    },
    {
        "key": "net_profit_margin",
        "name": "Net profit ratio",
        "unit": "percent",
        "definition": "Net profit / revenue from operations",
    },
    {
        "key": "working_capital_turnover",
        "name": "Working capital turnover",
        "unit": "times",
        "definition": "Revenue / (current assets - current liabilities)",
    },
    {
        "key": "fixed_assets_turnover",
        "name": "Fixed assets turnover ratio",
        "unit": "times",
        "definition": "Revenue / net property, plant and equipment",
    },
    {
        "key": "net_assets_turnover",
        "name": "Net assets turnover ratio",
        "unit": "times",
        "definition": "Revenue / (total assets - current liabilities)",
    },
)


def calculate_key_financial_ratios(snapshot: dict | None) -> dict[str, object]:
    annual = [
        row for row in (snapshot or {}).get("financials", [])
        if isinstance(row, dict)
        and row.get("period_kind") == "annual"
        and (row.get("period_days") is None or int(row["period_days"]) >= 250)
    ]
    annual.sort(key=lambda row: str(row.get("period_end", "")))
    by_period = {str(row.get("period_end", "")): row for row in annual}
    periods = sorted(period for period in by_period if period)
    latest = by_period[periods[-1]] if periods else {}
    previous = by_period[periods[-2]] if len(periods) > 1 else {}

    def value(row: dict, key: str) -> float | None:
        return _safe_float(row.get(key))

    def divide(numerator: float | None, denominator: float | None, scale: float = 1) -> float | None:
        if numerator is None or denominator is None or denominator == 0:
            return None
        result = numerator / denominator * scale
        return result if np.isfinite(result) else None

    def calculate(row: dict) -> dict[str, float | None]:
        assets = value(row, "assets")
        equity = value(row, "equity")
        debt = value(row, "total_debt")
        current_assets = value(row, "current_assets")
        current_liabilities = value(row, "current_liabilities")
        inventory = value(row, "inventories")
        revenue = value(row, "revenue")
        net_profit = value(row, "net_profit")
        gross_profit = value(row, "gross_profit")
        working_capital = (
            current_assets - current_liabilities
            if current_assets is not None and current_liabilities is not None else None
        )
        net_assets = (
            assets - current_liabilities
            if assets is not None and current_liabilities is not None else None
        )
        quick_assets = (
            current_assets - inventory
            if current_assets is not None and inventory is not None else None
        )
        return {
            "current_ratio": divide(current_assets, current_liabilities),
            "quick_ratio": divide(quick_assets, current_liabilities),
            "debt_equity": divide(debt, equity),
            "assets_debt": divide(assets, debt),
            "proprietary_ratio": divide(equity, assets),
            "gross_profit_margin": divide(gross_profit, revenue, 100),
            "net_profit_margin": divide(net_profit, revenue, 100),
            "working_capital_turnover": divide(revenue, working_capital),
            "fixed_assets_turnover": divide(revenue, value(row, "fixed_assets")),
            "net_assets_turnover": divide(revenue, net_assets),
        }

    current_values = calculate(latest)
    previous_values = calculate(previous)
    current_period = periods[-1] if periods else None
    previous_period = periods[-2] if len(periods) > 1 else None
    return {
        "current_period": f"FY {current_period[:4]}" if current_period else None,
        "previous_period": f"FY {previous_period[:4]}" if previous_period else None,
        "rows": [
            {
                **definition,
                "current": current_values[definition["key"]],
                "previous": previous_values[definition["key"]],
            }
            for definition in KEY_FINANCIAL_RATIOS
        ],
    }
