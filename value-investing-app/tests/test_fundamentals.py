import asyncio
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from app.engine import calculate_key_financial_ratios, score_fundamental_principles
from app.nse_filings import (
    _choose_annual_filings,
    _choose_filings,
    normalize_company_announcements,
    parse_shareholding_xbrl,
    parse_xbrl_filing,
)
from app.storage import FUNDAMENTALS_SCHEMA_VERSION, Store
from app.external_config import EXTERNAL_SERVICES
from app.demo_data import load_universe
from app.mcp_oauth import KeyringTokenStorage, McpOAuthClient
from app.mcp_client import format_exception_details
from app.tickertape import (
    build_company_calls,
    build_history_arguments,
    build_resolve_arguments,
    build_statement_calls,
    company_metrics,
    company_profile,
    parse_historical_closes,
    parse_statement_table,
    resolved_sids,
    validate_tool_schemas,
)
from app.ui import (
    HistoryWorker,
    MainWindow,
    TickertapeHistoryWorker,
    TickertapePeerWorker,
    _format_market_cap,
    _indian_grouping,
    _peer_financial_metrics,
    _search_company_details,
    _sector_key,
    estimate_market_cap_crore,
    market_cap_category,
    market_cap_data_limitation,
    one_year_performance,
)


def test_portfolio_view_renders_saved_holdings_and_values(monkeypatch) -> None:
    class FakeStore:
        def load_holdings(self, portfolio_id):
            assert portfolio_id == 12
            return [
                {"symbol": "TCS", "quantity": 2.0, "average_cost": 3000.0},
                {"symbol": "INFY", "quantity": 1.0, "average_cost": 1500.0},
            ]

        def load_live_quote(self, symbol):
            if symbol == "TCS":
                return "now", {"stock": {"lastTradedPrice": 3500.0}}
            return None

        def load_bars(self, _symbol):
            return pd.DataFrame(), None

    captured = {}
    monkeypatch.setattr(
        "app.ui.QMessageBox.information",
        lambda _parent, title, message: captured.update(title=title, message=message),
    )
    window = SimpleNamespace(store=FakeStore())

    MainWindow._show_portfolio_summary(window, {"id": 12, "name": "Long term"})

    assert "TCS: 2.0000 units" in captured["message"]
    assert "value ₹7,000.00" in captured["message"]
    assert "INFY: 1.0000 units" in captured["message"]
    assert "current value unavailable" in captured["message"]
    assert "Known unrealized P/L: ₹1,000.00" in captured["message"]


def test_ai_context_includes_cached_nse_ratios_and_tickertape_statements() -> None:
    class FakeStore:
        def load_bars(self, _symbol):
            return pd.DataFrame(), None

        def load_fundamentals(self, _symbol):
            return "2026-12-30", {
                "financials": [{
                    "period_kind": "annual", "period_days": 365, "period_end": "2026-03-31",
                    "assets": 1000, "equity": 500, "total_debt": 100,
                    "current_assets": 400, "current_liabilities": 200,
                    "inventories": 100, "revenue": 800, "net_profit": 80,
                    "gross_profit": 240, "fixed_assets": 300,
                }],
            }

        def load_live_quote(self, _symbol):
            return None

    window = SimpleNamespace(
        company_by_symbol={"TCS": {"name": "Tata Consultancy Services", "sector": "IT"}},
        store=FakeStore(),
        tickertape_data={"TCS": {"price": 3500.0, "pe": 25.0, "roce": 45.0}},
        tickertape_financial_statements={"TCS": {
            "income_annual": {"data": [
                {"period": "FY2026", "revenue": 9000, "netProfit": 500},
            ]},
        }},
        company_events={},
        fundamentals_errors={},
        _format=MainWindow._format,
    )

    context = MainWindow._ai_research_context(window, "TCS")

    assert "Selected company: TCS — Tata Consultancy Services" in context
    assert "Current ratio: 2.00x" in context
    assert "Tickertape P/E: 25.00x" in context
    assert "income_annual · revenue: FY2026: 9,000" in context
    assert "do not claim no company data was provided" in context


def quarterly_fundamentals(count: int = 16) -> dict:
    start = pd.Timestamp("2022-03-31")
    rows = []
    for index in range(count):
        period_end = start + pd.DateOffset(months=3 * index)
        rows.append(
            {
                "period_end": period_end.date().isoformat(),
                "period_days": 90,
                "revenue": 1000 + index * 20,
                "net_profit": 100 + index * 2,
                "eps": 1 + index * 0.02,
                "operating_cash_flow": 125 + index * 2,
                "capex": -20,
                "equity": 1000,
                "share_capital": 100,
                "face_value": 1,
                "total_debt": 200,
            }
        )
    return {"financials": rows, "shareholding": [], "corporate_actions": []}


def test_garp_falls_back_to_historical_three_year_eps_cagr() -> None:
    snapshot = quarterly_fundamentals()

    scores = score_fundamental_principles(snapshot, 20, sector="Technology")
    garp = scores["GARP"]

    assert garp["score"] is not None
    assert garp["coverage"] >= 0.7
    assert garp["metrics"]["eps_cagr_3y_pct"] is not None
    assert "historical 3-year EPS CAGR" in garp["detail"]


def test_low_coverage_strategy_still_returns_a_score_from_available_evidence() -> None:
    snapshot = quarterly_fundamentals(4)
    for quarter in snapshot["financials"]:
        quarter["eps"] = None

    scores = score_fundamental_principles(snapshot, 20, sector="Technology")
    garp = scores["GARP"]

    assert garp["score"] is not None
    assert garp["coverage"] < 0.7
    assert "Growth: EPS CAGR" in garp["missing"]


def test_zero_score_is_retained_when_available_factor_is_very_weak() -> None:
    scores = score_fundamental_principles(
        {
            "financials": [
                {
                    "period_kind": "annual",
                    "period_end": "2025-03-31",
                    "period_days": 365,
                    "net_profit": -100,
                    "equity": 100,
                }
            ]
        },
        current_price=None,
    )

    assert scores["Value"]["score"] == 0
    assert scores["Value"]["coverage"] == 0.2


def test_factor_weights_match_supplied_strategy_compositions() -> None:
    snapshot = quarterly_fundamentals()
    scores = score_fundamental_principles(snapshot, 20, sector="Technology")

    assert {name: result["coverage"] for name, result in scores.items()} == {
        "Value": 0.65,
        "Growth": 0.75,
        "Quality": 0.5,
        "GARP": 0.7,
        "Dividend / Income": 0.55,
        "Contrarian": 0.6,
    }


def test_xbrl_parser_prefers_quarter_facts_and_ignores_dimensions() -> None:
    filing = b"""<?xml version="1.0"?>
    <xbrl xmlns="http://www.xbrl.org/2003/instance"
          xmlns:xbrldi="http://xbrl.org/2006/xbrldi">
      <context id="quarter"><entity><identifier scheme="x">X</identifier></entity>
        <period><startDate>2026-04-01</startDate><endDate>2026-06-30</endDate></period>
      </context>
      <context id="ytd"><entity><identifier scheme="x">X</identifier></entity>
        <period><startDate>2026-01-01</startDate><endDate>2026-06-30</endDate></period>
      </context>
      <context id="segment"><entity><identifier scheme="x">X</identifier>
        <segment><xbrldi:explicitMember dimension="x:Segment">x:One</xbrldi:explicitMember></segment>
        </entity><period><startDate>2026-04-01</startDate><endDate>2026-06-30</endDate></period>
      </context>
      <context id="instant"><entity><identifier scheme="x">X</identifier></entity>
        <period><instant>2026-06-30</instant></period>
      </context>
      <context id="OneD"><entity><identifier scheme="x">X</identifier></entity>
        <period><startDate>2026-04-01</startDate><endDate>2026-06-30</endDate></period>
      </context>
      <context id="FourD"><entity><identifier scheme="x">X</identifier></entity>
        <period><startDate>2025-07-01</startDate><endDate>2026-06-30</endDate></period>
      </context>
      <RevenueFromOperations contextRef="quarter">125.0</RevenueFromOperations>
      <CurrentAssets contextRef="instant">300</CurrentAssets>
      <CurrentLiabilities contextRef="instant">200</CurrentLiabilities>
      <Inventories contextRef="instant">80</Inventories>
      <PropertyPlantAndEquipment contextRef="instant">50</PropertyPlantAndEquipment>
      <GrossProfit contextRef="quarter">40</GrossProfit>
      <RevenueFromOperations contextRef="ytd">125.0</RevenueFromOperations>
      <RevenueFromOperations contextRef="OneD">125.0</RevenueFromOperations>
      <RevenueFromOperations contextRef="FourD">500.0</RevenueFromOperations>
      <RevenueFromOperations contextRef="segment">999.0</RevenueFromOperations>
      <Assets contextRef="instant">500</Assets>
      <PaidUpValueOfEquityShareCapital contextRef="instant">1000</PaidUpValueOfEquityShareCapital>
      <FaceValueOfEquityShareCapital contextRef="OneD">10</FaceValueOfEquityShareCapital>
      <FaceValueOfEquityShareCapital contextRef="FourD">5</FaceValueOfEquityShareCapital>
    </xbrl>"""

    parsed = parse_xbrl_filing(filing)

    assert parsed["period_end"] == "2026-06-30"
    assert parsed["revenue"] == 125
    assert parsed["assets"] == 500
    assert parsed["current_assets"] == 300
    assert parsed["current_liabilities"] == 200
    assert parsed["inventories"] == 80
    assert parsed["fixed_assets"] == 50
    assert parsed["gross_profit"] == 40
    assert parsed["face_value"] == 10
    assert parsed["shares_outstanding"] == 100
    assert parsed["period_days"] == 91
    annual = parse_xbrl_filing(
        filing, expected_period_end=pd.Timestamp("2026-06-30").date(), period_kind="annual"
    )
    assert annual["revenue"] == 500
    assert annual["face_value"] == 5
    assert annual["shares_outstanding"] == 200
    assert annual["period_days"] == 365


def test_key_financial_ratios_compare_latest_and_previous_annual_filings() -> None:
    snapshot = {
        "financials": [
            {
                "period_kind": "annual",
                "period_end": "2024-03-31",
                "period_days": 365,
                "revenue": 1000,
                "net_profit": -17.3,
                "gross_profit": 260.4,
                "current_assets": 1210,
                "current_liabilities": 1000,
                "inventories": 109,
                "total_debt": 500,
                "equity": 190,
                "assets": 690,
                "fixed_assets": 31.25,
            },
            {
                "period_kind": "annual",
                "period_end": "2025-03-31",
                "period_days": 365,
                "revenue": 1000,
                "net_profit": 19.9,
                "gross_profit": 310,
                "current_assets": 1050,
                "current_liabilities": 1000,
                "inventories": 180,
                "total_debt": 300,
                "equity": 236.2,
                "assets": 660,
                "fixed_assets": 335.6,
            },
        ]
    }

    comparison = calculate_key_financial_ratios(snapshot)
    ratios = {row["key"]: row for row in comparison["rows"]}

    assert comparison["current_period"] == "FY 2025"
    assert comparison["previous_period"] == "FY 2024"
    assert ratios["current_ratio"]["current"] == 1.05
    assert ratios["quick_ratio"]["current"] == 0.87
    assert ratios["debt_equity"]["current"] == 300 / 236.2
    assert ratios["assets_debt"]["current"] == 2.2
    assert ratios["proprietary_ratio"]["current"] == 236.2 / 660
    assert ratios["gross_profit_margin"]["current"] == 31
    assert ratios["net_profit_margin"]["previous"] == -1.73
    assert ratios["current_ratio"]["previous"] == 1.21


def test_key_financial_ratios_leave_missing_or_zero_denominators_unavailable() -> None:
    comparison = calculate_key_financial_ratios(
        {
            "financials": [
                {
                    "period_kind": "annual",
                    "period_end": "2025-03-31",
                    "period_days": 365,
                    "current_assets": 100,
                    "current_liabilities": 0,
                }
            ]
        }
    )
    ratios = {row["key"]: row for row in comparison["rows"]}

    assert ratios["current_ratio"]["current"] is None
    assert ratios["quick_ratio"]["current"] is None
    assert ratios["net_profit_margin"]["current"] is None


def test_filing_selection_parses_nse_dates_and_skips_placeholder_xbrl() -> None:
    records = [
        {
            "toDate": "31-Dec-2024",
            "consolidated": "Consolidated",
            "xbrl": "https://nsearchives.nseindia.in/corporate/xbrl/q4.xml",
        },
        {
            "toDate": "30-Sep-2024",
            "consolidated": "Consolidated",
            "xbrl": "https://nsearchives.nseindia.in/corporate/xbrl/q3.xml",
        },
        {
            "toDate": "30-Jun-2005",
            "consolidated": "Non-Consolidated",
            "xbrl": "https://nsearchives.nseindia.in/corporate/xbrl/-",
        },
    ]

    chosen = _choose_filings(records)

    assert [row["_period_end"].isoformat() for row in chosen] == [
        "2024-09-30",
        "2024-12-31",
    ]


def test_annual_filing_selection_includes_latest_audited_integrated_year_ends() -> None:
    annual_records = [
        {
            "toDate": f"31-Mar-{year}",
            "xbrl": f"https://example.test/annual-{year}.xml",
            "consolidated": "Consolidated",
            "audited": "Audited",
        }
        for year in (2023, 2024)
    ]
    integrated_records = [
        {
            "qe_Date": f"31-MAR-{year}",
            "xbrl": f"https://example.test/integrated-{year}.xml",
            "consolidated": "Consolidated",
            "audited": "Audited",
        }
        for year in (2025, 2026)
    ] + [
        {
            "qe_Date": "30-SEP-2026",
            "xbrl": "https://example.test/quarterly-2026.xml",
            "consolidated": "Consolidated",
            "audited": "Audited",
        },
        {
            "qe_Date": "31-MAR-2026",
            "xbrl": "https://example.test/unaudited-2026.xml",
            "consolidated": "Consolidated",
            "audited": "Unaudited",
        },
    ]

    chosen = _choose_annual_filings(annual_records, integrated_records)

    assert [row["_period_end"].isoformat() for row in chosen] == [
        "2023-03-31",
        "2024-03-31",
        "2025-03-31",
        "2026-03-31",
    ]
    assert chosen[-1]["_xbrl_url"].endswith("integrated-2026.xml")


def test_filing_selection_prefers_audited_consolidated_records() -> None:
    records = [
        {
            "toDate": "31-Mar-2026",
            "xbrl": "https://example.test/consolidated-unaudited.xml",
            "consolidated": "Consolidated",
            "audited": "Unaudited",
        },
        {
            "toDate": "31-Mar-2026",
            "xbrl": "https://example.test/standalone-audited.xml",
            "consolidated": "Standalone",
            "audited": "Audited",
        },
        {
            "toDate": "31-Mar-2026",
            "xbrl": "https://example.test/consolidated-audited.xml",
            "consolidated": "Consolidated",
            "audited": "Audited",
        },
    ]

    assert _choose_filings(records)[0]["_xbrl_url"].endswith(
        "consolidated-audited.xml"
    )


def test_market_cap_estimate_uses_latest_annual_paid_up_share_capital() -> None:
    snapshot = {
        "financials": [
            {
                "period_kind": "annual",
                "period_end": "2025-03-31",
                "share_capital": 100_000_000,
                "face_value": 10,
            }
        ]
    }

    market_cap, period = estimate_market_cap_crore(snapshot, 500)

    assert market_cap == 500
    assert period == "2025-03-31"
    assert market_cap_category(106_346) == "Large cap"
    assert market_cap_category(33_664) == "Mid cap"
    assert market_cap_category(106_345.99) == "Mid cap"
    assert market_cap_category(33_663.99) == "Small cap"
    assert market_cap_category(None) == "Unavailable"


def test_market_cap_display_uses_readable_indian_units() -> None:
    assert _format_market_cap(1_629_252.8) == "₹16.29 lakh crore"
    assert _format_market_cap(33_664) == "₹33,664 crore"
    assert _format_market_cap(0.5) == "₹50.0 lakh"
    assert _indian_grouping(1_735_525) == "17,35,525"
    assert _indian_grouping(864) == "864"


def test_peer_metrics_are_calculated_from_filed_annual_facts() -> None:
    snapshot = {
        "financials": [{
            "period_kind": "annual", "period_end": "2026-03-31", "period_days": 365,
            "share_capital": 1_000_000_000, "face_value": 10,
            "eps": 20, "profit_before_tax": 30, "interest_expense": 10,
            "equity": 100, "total_debt": 20,
        }]
    }

    market_cap, pe, roce, debt_equity = _peer_financial_metrics(snapshot, 200)

    assert market_cap == 2_000
    assert pe == 10
    assert roce == pytest.approx(33.333333)
    assert debt_equity == 0.2


def test_configured_peer_groups_cover_screenshot_examples_without_duplicate_symbols() -> None:
    companies = load_universe(Path(__file__).resolve().parents[1] / "config" / "universe.json")
    symbols = [company["symbol"] for company in companies]
    by_symbol = {company["symbol"]: company for company in companies}

    assert len(symbols) == len(set(symbols))
    assert {company["symbol"] for company in companies if company.get("peer_group") == "reliance"} == {
        "RELIANCE", "IOC", "BPCL", "BHARTIARTL"
    }
    assert {company["symbol"] for company in companies if company.get("peer_group") == "information-technology"} == {
        "TCS", "INFY", "HCLTECH", "WIPRO"
    }
    assert {company["symbol"] for company in companies if company.get("peer_group") == "financial-services"} == {
        "BAJAJFINSV", "ABCAPITAL", "CHOLAHLDNG", "JIOFIN"
    }
    assert by_symbol["IOC"]["sector"] == by_symbol["BPCL"]["sector"]


def test_nse_search_result_supplies_company_name_and_sector() -> None:
    details = _search_company_details(
        {"symbol": "ABC", "companyName": "ABC Industries", "industry": "Information Technology"},
        "ABC",
    )

    assert details == {
        "symbol": "ABC",
        "name": "ABC Industries",
        "sector": "Information Technology",
    }
    assert _sector_key("IT") == _sector_key("Information Technology")
    assert _sector_key("Pharma") == _sector_key("Pharmaceuticals")


def test_tickertape_calls_use_discovered_read_only_india_stock_schemas() -> None:
    tools = [
        {"name": "in_resolve_sid_read", "inputSchema": {"type": "object", "properties": {"identifiers": {}, "assetType": {}, "exchange": {}}}},
        {"name": "in_stock_overview_read", "inputSchema": {"type": "object", "properties": {"tickers": {}, "exchange": {}}}},
        {"name": "in_stock_financials_read", "inputSchema": {"type": "object", "properties": {
            "type": {},
            "ratios": {"type": "object", "properties": {"sid": {}}},
            "income": {"type": "object", "properties": {"sid": {}, "period": {}, "count": {}}},
            "balance": {"type": "object", "properties": {"sid": {}, "period": {}, "count": {}}},
            "cashflow": {"type": "object", "properties": {"sid": {}, "period": {}, "count": {}}},
        }}},
    ]

    validate_tool_schemas(tools)
    resolve = build_resolve_arguments(["INFY", "TCS"], tools)
    calls = build_company_calls(["INFY", "TCS"], {"INFY": "sid-i", "TCS": "sid-t"}, tools)

    assert resolve == {
        "identifiers": [{"ticker": "INFY"}, {"ticker": "TCS"}],
        "assetType": "stock",
        "exchange": "NSE",
    }
    assert calls == [
        ("in_stock_overview_read", {"tickers": ["INFY", "TCS"], "exchange": "NSE"}),
        ("in_stock_financials_read", {"type": "ratios", "ratios": {"sid": "sid-i"}}),
        ("in_stock_financials_read", {"type": "ratios", "ratios": {"sid": "sid-t"}}),
    ]
    assert build_statement_calls("sid-i", tools) == [
        ("in_stock_financials_read", {"type": "income", "income": {"sid": "sid-i", "period": "annual", "count": 5}}),
        ("in_stock_financials_read", {"type": "income", "income": {"sid": "sid-i", "period": "interim", "count": 8}}),
        ("in_stock_financials_read", {"type": "balance", "balance": {"sid": "sid-i", "period": "annual", "count": 5}}),
        ("in_stock_financials_read", {"type": "cashflow", "cashflow": {"sid": "sid-i", "period": "annual", "count": 5}}),
    ]


def test_tickertape_statement_parser_transposes_period_records() -> None:
    periods, rows = parse_statement_table({
        "data": [
            {"period": "FY2026", "revenue": 9000, "netProfit": 500},
            {"period": "FY2025", "revenue": 7000, "netProfit": 300},
        ]
    })

    assert periods == ["FY2026", "FY2025"]
    assert rows == [("revenue", ["9,000", "7,000"]), ("netProfit", ["500", "300"])]


def test_tickertape_statement_parser_maps_period_columns_and_item_rows() -> None:
    periods, rows = parse_statement_table({
        "data": {
            "periods": ["FY2026", "FY2025"],
            "Revenue": [9000, 7000],
            "Net profit": [500, 300],
        }
    })

    assert periods == ["FY2026", "FY2025"]
    assert rows == [("Revenue", ["9,000", "7,000"]), ("Net profit", ["500", "300"])]


def test_tickertape_peer_worker_fetches_statements_for_selected_company() -> None:
    tools = [
        {"name": "in_resolve_sid_read", "inputSchema": {"type": "object", "properties": {"identifiers": {}, "assetType": {}, "exchange": {}}}},
        {"name": "in_stock_overview_read", "inputSchema": {"type": "object", "properties": {"tickers": {}, "exchange": {}}}},
        {"name": "in_stock_financials_read", "inputSchema": {"type": "object", "properties": {
            "type": {},
            "ratios": {"type": "object", "properties": {"sid": {}}},
            "income": {"type": "object", "properties": {"sid": {}, "period": {}, "count": {}}},
            "balance": {"type": "object", "properties": {"sid": {}, "period": {}, "count": {}}},
            "cashflow": {"type": "object", "properties": {"sid": {}, "period": {}, "count": {}}},
        }}},
    ]

    class FakeTickertapeClient:
        def call_tool(self, name, arguments):
            if name == "in_resolve_sid_read":
                return {"results": [{"ticker": "SKYGOLD", "sid": "sid-sky"}]}
            if name == "in_stock_overview_read":
                return {"data": [{"ticker": "SKYGOLD", "sid": "sid-sky"}]}
            if arguments["type"] == "ratios":
                return {"ratios": {}}
            return {"data": [{"period": arguments[arguments["type"]].get("period", "FY2026"), "revenue": 9000}]}

    received = []
    worker = TickertapePeerWorker(
        FakeTickertapeClient(), tools, ["SKYGOLD"], statement_symbol="SKYGOLD"
    )
    worker.complete.connect(lambda data, error: received.append((data, error)))
    worker.run()

    result, error = received[0]
    assert set(result["statements"]["SKYGOLD"]) == {
        "income_annual", "income_interim", "balance", "cashflow"
    }
    assert result["statements"]["SKYGOLD"]["income_annual"]["data"][0]["revenue"] == 9000
    assert result["statement_errors"] == {}
    assert error == ""


def test_tickertape_profile_extracts_only_explicit_company_fields() -> None:
    overview = {
        "data": [{
            "ticker": "SKYGOLD", "sid": "sid-sky", "companyName": "Sky Gold Limited",
            "sectorName": "Consumer Durables", "industryName": "Gems & Jewellery",
        }]
    }

    assert company_profile("SKYGOLD", overview, "sid-sky") == {
        "name": "Sky Gold Limited",
        "sector": "Consumer Durables",
        "industry": "Gems & Jewellery",
    }
    assert company_profile("INFY", overview, "missing-sid") == {}


def test_tickertape_metrics_match_each_ticker_and_normalize_market_cap_units() -> None:
    response = {
        "data": [
            {"ticker": "INFY", "sid": "sid-i", "price": 1200, "marketCap": {"value": 4_890_580, "unit": "Cr"}},
            {"ticker": "TCS", "sid": "sid-t", "price": 3000, "marketCap": {"value": 9_569_840, "unit": "Cr"}},
        ]
    }
    ratios = {"data": [{"name": "ttmPe", "value": 15.91}, {"name": "roce", "value": 41.13}, {"name": "debtEquity", "value": 0.19}]}

    infy = company_metrics("INFY", response, ratios, "sid-i")
    tcs = company_metrics("TCS", response, ratios, "sid-t")

    assert infy == {
        "price": 1200,
        "market_cap_crore": 4_890_580,
        "pe": 15.91,
        "roce": 41.13,
        "debt_equity": 0.19,
    }
    assert tcs["price"] == 3000
    assert tcs["market_cap_crore"] == 9_569_840
    assert company_metrics("HDFCBANK", response, ratios, "missing-sid")["price"] is None
    assert company_metrics("HDFCBANK", response, ratios, "missing-sid")["market_cap_crore"] is None


def test_tickertape_chart_payload_normalizes_daily_closes_without_guessing_ohlcv() -> None:
    rows = parse_historical_closes(
        {
            "data": [
                {"date": "2026-01-02", "close": 102.5},
                {"timestamp": 1767225600000, "value": 100.0},
                [1767312000000, 101.25],
                {"date": "2026-01-02", "close": 103.0},
                {"date": "2026-01-03", "close": -1},
            ]
        }
    )

    assert rows == [
        {"Date": "2026-01-01", "Close": 100.0},
        {"Date": "2026-01-02", "Close": 103.0},
    ]


def test_tickertape_chart_normalizes_parallel_date_and_price_arrays() -> None:
    rows = parse_historical_closes(
        {"chart": {"timestamps": [1767225600000, 1767312000000], "values": [100, 105]}}
    )

    assert rows == [
        {"Date": "2026-01-01", "Close": 100.0},
        {"Date": "2026-01-02", "Close": 105.0},
    ]


def test_tickertape_history_arguments_use_resolved_sid_and_utc_range() -> None:
    arguments = build_history_arguments(
        "sid-sky", datetime(2026, 1, 1).date(), datetime(2026, 1, 3).date()
    )

    assert arguments["type"] == "historical"
    assert arguments["historical"]["sids"] == ["sid-sky"]
    assert arguments["historical"]["granularity"] == "1d"
    assert arguments["historical"]["end"] > arguments["historical"]["start"]


def test_tickertape_rejects_unresolved_or_incompatible_tools() -> None:
    with pytest.raises(ValueError, match="missing required read-only tools"):
        validate_tool_schemas([])
    with pytest.raises(ValueError, match="did not resolve"):
        resolved_sids({"results": [{"ticker": "INFY", "sid": "sid-i"}]}, ["TCS"])


def test_tickertape_peer_worker_resolves_sids_and_emits_company_metrics() -> None:
    tools = [
        {"name": "in_resolve_sid_read", "inputSchema": {"type": "object", "properties": {"identifiers": {}, "assetType": {}, "exchange": {}}}},
        {"name": "in_stock_overview_read", "inputSchema": {"type": "object", "properties": {"tickers": {}, "exchange": {}}}},
        {"name": "in_stock_financials_read", "inputSchema": {"type": "object", "properties": {"type": {}, "ratios": {"type": "object", "properties": {"sid": {}}}}}},
    ]

    class FakeTickertapeClient:
        def call_tool(self, name, arguments):
            if name == "in_resolve_sid_read":
                assert arguments["exchange"] == "NSE"
                return {"results": [{"ticker": "INFY", "sid": "sid-i"}]}
            if name == "in_stock_overview_read":
                return {"data": [{"ticker": "INFY", "sid": "sid-i", "price": 1200, "marketCap": {"value": 4_890_580, "unit": "Cr"}}]}
            if name == "in_stock_financials_read":
                assert arguments["ratios"]["sid"] == "sid-i"
                return {"ratios": {"ttmPe": 15.91, "roce": 41.13, "debtEquity": 0.19}}
            raise AssertionError(f"Unexpected Tickertape tool {name}")

    received = []
    worker = TickertapePeerWorker(FakeTickertapeClient(), tools, ["INFY"])
    worker.complete.connect(lambda data, error: received.append((data, error)))
    worker.run()

    assert received[0][0] == {"metrics": {"INFY": {
        "price": 1200,
        "market_cap_crore": 4_890_580,
        "pe": 15.91,
        "roce": 41.13,
        "debt_equity": 0.19,
    }}, "profiles": {"INFY": {}}, "errors": {}}
    assert received[0][1] == ""


def test_tickertape_peer_worker_keeps_quotes_when_one_ticker_ratio_call_fails() -> None:
    tools = [
        {"name": "in_resolve_sid_read", "inputSchema": {"type": "object", "properties": {"identifiers": {}, "assetType": {}, "exchange": {}}}},
        {"name": "in_stock_overview_read", "inputSchema": {"type": "object", "properties": {"tickers": {}, "exchange": {}}}},
        {"name": "in_stock_financials_read", "inputSchema": {"type": "object", "properties": {"type": {}, "ratios": {"type": "object", "properties": {"sid": {}}}}}},
    ]

    class FakeTickertapeClient:
        def call_tool(self, name, arguments):
            if name == "in_resolve_sid_read":
                return {"results": [
                    {"ticker": "INFY", "sid": "sid-i"},
                    {"ticker": "TCS", "sid": "sid-t"},
                ]}
            if name == "in_stock_overview_read":
                symbol = arguments["tickers"][0]
                sid = "sid-i" if symbol == "INFY" else "sid-t"
                return {"data": [{"ticker": symbol, "sid": sid, "price": 1200, "marketCap": {"value": 100, "unit": "Cr"}}]}
            if arguments["ratios"]["sid"] == "sid-t":
                raise RuntimeError("ratio endpoint unavailable")
            return {"ratios": {"ttmPe": 20}}

    received = []
    worker = TickertapePeerWorker(FakeTickertapeClient(), tools, ["INFY", "TCS"])
    worker.complete.connect(lambda data, error: received.append((data, error)))
    worker.run()

    result, error = received[0]
    assert result["metrics"]["INFY"]["price"] == 1200
    assert result["metrics"]["INFY"]["pe"] == 20
    assert result["metrics"]["TCS"]["price"] == 1200
    assert result["metrics"]["TCS"]["pe"] is None
    assert "ratio endpoint unavailable" in result["errors"]["TCS"]
    assert error == ""


def test_tickertape_history_worker_resolves_sid_and_fetches_daily_closes() -> None:
    tools = [
        {"name": "in_resolve_sid_read", "inputSchema": {"type": "object", "properties": {"identifiers": {}, "assetType": {}, "exchange": {}}}},
        {"name": "in_stock_overview_read", "inputSchema": {"type": "object", "properties": {"tickers": {}, "exchange": {}}}},
        {"name": "in_stock_financials_read", "inputSchema": {"type": "object", "properties": {"type": {}, "ratios": {"type": "object", "properties": {"sid": {}}}}}},
        {"name": "in_stock_chart_read", "inputSchema": {"type": "object", "properties": {"type": {}, "historical": {"type": "object", "properties": {"sids": {}}}}}},
    ]

    class FakeTickertapeClient:
        def call_tool(self, name, arguments):
            if name == "in_resolve_sid_read":
                return {"results": [{"ticker": "SKYGOLD", "sid": "sid-sky"}]}
            assert name == "in_stock_chart_read"
            assert arguments["type"] == "historical"
            assert arguments["historical"]["sids"] == ["sid-sky"]
            return {"data": [[1767225600000, 100.0], [1767312000000, 101.0]]}

    received = []
    worker = TickertapeHistoryWorker(
        FakeTickertapeClient(), tools, "SKYGOLD",
        datetime(2026, 1, 1).date(), datetime(2026, 1, 3).date(),
    )
    worker.complete.connect(lambda symbol, history, error: received.append((symbol, history, error)))
    worker.run()

    assert received[0][0] == "SKYGOLD"
    assert received[0][1]["Close"].tolist() == [100.0, 101.0]
    assert received[0][2] == ""


def test_market_cap_uses_explicit_filed_shares_outstanding() -> None:
    snapshot = {
        "financials": [
            {
                "period_kind": "annual",
                "period_end": "2026-03-31",
                "shares_outstanding": 2_000_000,
                "share_capital": 100_000_000,
                "face_value": 10,
            }
        ]
    }

    market_cap, _ = estimate_market_cap_crore(snapshot, 500)

    assert market_cap == 100


def test_market_cap_limitation_identifies_missing_filed_face_value() -> None:
    snapshot = {
        "financials": [
            {
                "period_kind": "annual",
                "period_end": "2026-03-31",
                "share_capital": 135_320_000_000,
                "face_value": None,
            }
        ]
    }

    assert "face value or shares outstanding" in market_cap_data_limitation(snapshot, 1284.7)


def test_announcements_bootstrap_uses_announcements_page() -> None:
    assert EXTERNAL_SERVICES.nse_filings.corporate_announcements_page.endswith(
        "/corporate-filings-announcements"
    )


def test_history_error_formatter_reports_nested_task_group_causes() -> None:
    error = ExceptionGroup(
        "unhandled errors in a TaskGroup",
        [ExceptionGroup("connection group", [ConnectionError("connection reset")])],
    )

    assert format_exception_details(error) == "ConnectionError: connection reset"


def test_history_worker_emits_underlying_task_group_failure(monkeypatch) -> None:
    def fail_history(*_args):
        raise ExceptionGroup(
            "unhandled errors in a TaskGroup", [ConnectionError("connection reset")]
        )

    monkeypatch.setattr("app.ui.fetch_stock_history", fail_history)
    received = []
    worker = HistoryWorker("SKYGOLD", "https://nse.invalid", date(2026, 1, 1), date(2026, 1, 2))
    worker.complete.connect(lambda *args: received.append(args))
    worker.run()

    assert "TaskGroup" not in received[0][-1]
    assert received[0][-1] == "ConnectionError: connection reset"


def test_keyring_token_storage_persists_provider_secrets(monkeypatch) -> None:
    saved: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(
        "app.mcp_oauth.keyring.get_password",
        lambda service, account: saved.get((service, account)),
    )
    monkeypatch.setattr(
        "app.mcp_oauth.keyring.set_password",
        lambda service, account, secret: saved.__setitem__((service, account), secret),
    )
    storage = KeyringTokenStorage("tickertape", "https://mcp.tickertape.in/mcp")
    other_storage = KeyringTokenStorage("tickertape", "https://mcp.tickertape.in/mcp")

    async def verify() -> None:
        await storage.set_tokens(OAuthToken(access_token="access", token_type="Bearer"))
        assert (await other_storage.get_tokens()).access_token == "access"

    from mcp.shared.auth import OAuthToken
    asyncio.run(verify())


def test_research_mcp_scopes_are_read_only() -> None:
    assert EXTERNAL_SERVICES.mcp_scopes["screener"] == "stockscans:read"
    assert EXTERNAL_SERVICES.mcp_scopes["tickertape"] == "market_data"
    assert "portfolio" not in EXTERNAL_SERVICES.mcp_scopes["tickertape"]
    assert "trade" not in EXTERNAL_SERVICES.mcp_scopes["tickertape"]


def test_research_mcp_client_rejects_non_read_only_scopes() -> None:
    with pytest.raises(ValueError, match="read-only"):
        McpOAuthClient(
            "https://mcp.tickertape.in/mcp", "market_data portfolio trade", "tickertape"
        )


def test_one_year_performance_ignores_synthetic_or_insufficient_history() -> None:
    today = pd.Timestamp("2026-06-30")
    dates = pd.bdate_range(end=today, periods=253)
    bars = pd.DataFrame(
        {"Date": dates, "Close": [100.0] * (len(dates) - 1) + [120.0]}
    )

    assert one_year_performance(bars, "NSE history", today) == pytest.approx(20)
    assert one_year_performance(bars, "SYNTHETIC DEMO", today) is None
    assert one_year_performance(bars.iloc[-10:], "NSE history", today) is None


def test_announcement_normalizer_returns_up_to_five_headlines() -> None:
    records = [
        {"an_dt": f"2026-06-{day:02d}", "attchmntText": f"Disclosure {day}"}
        for day in range(1, 8)
    ]
    records.insert(2, {"an_dt": "2026-06-30", "attchmntText": ""})

    announcements = normalize_company_announcements(records)

    assert len(announcements) == 5
    assert announcements[0] == {
        "date": "2026-06-07",
        "headline": "Disclosure 7",
        "industry": "",
        "url": "",
    }


def test_shareholding_xbrl_calculates_promoter_pledge_percentage() -> None:
    filing = b"""<?xml version="1.0"?>
    <xbrl xmlns="http://www.xbrl.org/2003/instance"
          xmlns:xbrldi="http://xbrl.org/2006/xbrldi">
      <context id="promoter"><entity><identifier scheme="x">X</identifier>
        <segment><xbrldi:explicitMember dimension="x:Category">
          x:ShareholdingOfPromoterAndPromoterGroup
        </xbrldi:explicitMember></segment></entity>
        <period><instant>2026-06-30</instant></period>
      </context>
      <NumberOfSharesEncumberedUnderPledged contextRef="promoter">20</NumberOfSharesEncumberedUnderPledged>
      <NumberOfShares contextRef="promoter">100</NumberOfShares>
    </xbrl>"""

    assert parse_shareholding_xbrl(filing) == 20


def test_fundamental_cache_expires_after_24_hours(tmp_path) -> None:
    store = Store(tmp_path / "research.sqlite3")
    fetched_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.save_fundamentals(
        "ABC",
        fetched_at.isoformat(),
        {"schema_version": FUNDAMENTALS_SCHEMA_VERSION, "financials": []},
    )

    assert store.fundamentals_are_fresh(
        "ABC", timedelta(hours=24), now=fetched_at + timedelta(hours=23)
    )
    assert not store.fundamentals_are_fresh(
        "ABC", timedelta(hours=24), now=fetched_at + timedelta(hours=24)
    )


def test_fundamental_cache_invalidates_after_parser_schema_change(tmp_path) -> None:
    store = Store(tmp_path / "research.sqlite3")
    fetched_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.save_fundamentals(
        "ABC",
        fetched_at.isoformat(),
        {"schema_version": FUNDAMENTALS_SCHEMA_VERSION - 1, "financials": []},
    )

    assert not store.fundamentals_are_fresh(
        "ABC", timedelta(hours=24), now=fetched_at + timedelta(hours=1)
    )
