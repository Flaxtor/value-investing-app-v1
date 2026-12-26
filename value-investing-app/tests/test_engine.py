from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.engine import analyze_bars, analyze_close_history, prepare_bars
from app.mcp_client import (
    _apply_split_bonus_adjustments,
    _arguments_for,
    _rank_symbol_matches,
    _validate_history_range,
)


def rising_bars(length: int = 260) -> pd.DataFrame:
    dates = pd.bdate_range("2025-01-01", periods=length)
    close = np.arange(100, 100 + length, dtype=float)
    return pd.DataFrame(
        {
            "Date": dates,
            "Open": close - 0.5,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": np.full(length, 1_000_000),
        }
    )


def test_technical_indicators_and_price_only_coverage() -> None:
    result = analyze_bars(rising_bars())

    assert result.metrics["sma50"] == pytest.approx(334.5)
    assert result.metrics["sma200"] == pytest.approx(259.5)
    assert result.metrics["rsi14"] == 100
    assert result.metrics["max_drawdown252_pct"] == 0
    assert result.available_weight == 65
    assert result.data_coverage == 1
    expected_score = (
        result.metrics["trend_factor"] * 35
        + result.metrics["volume_factor"] * 15
        + result.metrics["risk_factor"] * 15
    ) / 65
    assert result.score == pytest.approx(expected_score)
    assert 1 <= result.rating <= 10
    assert result.band_low < result.metrics["close"] < result.band_high


def test_close_only_history_scores_price_factors_without_fabricated_volume() -> None:
    dates = pd.bdate_range("2025-01-01", periods=260)
    closes = pd.DataFrame({"Date": dates, "Close": np.arange(100, 360, dtype=float)})

    result = analyze_close_history(closes)

    assert result.metrics["close"] == 359
    assert result.metrics["trend_factor"] == 100
    assert result.metrics["volume_factor"] is None
    assert result.metrics["volume_ratio"] is None
    assert result.available_weight == 50
    assert result.score is not None
    assert result.metrics["sma50"] == pytest.approx(334.5)


def test_close_only_history_flags_large_unadjusted_price_jumps() -> None:
    closes = pd.DataFrame(
        {
            "Date": pd.bdate_range("2025-01-01", periods=210),
            "Close": [100.0] * 200 + [60.0] * 10,
        }
    )

    result = analyze_close_history(closes)

    assert result.flags
    assert result.metrics["trend_factor"] is None


def test_unadjusted_price_jump_is_flagged_and_suppresses_trend_score() -> None:
    bars = rising_bars()
    bars.loc[200:, ["Open", "High", "Low", "Close"]] *= 0.6

    result = analyze_bars(bars)

    assert result.flags
    assert "Possible corporate-action discontinuity" in result.flags[0]
    assert result.metrics["trend_factor"] is None
    assert result.available_weight == 30
    assert result.score is not None


def test_csv_data_is_sorted_deduplicated_and_validated() -> None:
    bars = rising_bars(3).iloc[[2, 0, 0, 1]]

    result = prepare_bars(bars)

    assert len(result) == 3
    assert result["Date"].is_monotonic_increasing
    with pytest.raises(ValueError, match="missing required columns"):
        prepare_bars(pd.DataFrame({"Date": ["2026-01-01"]}))


def test_split_and_bonus_factors_adjust_pre_event_ohlcv() -> None:
    bars = pd.DataFrame(
        {
            "Date": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]),
            "Open": [100.0, 100.0, 50.0],
            "High": [110.0, 110.0, 55.0],
            "Low": [90.0, 90.0, 45.0],
            "Close": [100.0, 100.0, 50.0],
            "Volume": [1000.0, 1000.0, 2000.0],
        }
    )
    actions = [
        {"actionType": "BONUS", "exDate": "2026-01-03", "adjustmentFactor": 0.5}
    ]

    adjusted, notes = _apply_split_bonus_adjustments(bars, actions)

    assert adjusted["Close"].tolist() == [50.0, 50.0, 50.0]
    assert adjusted["Volume"].tolist() == [2000.0, 2000.0, 2000.0]
    assert notes == ["BONUS adjusted before 2026-01-03 (factor 0.5)"]


def test_runtime_tool_arguments_follow_live_schema() -> None:
    tool = SimpleNamespace(
        name="get_stock_history",
        inputSchema={
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "months": {"type": "integer"},
                "endDate": {"type": "string"},
            },
            "required": ["symbol", "months", "endDate"],
        },
    )

    assert _arguments_for(
        tool, {"symbol": "TCS", "months": 3, "end_date": "today"}
    ) == {"symbol": "TCS", "months": 3, "endDate": "today"}


def test_missing_corporate_action_factor_fails_closed() -> None:
    bars = rising_bars(3)

    with pytest.raises(RuntimeError, match="no valid adjustment factor"):
        _apply_split_bonus_adjustments(
            bars,
            [{"actionType": "SPLIT", "exDate": "2025-01-03"}],
        )


def test_full_company_name_tokens_rank_the_matching_nse_symbol() -> None:
    matches = [
        [],
        [{"symbol": "TATAMOTORS"}, {"symbol": "TATACONSUM"}],
        [{"symbol": "HEROMOTORS"}, {"symbol": "TATAMOTORS"}],
    ]

    assert _rank_symbol_matches(matches) == [{"symbol": "TATAMOTORS"}]


def test_history_range_rejects_reversed_or_unsupported_dates() -> None:
    today = date(2026, 11, 24)

    with pytest.raises(ValueError, match="on or before"):
        _validate_history_range(today, today - timedelta(days=1), today)
    with pytest.raises(ValueError, match="limited to the last five years"):
        _validate_history_range(date(2021, 11, 23), today, today)
    with pytest.raises(ValueError, match="cannot be in the future"):
        _validate_history_range(today, today + timedelta(days=1), today)
