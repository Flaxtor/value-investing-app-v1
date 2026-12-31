from __future__ import annotations

import html
import json
import os
from math import isfinite
from pathlib import Path

import pandas as pd
from PySide6.QtCore import QDate, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QTextDocument
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import (
    QComboBox,
    QCompleter,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFrame,
    QHeaderView,
    QGridLayout,
    QInputDialog,
    QLineEdit,
    QPlainTextEdit,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .ai_research import complete_research_chat
from .engine import (
    KEY_FINANCIAL_RATIOS,
    MISSING_PRINCIPLE_DATA,
    analyze_bars,
    analyze_close_history,
    calculate_key_financial_ratios,
    score_label,
    score_fundamental_principles,
)
from .mcp_client import (
    discover_tools,
    fetch_live_quote,
    fetch_stock_history,
    format_exception_details,
    search_nse_symbols,
)
from .mcp_oauth import McpOAuthClient
from .nse_filings import (
    FUNDAMENTALS_TTL,
    fetch_nse_company_announcements,
    fetch_nse_fundamentals,
)
from .storage import Store
from .tickertape import (
    TICKERTAPE_HISTORY_TOOL,
    build_history_arguments,
    build_resolve_arguments,
    company_metrics,
    company_profile,
    parse_historical_closes,
    parse_statement_table,
    build_statement_calls,
    resolved_sids,
    validate_tool_schemas,
)


PALETTE = {
    "canvas": "#09111f",
    "panel": "#101c2e",
    "panel_light": "#15243a",
    "border": "#24344b",
    "text": "#e6eefb",
    "muted": "#92a4bc",
    "cyan": "#56d5e8",
    "green": "#63d6a5",
    "amber": "#f0bf68",
    "red": "#ff7f87",
}

DISCLAIMER = (
    "Educational research only. Not investment advice, a recommendation, or a price target. "
    "Simulated demo data is not NSE market data."
)

def _safe_ui_float(value: object) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if isfinite(parsed) else None


def market_cap_category(market_cap_crore: float | None) -> str:
    if market_cap_crore is None or not isfinite(market_cap_crore) or market_cap_crore < 0:
        return "Unavailable"
    if market_cap_crore >= 106_346:
        return "Large cap"
    if market_cap_crore >= 33_664:
        return "Mid cap"
    return "Small cap"


def _sector_key(sector: str) -> str:
    normalized = " ".join(sector.casefold().replace("&", "and").split())
    aliases = {
        "it": "information technology",
        "software": "information technology",
        "automobile": "automobiles",
        "auto": "automobiles",
        "pharma": "pharmaceuticals",
    }
    return aliases.get(normalized, normalized)


def _indian_grouping(value: float) -> str:
    digits = str(int(value))
    if len(digits) <= 3:
        return digits
    groups = [digits[-3:]]
    prefix = digits[:-3]
    while prefix:
        groups.insert(0, prefix[-2:])
        prefix = prefix[:-2]
    return ",".join(groups)


def _quote_needs_refresh(entry: tuple[str, dict] | None) -> bool:
    if not entry:
        return True
    received_at = pd.to_datetime(entry[0], utc=True, errors="coerce")
    if pd.isna(received_at):
        return True
    return pd.Timestamp.now(tz="UTC") - received_at > pd.Timedelta(minutes=15)


def _format_market_cap(market_cap_crore: float) -> str:
    if market_cap_crore >= 100_000:
        return f"₹{market_cap_crore / 100_000:,.2f} lakh crore"
    if market_cap_crore >= 1_000:
        return f"₹{market_cap_crore:,.0f} crore"
    if market_cap_crore >= 1:
        return f"₹{market_cap_crore:,.1f} crore"
    return f"₹{market_cap_crore * 100:,.1f} lakh"


def _peer_financial_metrics(
    snapshot: dict | None, price: float | None
) -> tuple[float | None, float | None, float | None, float | None]:
    market_cap, _ = estimate_market_cap_crore(snapshot, price)
    if not snapshot:
        return market_cap, None, None, None
    annual = [
        row for row in snapshot.get("financials", [])
        if isinstance(row, dict)
        and row.get("period_kind") == "annual"
        and (row.get("period_days") is None or _safe_ui_float(row.get("period_days")) is None
             or float(row["period_days"]) >= 250)
    ]
    annual.sort(key=lambda row: str(row.get("period_end", "")))
    if not annual:
        return market_cap, None, None, None
    latest = annual[-1]
    eps = _safe_ui_float(latest.get("eps"))
    pe = price / eps if price and price > 0 and eps and eps > 0 else None
    equity = _safe_ui_float(latest.get("equity"))
    debt = _safe_ui_float(latest.get("total_debt"))
    pbt = _safe_ui_float(latest.get("profit_before_tax"))
    finance_costs = _safe_ui_float(latest.get("interest_expense"))
    capital_employed = (equity or 0) + (debt or 0)
    roce = (
        (pbt + abs(finance_costs)) / capital_employed * 100
        if pbt is not None
        and finance_costs is not None
        and equity is not None
        and debt is not None
        and capital_employed > 0
        else None
    )
    debt_equity = debt / equity if debt is not None and equity is not None and equity > 0 else None
    return market_cap, pe, roce, debt_equity


def _search_company_details(result: dict, symbol: str) -> dict[str, str]:
    def first_text(*keys: str) -> str:
        for key in keys:
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    return {
        "symbol": symbol,
        "name": first_text("name", "companyName", "company_name", "company") or symbol,
        "sector": first_text(
            "sector", "sectorName", "sector_name", "industry", "industryName", "industry_name"
        ) or "NSE-listed · sector unavailable",
    }


def estimate_market_cap_crore(
    snapshot: dict | None, price: float | None
) -> tuple[float | None, str | None]:
    safe_price = _safe_ui_float(price)
    if not snapshot or safe_price is None or safe_price <= 0:
        return None, None
    annual = [
        row for row in snapshot.get("financials", [])
        if isinstance(row, dict) and row.get("period_kind") == "annual"
    ]
    annual.sort(key=lambda row: str(row.get("period_end", "")))
    if not annual:
        return None, None
    latest = annual[-1]
    shares = _safe_ui_float(latest.get("shares_outstanding"))
    if shares is None or shares <= 0:
        share_capital = _safe_ui_float(latest.get("share_capital"))
        face_value = _safe_ui_float(latest.get("face_value"))
        if (
            share_capital is None
            or face_value is None
            or share_capital <= 0
            or face_value <= 0
        ):
            return None, None
        shares = share_capital / face_value
    market_cap_crore = safe_price * shares / 10_000_000
    if not isfinite(market_cap_crore):
        return None, None
    return market_cap_crore, str(latest.get("period_end", ""))


def market_cap_data_limitation(snapshot: dict | None, price: float | None) -> str:
    safe_price = _safe_ui_float(price)
    if safe_price is None or safe_price <= 0:
        return "A real NSE price is required. Fetch a quote or real price history; demo prices are excluded."
    annual = [
        row for row in (snapshot or {}).get("financials", [])
        if isinstance(row, dict) and row.get("period_kind") == "annual"
    ]
    annual.sort(key=lambda row: str(row.get("period_end", "")))
    if not annual:
        return "No annual NSE filing is available. Refresh filings to check again."
    latest = annual[-1]
    period = str(latest.get("period_end", ""))
    year = period[:4] if period else "latest"
    share_capital = _safe_ui_float(latest.get("share_capital"))
    if share_capital is None or share_capital <= 0:
        return f"The FY {year} filing does not report valid paid-up share capital. Refresh filings to check again."
    face_value = _safe_ui_float(latest.get("face_value"))
    if face_value is None or face_value <= 0:
        return (
            f"The FY {year} filing reports paid-up capital but not face value or shares outstanding. "
            "Market cap is not estimated without that data."
        )
    return f"The FY {year} share data is invalid or incomplete; market cap cannot be estimated safely."


def one_year_performance(
    bars: pd.DataFrame, source: str | None, today: pd.Timestamp | None = None
) -> float | None:
    if bars.empty or (source or "").casefold().startswith("synthetic"):
        return None
    dates = pd.to_datetime(bars["Date"], errors="coerce")
    closes = pd.to_numeric(bars["Close"], errors="coerce")
    valid = pd.DataFrame({"Date": dates, "Close": closes}).dropna()
    valid = valid[valid["Close"] > 0]
    reference_date = today or pd.Timestamp.now().normalize()
    valid = valid[
        (valid["Date"] <= reference_date)
        & (valid["Date"] >= reference_date - pd.Timedelta(days=365))
    ].sort_values("Date")
    if (
        len(valid) < 2
        or (reference_date - valid["Date"].iloc[-1]).days > 7
        or (valid["Date"].iloc[-1] - valid["Date"].iloc[0]).days < 350
    ):
        return None
    initial = float(valid["Close"].iloc[0])
    final = float(valid["Close"].iloc[-1])
    if initial <= 0:
        return None
    return (final / initial - 1) * 100


RATING_GUIDANCE = {
    "Value": (
        "Listed evidence 80%: valuation 30%, quality 20%, earnings/cash 15%, governance 15%. "
        "Supporting evidence 20%: ownership 5%, policy/macro 10%, technical 5%. "
        "Uses P/E, P/B, ROE, cash conversion, pledge and drawdown proxies. Cautions include "
        "earnings contraction, weak cash conversion and high leverage. EV/EBITDA, DCF and "
        "intrinsic value are not modeled."
    ),
    "Momentum": (
        "Listed evidence 85%: trend/relative strength 35%, revisions/catalysts 20%, volume 15%, "
        "volatility/risk 15%. Supporting evidence 15%: business quality 5%, governance red flags "
        "5%, policy/macro 5%. The app currently measures price trend, volume and risk (65%); "
        "earnings revisions, catalysts and benchmark-relative strength are unavailable."
    ),
    "Growth": (
        "Listed evidence 80%: revenue/EPS durability 30%, reinvestment runway 20%, market share/TAM "
        "15%, management execution 15%. Supporting evidence 20%: valuation 10%, governance/red flags "
        "5%, ownership 5%. Uses historical revenue/EPS CAGR, ROE, FCF and earnings consistency; "
        "TAM, market share and guidance execution are not inferred. Historical contraction is a caution."
    ),
    "Quality": (
        "Listed evidence 85%: ROCE/ROE 25%, cash conversion 20%, moat 20%, governance 20%. "
        "Supporting evidence 15%: valuation 5%, ownership 5%, news/policy 5%. Uses ROE, cash "
        "conversion and pledge disclosure as proxies; moat and governance quality are not inferred. "
        "Weak cash conversion or leverage-driven ROE is flagged."
    ),
    "GARP": (
        "Listed evidence 85%: growth 25%, valuation 25%, quality 20%, guidance/revisions 15%. "
        "Supporting evidence 15%: governance/red flags 5%, ownership 5%, technical 5%. Uses EPS CAGR, "
        "P/E, PEG, ROE and cash conversion; historical EPS CAGR substitutes for unavailable forward "
        "growth. Non-positive EPS growth is flagged as a PEG caution."
    ),
    "Dividend / Income": (
        "Listed evidence 90%: dividend sustainability 30%, FCF 25%, balance sheet 20%, dividend "
        "growth/history 15%. Supporting evidence 10%: governance 5%, policy/macro 5%. Uses payout, "
        "yield, cash-flow coverage and debt/equity when filings support them. Unsustainable payout "
        "or inadequate FCF coverage is flagged."
    ),
    "Contrarian": (
        "Listed evidence 90%: valuation dislocation 25%, solvency 20%, catalyst 20%, sentiment/drawdown "
        "15%, governance 10%. Supporting evidence 10%: ownership/insider activity 5%, news 5%. Uses "
        "P/E, P/B, debt/equity, earnings recovery, drawdown and pledge proxies. Catalyst and sentiment "
        "evidence are not inferred when unavailable."
    ),
}


class AIChatWorker(QThread):
    complete = Signal(str, str)

    def __init__(
        self,
        provider: str,
        api_key: str,
        endpoint: str,
        model: str,
        messages: list[dict[str, str]],
        parent=None,
    ):
        super().__init__(parent)
        self.provider = provider
        self.api_key = api_key
        self.endpoint = endpoint
        self.model = model
        self.messages = messages

    def run(self) -> None:
        try:
            answer = complete_research_chat(
                self.provider, self.api_key, self.endpoint, self.model, self.messages
            )
            self.complete.emit(answer, "")
        except Exception as error:
            self.complete.emit("", f"{type(error).__name__}: {error}")


class AIChatDialog(QDialog):
    def __init__(
        self, parent, provider: str, api_key: str, endpoint: str, model: str, context: str
    ):
        super().__init__(parent)
        self.setWindowTitle("AI research chat")
        self.resize(720, 560)
        self.provider = provider
        self.api_key = api_key
        self.endpoint = endpoint
        self.model = model
        self.context = context
        self.messages = [
            {
                "role": "system",
                "content": (
                    "You are an educational stock-research assistant. Use only the supplied "
                    "research context and clearly say when information is missing. Do not give "
                    "personalized investment advice, guarantees, or buy/sell instructions. "
                    "Distinguish reported facts from interpretation.\n\nResearch context:\n" + context
                ),
            }
        ]
        self.worker: AIChatWorker | None = None
        self.request_pending = False
        layout = QVBoxLayout(self)
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setPlaceholderText("Ask a question about the selected company's cached research.")
        layout.addWidget(self.transcript, 1)
        self.status = QLabel(f"Provider: {provider} · Model: {model} · {endpoint}")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        self.question = QLineEdit()
        self.question.setPlaceholderText("Ask a research question…")
        self.send_button = QPushButton("Send")
        row.addWidget(self.question, 1)
        row.addWidget(self.send_button)
        layout.addLayout(row)
        self.send_button.clicked.connect(self.send_question)
        self.question.returnPressed.connect(self.send_question)

    def send_question(self) -> None:
        question = self.question.text().strip()
        if not question or self.request_pending:
            return
        self.request_pending = True
        self.question.clear()
        self.messages.append({"role": "user", "content": question})
        self.transcript.appendPlainText(f"You: {question}\n")
        self.status.setText("Waiting for AI provider…")
        self.send_button.setEnabled(False)
        parent_window = self.parent()
        self.worker = AIChatWorker(
            self.provider,
            self.api_key,
            self.endpoint,
            self.model,
            list(self.messages),
            parent_window,
        )
        parent_window.ai_chat_workers.append(self.worker)
        self.worker.complete.connect(self.response_received)
        self.worker.finished.connect(
            lambda current_worker=self.worker, window=parent_window:
            window._ai_chat_worker_finished(current_worker)
        )
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.start()

    def response_received(self, answer: str, error: str) -> None:
        self.request_pending = False
        self.send_button.setEnabled(True)
        if error:
            self.transcript.appendPlainText(f"Request failed: {error}\n")
            self.status.setText("AI request failed. Check the key, model, provider endpoint, and network.")
            if self.messages and self.messages[-1]["role"] == "user":
                self.messages.pop()
            return
        self.messages.append({"role": "assistant", "content": answer})
        self.transcript.appendPlainText(f"AI: {answer}\n")
        self.status.setText("Response received. AI output may be incomplete or incorrect; verify facts against source data.")


class DiscoveryWorker(QThread):
    complete = Signal(dict, dict)

    def __init__(self, store: Store, endpoints: dict[str, str]):
        super().__init__()
        self.store = store
        self.endpoints = endpoints

    def run(self) -> None:
        discovered: dict[str, list[dict]] = {}
        errors: dict[str, str] = {}
        for server_name, endpoint in self.endpoints.items():
            if not endpoint:
                continue
            try:
                timestamp, tools = discover_tools(endpoint)
                self.store.save_catalogue(server_name, endpoint, tools, timestamp)
                discovered[server_name] = tools
            except Exception as error:
                errors[server_name] = f"{type(error).__name__}: {error}"
        self.complete.emit(discovered, errors)


class ResearchProviderWorker(QThread):
    complete = Signal(str, str, object, str)

    def __init__(self, store: Store, provider: str, client: McpOAuthClient):
        super().__init__()
        self.store = store
        self.provider = provider
        self.client = client

    def run(self) -> None:
        try:
            timestamp, tools = self.client.discover()
            self.store.save_catalogue(
                self.provider, self.client.endpoint, tools, timestamp
            )
            self.complete.emit(self.provider, timestamp, tools, "")
        except Exception as error:
            self.complete.emit(
                self.provider, "", None, f"{type(error).__name__}: {error}"
            )


class TickertapePeerWorker(QThread):
    complete = Signal(object, str)

    def __init__(
        self,
        client: McpOAuthClient,
        tools: list[dict],
        symbols: list[str],
        statement_symbol: str | None = None,
    ):
        super().__init__()
        self.client = client
        self.tools = tools
        self.symbols = symbols
        self.statement_symbol = statement_symbol

    def run(self) -> None:
        try:
            validate_tool_schemas(self.tools)
            resolved = self.client.call_tool(
                "in_resolve_sid_read", build_resolve_arguments(self.symbols, self.tools)
            )
            sids = resolved_sids(resolved, self.symbols, require_all=False)
            errors: dict[str, str] = {}
            metrics: dict[str, dict[str, float | None]] = {}
            profiles: dict[str, dict[str, str]] = {}
            statements: dict[str, dict[str, object]] = {}
            statement_errors: dict[str, str] = {}
            for symbol in self.symbols:
                sid = sids.get(symbol)
                if sid is None:
                    errors[symbol] = "Tickertape could not resolve this NSE ticker to a stock SID."
                    continue
                overview: dict = {}
                ratios: dict = {}
                try:
                    overview = self.client.call_tool(
                        "in_stock_overview_read",
                        {"tickers": [symbol], "exchange": "NSE"},
                    )
                except Exception as error:
                    errors[symbol] = f"Overview: {type(error).__name__}: {error}"
                try:
                    ratios = self.client.call_tool(
                        "in_stock_financials_read",
                        {"type": "ratios", "ratios": {"sid": sid}},
                    )
                except Exception as error:
                    prior = errors.get(symbol, "")
                    errors[symbol] = "; ".join(
                        part for part in (prior, f"Ratios: {type(error).__name__}: {error}")
                        if part
                    )
                profiles[symbol] = company_profile(symbol, overview, sid)
                company_data = company_metrics(symbol, overview, ratios, sid)
                metrics[symbol] = company_data
                if symbol == self.statement_symbol:
                    statement_keys = ("income_annual", "income_interim", "balance", "cashflow")
                    try:
                        statement_calls = build_statement_calls(sid, self.tools)
                    except Exception as error:
                        statement_calls = []
                        statement_errors[symbol] = f"Statements: {type(error).__name__}: {error}"
                    for statement_key, tool_call in zip(statement_keys, statement_calls):
                        try:
                            statements.setdefault(symbol, {})[statement_key] = self.client.call_tool(*tool_call)
                        except Exception as error:
                            statement_errors[symbol] = "; ".join(
                                part for part in (
                                    statement_errors.get(symbol, ""),
                                    f"{statement_key}: {type(error).__name__}: {error}",
                                ) if part
                            )
                if not any(value is not None for value in company_data.values()):
                    errors.setdefault(
                        symbol,
                        "Tickertape returned no recognized quote, market-cap, or ratio fields.",
                    )
            result = {"metrics": metrics, "profiles": profiles, "errors": errors}
            if self.statement_symbol:
                result["statements"] = statements
                result["statement_errors"] = statement_errors
            if not metrics:
                details = "; ".join(
                    f"{symbol}: {message}" for symbol, message in errors.items()
                )
                self.complete.emit(result, details or "Tickertape returned no company data.")
            else:
                self.complete.emit(result, "")
        except Exception as error:
            self.complete.emit(None, f"{type(error).__name__}: {error}")


class TickertapeHistoryWorker(QThread):
    complete = Signal(str, object, str)

    def __init__(
        self,
        client: McpOAuthClient,
        tools: list[dict],
        symbol: str,
        start_date,
        end_date,
    ):
        super().__init__()
        self.client = client
        self.tools = tools
        self.symbol = symbol
        self.start_date = start_date
        self.end_date = end_date

    def run(self) -> None:
        try:
            validate_tool_schemas(self.tools)
            if not any(tool.get("name") == TICKERTAPE_HISTORY_TOOL for tool in self.tools):
                raise ValueError("Tickertape historical daily-close chart tool is unavailable.")
            resolved = self.client.call_tool(
                "in_resolve_sid_read",
                build_resolve_arguments([self.symbol], self.tools),
            )
            sid = resolved_sids(resolved, [self.symbol])[self.symbol]
            arguments = build_history_arguments(sid, self.start_date, self.end_date)
            payload = self.client.call_tool(TICKERTAPE_HISTORY_TOOL, arguments)
            rows = [
                row for row in parse_historical_closes(payload)
                if self.start_date.isoformat() <= str(row["Date"]) <= self.end_date.isoformat()
            ]
            if not rows:
                raise ValueError(
                    f"Tickertape returned no valid daily closing prices for {self.symbol}."
                )
            self.complete.emit(self.symbol, pd.DataFrame(rows), "")
        except Exception as error:
            self.complete.emit(
                self.symbol, None, f"{type(error).__name__}: {error}"
            )


class HistoryWorker(QThread):
    complete = Signal(str, object, object, object, str, str, str)

    def __init__(self, symbol: str, endpoint: str, start_date, end_date):
        super().__init__()
        self.symbol = symbol
        self.endpoint = endpoint
        self.start_date = start_date
        self.end_date = end_date

    def run(self) -> None:
        try:
            timestamp, bars, actions, tools, source = fetch_stock_history(
                self.endpoint, self.symbol, self.start_date, self.end_date
            )
            self.complete.emit(
                self.symbol, bars, actions, tools, timestamp, source, ""
            )
        except Exception as error:
            self.complete.emit(
                self.symbol, None, None, None, "", "", format_exception_details(error)
            )


class QuoteWorker(QThread):
    complete = Signal(str, object, object, str, str)

    def __init__(self, symbol: str, endpoint: str):
        super().__init__()
        self.symbol = symbol
        self.endpoint = endpoint

    def run(self) -> None:
        try:
            received_at, quote, tools = fetch_live_quote(self.endpoint, self.symbol)
            self.complete.emit(self.symbol, quote, tools, received_at, "")
        except Exception as error:
            self.complete.emit(
                self.symbol, None, None, "", f"{type(error).__name__}: {error}"
            )


class SymbolSearchWorker(QThread):
    complete = Signal(str, object, str)

    def __init__(self, query: str, endpoint: str):
        super().__init__()
        self.query = query
        self.endpoint = endpoint

    def run(self) -> None:
        try:
            results = search_nse_symbols(self.endpoint, self.query)
            self.complete.emit(self.query, results, "")
        except Exception as error:
            self.complete.emit(
                self.query, [], f"{type(error).__name__}: {error}"
            )


class FundamentalsWorker(QThread):
    complete = Signal(str, object, str)

    def __init__(self, symbol: str):
        super().__init__()
        self.symbol = symbol

    def run(self) -> None:
        try:
            snapshot = fetch_nse_fundamentals(self.symbol)
            self.complete.emit(self.symbol, snapshot, "")
        except (RuntimeError, ValueError) as error:
            self.complete.emit(self.symbol, None, str(error))


class CompanyEventsWorker(QThread):
    complete = Signal(str, object, str)

    def __init__(self, symbol: str):
        super().__init__()
        self.symbol = symbol

    def run(self) -> None:
        try:
            events = fetch_nse_company_announcements(self.symbol)
            self.complete.emit(self.symbol, events, "")
        except (RuntimeError, ValueError) as error:
            self.complete.emit(self.symbol, [], str(error))


class PriceChart(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._bars = pd.DataFrame()
        self._label = "Price history"

    def set_series(self, bars: pd.DataFrame, label: str) -> None:
        self._bars = bars.tail(252).copy()
        self._bars["Date"] = pd.to_datetime(self._bars["Date"])
        self._label = label
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), PALETTE["panel"])
        painter.setPen(PALETTE["muted"])
        painter.drawText(16, 24, self._label)
        if self._bars.empty:
            painter.drawText(16, 54, "No price history available")
            painter.end()
            return

        left, right, top, bottom = 54, self.width() - 18, 42, self.height() - 30
        width, height = right - left, bottom - top
        series = self._bars["Close"].astype(float).to_numpy()
        minimum, maximum = float(series.min()), float(series.max())
        if maximum == minimum:
            maximum += 1
        for step in range(5):
            y = top + height * step / 4
            painter.setPen(QPen(QColor(PALETTE["border"]), 1))
            painter.drawLine(left, int(y), right, int(y))
            value = maximum - (maximum - minimum) * step / 4
            painter.setPen(PALETTE["muted"])
            painter.drawText(4, int(y + 4), f"{value:,.0f}")

        path = QPainterPath()
        for index, value in enumerate(series):
            x = left + width * index / max(len(series) - 1, 1)
            y = top + height * (maximum - value) / (maximum - minimum)
            if index == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        painter.setPen(QPen(QColor(PALETTE["cyan"]), 2))
        painter.drawPath(path)

        if len(series) >= 50:
            sma = pd.Series(series).rolling(50, min_periods=50).mean().dropna().to_numpy()
            sma_path = QPainterPath()
            offset = len(series) - len(sma)
            for index, value in enumerate(sma):
                x = left + width * (index + offset) / max(len(series) - 1, 1)
                y = top + height * (maximum - value) / (maximum - minimum)
                if index == 0:
                    sma_path.moveTo(x, y)
                else:
                    sma_path.lineTo(x, y)
            painter.setPen(QPen(QColor(PALETTE["amber"]), 1.5, Qt.PenStyle.DashLine))
            painter.drawPath(sma_path)
        painter.setPen(PALETTE["muted"])
        painter.drawText(left, self.height() - 8, self._bars["Date"].iloc[0].strftime("%d %b %Y"))
        painter.drawText(right - 78, self.height() - 8, self._bars["Date"].iloc[-1].strftime("%d %b %Y"))
        painter.end()


def card(title: str, value: str = "", subtitle: str = "") -> tuple[QFrame, QLabel, QLabel]:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(6)
    heading = QLabel(title.upper())
    heading.setObjectName("eyebrow")
    main = QLabel(value)
    main.setObjectName("cardValue")
    main.setWordWrap(True)
    detail = QLabel(subtitle)
    detail.setObjectName("muted")
    detail.setWordWrap(True)
    layout.addWidget(heading)
    layout.addWidget(main)
    layout.addWidget(detail)
    layout.addStretch(1)
    return frame, main, detail


class BrandMark(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(60, 60)
        self.setAccessibleName("AIVA logo")
        self.setToolTip("AIVA — AI for Value Investing")

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(PALETTE["panel_light"]))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)

        for x, height, color in (
            (13, 10, PALETTE["green"]),
            (23, 17, PALETTE["cyan"]),
            (33, 24, PALETTE["green"]),
            (43, 32, PALETTE["cyan"]),
        ):
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(x, 47 - height, 5, height, 2, 2)

        trend = QPainterPath()
        trend.moveTo(10, 40)
        trend.lineTo(22, 33)
        trend.lineTo(31, 35)
        trend.lineTo(48, 17)
        painter.setPen(
            QPen(
                QColor(PALETTE["text"]),
                2.4,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        painter.drawPath(trend)
        painter.drawLine(48, 17, 40, 19)
        painter.drawLine(48, 17, 46, 25)
        painter.end()


class MainWindow(QMainWindow):
    def __init__(
        self,
        store: Store,
        universe: list[dict[str, str]],
        endpoints: dict[str, str],
        mcp_scopes: dict[str, str] | None = None,
    ):
        super().__init__()
        self.store = store
        self.universe = universe
        self.endpoints = endpoints
        self.mcp_scopes = mcp_scopes or {}
        self.oauth_clients = {
            name: McpOAuthClient(endpoints[name], self.mcp_scopes[name], name)
            for name in ("screener", "tickertape")
            if endpoints.get(name) and self.mcp_scopes.get(name)
        }
        self.research_provider_workers: dict[str, ResearchProviderWorker] = {}
        self.research_provider_tools: dict[str, list[dict]] = {}
        self.research_provider_errors: dict[str, str] = {}
        self.history_tools_available = False
        self.quote_tools_available = False
        self.search_tools_available = False
        self.company_by_symbol = {company["symbol"]: company for company in universe}
        self.current_symbol = universe[0]["symbol"]
        self.search_workers: list[SymbolSearchWorker] = []
        self.fundamental_workers: dict[str, FundamentalsWorker] = {}
        self.fundamentals_errors: dict[str, str] = {}
        self.peer_quote_workers: dict[str, QuoteWorker] = {}
        self.peer_quote_errors: dict[str, str] = {}
        self.tickertape_connected = False
        self.tickertape_tools: list[dict] = []
        self.tickertape_data: dict[str, dict[str, float | None]] = {}
        self.tickertape_financial_statements: dict[str, dict[str, object]] = {}
        self.tickertape_statement_errors: dict[str, str] = {}
        self.tickertape_workers: dict[str, TickertapePeerWorker] = {}
        self.tickertape_errors: dict[str, str] = {}
        self.tickertape_history: dict[str, pd.DataFrame] = {}
        self.tickertape_history_workers: dict[str, TickertapeHistoryWorker] = {}
        self.tickertape_history_errors: dict[str, str] = {}
        self.history_errors: dict[str, str] = {}
        self.automatic_history_symbols: set[str] = set()
        self.company_event_workers: dict[str, CompanyEventsWorker] = {}
        self.company_events: dict[str, list[dict[str, str]]] = {}
        self.company_event_errors: dict[str, str] = {}
        self.current_principle_scores: dict[str, dict[str, object]] = {}
        self._last_search_query = ""
        self._updating_range = False
        self.ai_api_key = os.environ.get("AIVA_AI_API_KEY", "")
        self.ai_data_sharing_confirmed: set[str] = set()
        self.ai_chat_workers: list[AIChatWorker] = []
        self.setWindowTitle("AIVA — AI for Value Investing | NSE research")
        self.resize(1400, 940)
        self.setMinimumSize(1024, 720)
        self.setStyleSheet(self.stylesheet())

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(20, 16, 20, 20)
        root.setSpacing(12)
        scroll.setWidget(content)
        self.setCentralWidget(scroll)

        header = QHBoxLayout()
        header.setSpacing(14)
        header.addWidget(BrandMark())
        brand = QVBoxLayout()
        brand.setSpacing(3)
        title = QLabel("AIVA")
        title.setObjectName("pageTitle")
        subtitle = QLabel("AI for Value Investing  ·  Evidence-led NSE research")
        subtitle.setObjectName("muted")
        brand.addWidget(title)
        brand.addWidget(subtitle)
        header.addLayout(brand)
        header.addStretch(1)
        self.connection_status = QLabel("MCP discovery pending")
        self.connection_status.setObjectName("statusPill")
        header.addWidget(self.connection_status)
        root.addLayout(header)

        disclaimer = QLabel(DISCLAIMER)
        disclaimer.setObjectName("disclaimer")
        disclaimer.setWordWrap(True)
        root.addWidget(disclaimer)

        controls = QHBoxLayout()
        self.company_picker = QComboBox()
        self.company_picker.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.company_picker.setMinimumContentsLength(20)
        self.company_picker.setMinimumWidth(260)
        self.company_picker.setEditable(True)
        self.company_picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for company in universe:
            self.company_picker.addItem(
                f'{company["symbol"]}  ·  {company["name"]}', company["symbol"]
            )
        completer = QCompleter(self.company_picker.model(), self.company_picker)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.company_picker.setCompleter(completer)
        self.company_picker.setToolTip(
            "Type a company name or NSE symbol. Search results come from NSE; "
            "the NSE search service returns symbols, while configured companies also show full names."
        )
        self.as_of_label = QLabel("")
        self.as_of_label.setObjectName("muted")
        self.as_of_label.setWordWrap(True)
        controls.addWidget(self.company_picker)
        controls.addWidget(self.as_of_label, 1)
        root.addLayout(controls)

        self.search_hint = QLabel(
            "Type a company name or NSE symbol to see local and NSE suggestions."
        )
        self.search_hint.setObjectName("muted")
        self.search_hint.setWordWrap(True)
        root.addWidget(self.search_hint)

        range_row = QHBoxLayout()
        range_row.addWidget(QLabel("History range"))
        self.range_picker = QComboBox()
        self.range_picker.addItem("1 month", 1)
        self.range_picker.addItem("3 months", 3)
        self.range_picker.addItem("6 months", 6)
        self.range_picker.addItem("1 year", 12)
        self.range_picker.addItem("3 years", 36)
        self.range_picker.addItem("5 years", 60)
        self.range_picker.addItem("Custom dates", None)
        self.range_picker.setCurrentIndex(5)
        range_row.addWidget(self.range_picker)
        self.start_date = QDateEdit()
        self.start_date.setCalendarPopup(True)
        self.start_date.setDisplayFormat("yyyy-MM-dd")
        self.end_date = QDateEdit()
        self.end_date.setCalendarPopup(True)
        self.end_date.setDisplayFormat("yyyy-MM-dd")
        today = QDate.currentDate()
        earliest = today.addYears(-5)
        for date_edit in (self.start_date, self.end_date):
            date_edit.setMinimumDate(earliest)
            date_edit.setMaximumDate(today)
        self.start_date.setDate(earliest)
        self.end_date.setDate(today)
        range_row.addWidget(QLabel("From"))
        range_row.addWidget(self.start_date)
        range_row.addWidget(QLabel("To"))
        range_row.addWidget(self.end_date)
        root.addLayout(range_row)

        data_actions = QGridLayout()
        data_actions.setHorizontalSpacing(8)
        data_actions.setVerticalSpacing(8)
        self.fetch_button = QPushButton("Fetch NSE history")
        self.fetch_button.setObjectName("primaryAction")
        self.fetch_button.setEnabled(False)
        self.quote_button = QPushButton("Refresh NSE quote")
        self.quote_button.setEnabled(False)
        self.export_button = QPushButton("Export analysis CSV")
        self.export_pdf_button = QPushButton("Export research PDF")
        self.watchlist_button = QPushButton("View / manage watchlist")
        self.alert_button = QPushButton("View / manage alerts")
        self.portfolio_button = QPushButton("View / manage portfolios")
        self.ai_chat_button = QPushButton("AI research chat")
        self.refresh_fundamentals_button = QPushButton("Refresh NSE filings")
        self.ratio_button = QPushButton("Key ratios")
        self.ratio_button.setToolTip("Open the annual financial-ratio comparison window.")
        action_buttons = (
            self.fetch_button,
            self.quote_button,
            self.refresh_fundamentals_button,
            self.export_button,
            self.export_pdf_button,
            self.watchlist_button,
            self.alert_button,
            self.portfolio_button,
            self.ai_chat_button,
            self.ratio_button,
        )
        for index, button in enumerate(action_buttons):
            button.setMinimumHeight(44)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            data_actions.addWidget(button, index // 4, index % 4)
        root.addLayout(data_actions)

        provider_row = QHBoxLayout()
        provider_title = QLabel("Research sources")
        provider_title.setObjectName("eyebrow")
        provider_row.addWidget(provider_title)
        self.tickertape_connect_button = QPushButton("Connect Tickertape")
        self.discover_button = QPushButton("Rediscover MCP tools")
        self.tickertape_connect_button.setMinimumHeight(36)
        self.discover_button.setMinimumHeight(36)
        self.tickertape_connect_button.setEnabled("tickertape" in self.oauth_clients)
        provider_row.addWidget(self.tickertape_connect_button)
        provider_row.addWidget(self.discover_button)
        self.provider_status = QLabel(
            "Optional sources; authorize read-only access to discover their tools."
        )
        self.provider_status.setObjectName("muted")
        self.provider_status.setWordWrap(True)
        provider_row.addWidget(self.provider_status, 1)
        root.addLayout(provider_row)

        self.quote_label = QLabel("")
        self.quote_label.setObjectName("muted")
        self.quote_label.setWordWrap(True)
        root.addWidget(self.quote_label)
        self.fundamentals_status = QLabel("")
        self.fundamentals_status.setObjectName("muted")
        self.fundamentals_status.setWordWrap(True)
        root.addWidget(self.fundamentals_status)

        insights_row = QHBoxLayout()
        insights_row.setSpacing(10)
        size_frame = QFrame()
        size_frame.setObjectName("card")
        size_frame.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        size_layout = QVBoxLayout(size_frame)
        size_layout.setContentsMargins(12, 10, 12, 10)
        size_heading = QLabel("COMPANY SIZE")
        size_heading.setObjectName("eyebrow")
        self.company_size_value = QLabel("Unavailable")
        self.company_size_value.setObjectName("cardValue")
        self.company_size_market_value = QLabel("Market value unavailable")
        self.company_size_market_value.setObjectName("muted")
        self.company_size_detail = QLabel(
            "Market cap requires a live/cached price and filed share capital."
        )
        self.company_size_detail.setObjectName("muted")
        self.company_size_detail.setWordWrap(True)
        size_layout.addWidget(size_heading)
        size_layout.addWidget(self.company_size_value)
        size_layout.addWidget(self.company_size_market_value)
        size_layout.addWidget(self.company_size_detail)
        insights_row.addWidget(size_frame, 1)

        news_frame = QFrame()
        news_frame.setObjectName("card")
        news_frame.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        news_layout = QVBoxLayout(news_frame)
        news_layout.setContentsMargins(12, 10, 12, 10)
        news_heading_row = QHBoxLayout()
        news_heading = QLabel("LATEST NEWS & EVENTS · TOP 5")
        news_heading.setObjectName("eyebrow")
        self.refresh_events_button = QPushButton("Refresh")
        self.refresh_events_button.setMinimumSize(74, 30)
        self.refresh_events_button.setMaximumHeight(30)
        news_heading_row.addWidget(news_heading)
        news_heading_row.addStretch(1)
        news_heading_row.addWidget(self.refresh_events_button)
        news_layout.addLayout(news_heading_row)
        self.company_events_list = QListWidget()
        self.company_events_list.setWordWrap(True)
        self.company_events_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.company_events_list.setMinimumHeight(145)
        self.company_events_list.setMaximumHeight(190)
        self.company_events_list.setToolTip(
            "Latest company disclosures from NSE corporate announcements; this is not general media coverage."
        )
        news_layout.addWidget(self.company_events_list)
        insights_row.addWidget(news_frame, 2)

        peers_frame = QFrame()
        peers_frame.setObjectName("card")
        peers_frame.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        peers_layout = QVBoxLayout(peers_frame)
        peers_layout.setContentsMargins(12, 10, 12, 10)
        peers_heading = QLabel("SECTOR PEERS · NSE FUNDAMENTALS")
        peers_heading.setObjectName("eyebrow")
        peers_layout.addWidget(peers_heading)
        self.peers_table = QTableWidget(0, 5)
        self.peers_table.setHorizontalHeaderLabels(["Name", "M.Cap", "P/E", "ROCE", "D/E"])
        for column, tooltip in enumerate((
            "NSE-listed company symbol.",
            "Estimated market capitalization in crore rupees: latest real price × filed shares.",
            "Latest annual filed EPS-based price/earnings ratio.",
            "FY ROCE proxy: (profit before tax + finance costs) ÷ (equity + debt). Shown only when all inputs are filed.",
            "Latest annual total debt ÷ equity.",
        )):
            self.peers_table.horizontalHeaderItem(column).setToolTip(tooltip)
        self.peers_table.verticalHeader().setVisible(False)
        self.peers_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.peers_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.peers_table.setMinimumHeight(145)
        self.peers_table.setMaximumHeight(190)
        self.peers_table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.peers_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        for column, width in ((1, 92), (2, 54), (3, 68), (4, 50)):
            self.peers_table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.Fixed
            )
            self.peers_table.setColumnWidth(column, width)
        peers_layout.addWidget(self.peers_table)
        self.peers_note = QLabel("Peer market data and financial ratios are loaded from NSE; missing fields remain unavailable.")
        self.peers_note.setObjectName("muted")
        self.peers_note.setWordWrap(True)
        peers_layout.addWidget(self.peers_note)
        insights_row.addWidget(peers_frame, 2)
        root.addLayout(insights_row)

        ratio_frame = QFrame()
        ratio_frame.setObjectName("card")
        ratio_layout = QVBoxLayout(ratio_frame)
        ratio_layout.setContentsMargins(16, 14, 16, 14)
        ratio_layout.setSpacing(8)
        rating_title = QLabel("Investing technique ratings · out of 10")
        rating_title.setObjectName("sectionTitle")
        rating_note = QLabel(
            "Evidence-based scores from available company data; each technique is assessed independently. Hover for parameters and limitations."
        )
        rating_note.setObjectName("muted")
        rating_note.setWordWrap(True)
        ratio_layout.addWidget(rating_title)
        ratio_layout.addWidget(rating_note)
        rating_grid = QGridLayout()
        rating_grid.setSpacing(8)
        self.investing_rating_cards: dict[str, tuple[QFrame, QLabel, QLabel]] = {}
        rating_names = [
            "Value", "Momentum", "Growth", "Quality", "GARP",
            "Dividend / Income", "Contrarian",
        ]
        for index, name in enumerate(rating_names):
            rating_card, rating_value, rating_detail = card(name, "Not scoreable", "")
            rating_card.setToolTip(RATING_GUIDANCE[name])
            for label in rating_card.findChildren(QLabel):
                label.setToolTip(RATING_GUIDANCE[name])
            self.investing_rating_cards[name] = (
                rating_card, rating_value, rating_detail
            )
            rating_grid.addWidget(rating_card, index // 4, index % 4)
        ratio_layout.addLayout(rating_grid)
        ratio_title = QLabel("Key financial ratios")
        ratio_title.setObjectName("sectionTitle")
        ratio_note = QLabel(
            "Latest annual filing compared with the previous annual filing · calculated from reported statements"
        )
        ratio_note.setObjectName("muted")
        ratio_note.setWordWrap(True)
        ratio_layout.addWidget(ratio_title)
        ratio_layout.addWidget(ratio_note)
        ratio_grid = QGridLayout()
        ratio_grid.setHorizontalSpacing(18)
        ratio_grid.setVerticalSpacing(7)
        ratio_grid.addWidget(QLabel("RATIO"), 0, 0)
        self.ratio_period_headers = {
            "current": QLabel("Latest FY"),
            "previous": QLabel("Previous FY"),
            "change": QLabel("Change"),
        }
        for column, key in enumerate(("current", "previous", "change"), start=1):
            self.ratio_period_headers[key].setObjectName("eyebrow")
            self.ratio_period_headers[key].setAlignment(Qt.AlignmentFlag.AlignRight)
            ratio_grid.addWidget(self.ratio_period_headers[key], 0, column)
        self.ratio_cells: dict[str, tuple[QLabel, QLabel, QLabel]] = {}
        for row_index, ratio in enumerate(KEY_FINANCIAL_RATIOS, start=1):
            name = QLabel(str(ratio["name"]))
            name.setToolTip(str(ratio["definition"]))
            name.setObjectName("ratioName")
            values = tuple(QLabel("—") for _ in range(3))
            for value_label in values:
                value_label.setAlignment(Qt.AlignmentFlag.AlignRight)
                value_label.setObjectName("ratioValue")
            ratio_grid.addWidget(name, row_index, 0)
            for column, value_label in enumerate(values, start=1):
                ratio_grid.addWidget(value_label, row_index, column)
            self.ratio_cells[str(ratio["key"])] = values
        ratio_layout.addLayout(ratio_grid)
        statements_title = QLabel("Tickertape financial statements")
        statements_title.setObjectName("sectionTitle")
        ratio_layout.addWidget(statements_title)
        self.tickertape_statements_status = QLabel(
            "Connect Tickertape to load company income statements, balance sheet and cash flow."
        )
        self.tickertape_statements_status.setObjectName("muted")
        self.tickertape_statements_status.setWordWrap(True)
        ratio_layout.addWidget(self.tickertape_statements_status)
        self.tickertape_statement_tabs = QTabWidget()
        self.tickertape_statement_tables: dict[str, QTableWidget] = {}
        for key, title in (
            ("income_annual", "Annual income"),
            ("income_interim", "Quarterly income"),
            ("balance", "Balance sheet"),
            ("cashflow", "Cash flow"),
        ):
            table = QTableWidget(0, 0)
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
            table.setAlternatingRowColors(True)
            table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.tickertape_statement_tables[key] = table
            self.tickertape_statement_tabs.addTab(table, title)
        self.tickertape_statement_tabs.setMinimumHeight(260)
        ratio_layout.addWidget(self.tickertape_statement_tabs)
        self.ratio_window = QDialog(self, Qt.WindowType.Window)
        self.ratio_window.setWindowTitle("Financial statements and key ratios")
        self.ratio_window.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        self.ratio_window.setMinimumSize(820, 650)
        self.ratio_window.resize(1100, 900)
        ratio_window_layout = QVBoxLayout(self.ratio_window)
        ratio_scroll = QScrollArea(self.ratio_window)
        ratio_scroll.setWidgetResizable(True)
        ratio_scroll.setFrameShape(QFrame.Shape.NoFrame)
        ratio_scroll.setWidget(ratio_frame)
        ratio_window_layout.addWidget(ratio_scroll)

        metrics_row = QGridLayout()
        metrics_row.setSpacing(12)
        self.kpi_cards = {
            "close": card("Latest close", "--", "daily close"),
            "position": card("52-week position", "--", "low to high range"),
            "rsi": card("RSI · 14 day", "--", "momentum context"),
            "volatility": card("Annual volatility", "--", "60 trading days"),
        }
        for column, item in enumerate(self.kpi_cards.values()):
            metrics_row.addWidget(item[0], 0, column)
        root.addLayout(metrics_row)

        analysis_row = QHBoxLayout()
        analysis_row.setSpacing(12)
        chart_frame = QFrame()
        chart_frame.setObjectName("card")
        chart_layout = QVBoxLayout(chart_frame)
        chart_layout.setContentsMargins(12, 12, 12, 12)
        self.chart = PriceChart()
        chart_layout.addWidget(self.chart)
        analysis_row.addWidget(chart_frame, 3)

        right_column = QVBoxLayout()
        self.fit_card, self.fit_value, self.fit_detail = card("Technical momentum fit", "--", "")
        self.band_card, self.band_value, self.band_detail = card("1-year dispersion band", "--", "")
        self.risk_card, self.risk_value, self.risk_detail = card("Risk & data quality", "--", "")
        right_column.addWidget(self.fit_card, 2)
        right_column.addWidget(self.band_card, 2)
        right_column.addWidget(self.risk_card, 1)
        analysis_row.addLayout(right_column, 2)
        root.addLayout(analysis_row, 1)

        section_header = QHBoxLayout()
        section_title = QLabel("Seven independent investing principles")
        section_title.setObjectName("sectionTitle")
        section_title.setWordWrap(True)
        section_note = QLabel("Different objectives; scores are not comparable")
        section_note.setObjectName("muted")
        section_note.setWordWrap(True)
        section_header.addWidget(section_title)
        section_header.addStretch(1)
        section_header.addWidget(section_note)
        root.addLayout(section_header)

        self.principle_cards: dict[str, tuple[QFrame, QLabel, QLabel]] = {}
        principles = ["Value", "Momentum", "Growth", "Quality", "GARP", "Dividend / Income", "Contrarian"]
        principle_grid = QGridLayout()
        principle_grid.setSpacing(12)
        for index, principle in enumerate(principles):
            frame, value, detail = card(principle, "", "")
            self.principle_cards[principle] = (frame, value, detail)
            principle_grid.addWidget(frame, index // 4, index % 4)
        root.addLayout(principle_grid)

        self.detail_label = QLabel("")
        self.detail_label.setObjectName("footerText")
        self.detail_label.setWordWrap(True)
        root.addWidget(self.detail_label)

        self.company_picker.currentIndexChanged.connect(self._company_index_changed)
        self.company_picker.activated.connect(self._company_index_changed)
        self.company_picker.lineEdit().textEdited.connect(self._company_text_edited)
        self.company_picker.lineEdit().returnPressed.connect(self._commit_company_text)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(400)
        self.search_timer.timeout.connect(self._search_nse)
        self.range_picker.currentIndexChanged.connect(self._range_preset_changed)
        self.start_date.dateChanged.connect(self._custom_range_changed)
        self.end_date.dateChanged.connect(self._custom_range_changed)
        self.export_button.clicked.connect(self.export_csv)
        self.fetch_button.clicked.connect(self.fetch_selected_history)
        self.quote_button.clicked.connect(self.fetch_selected_quote)
        self.discover_button.clicked.connect(self.start_discovery)
        self.tickertape_connect_button.clicked.connect(
            lambda: self.connect_research_provider("tickertape")
        )
        self.ratio_button.setText("Financials & ratios")
        self.ratio_button.setToolTip("Open Tickertape financial statements and annual NSE ratio comparison.")
        self.ratio_button.clicked.connect(self._show_key_ratios)
        self.watchlist_button.clicked.connect(self.manage_watchlist)
        self.alert_button.clicked.connect(self.manage_stock_alert)
        self.portfolio_button.clicked.connect(self.manage_portfolio)
        self.export_pdf_button.clicked.connect(self.export_research_pdf)
        self.ai_chat_button.clicked.connect(self.open_ai_research_chat)
        self.refresh_fundamentals_button.clicked.connect(
            lambda: self._fetch_fundamentals(self.current_symbol, force=True)
        )
        self.refresh_events_button.clicked.connect(
            lambda: self._fetch_company_events(self.current_symbol, force=True)
        )
        self.refresh()
        self._fetch_fundamentals(self.current_symbol)
        self._fetch_company_events(self.current_symbol)
        self.start_discovery()
        if "tickertape" in self.oauth_clients:
            QTimer.singleShot(
                0, lambda: self.connect_research_provider("tickertape")
            )

    def stylesheet(self) -> str:
        return f"""
            QWidget {{ background: {PALETTE['canvas']}; color: {PALETTE['text']}; font-family: Inter, -apple-system, sans-serif; font-size: 12px; }}
            QMainWindow {{ background: {PALETTE['canvas']}; }}
            QScrollArea, QScrollArea > QWidget > QWidget {{ background: {PALETTE['canvas']}; }}
            QFrame#card {{ background: {PALETTE['panel']}; border: 1px solid {PALETTE['border']}; border-radius: 12px; }}
            QLabel {{ background: transparent; }}
            QLabel#ratioName, QLabel#ratioValue {{ padding: 3px 0; }}
            QLabel#ratioValue {{ font-weight: 600; }}
            QLabel#pageTitle {{ font-size: 26px; font-weight: 700; letter-spacing: 0.5px; }}
            QLabel#sectionTitle {{ font-size: 16px; font-weight: 650; }}
            QLabel#eyebrow {{ color: #b7c8dc; font-size: 10px; font-weight: 700; letter-spacing: 0.4px; }}
            QLabel#cardValue {{ font-size: 18px; font-weight: 700; color: {PALETTE['text']}; }}
            QLabel#muted, QLabel#footerText {{ color: #b1c0d3; font-size: 11px; }}
            QLabel#disclaimer {{ padding: 7px 10px; border: 1px solid #90703b; border-radius: 8px; background: #332713; color: #ffe4a8; font-size: 11px; }}
            QLabel#statusPill {{ padding: 8px 13px; border: 1px solid {PALETTE['border']}; border-radius: 18px; color: {PALETTE['cyan']}; background: {PALETTE['panel']}; }}
            QComboBox, QDateEdit {{ min-height: 36px; padding: 0 8px; border: 1px solid #506680; border-radius: 8px; background: {PALETTE['panel']}; font-size: 12px; }}
            QLineEdit {{ min-height: 36px; padding: 0 8px; border: 1px solid #506680; border-radius: 8px; background: {PALETTE['panel']}; font-size: 12px; }}
            QPushButton {{ min-height: 38px; min-width: 100px; padding: 7px 9px; border: 1px solid #607c99; border-radius: 8px; background: #213a56; color: #f4f8ff; font-size: 11px; font-weight: 650; }}
            QPushButton#primaryAction {{ border-color: {PALETTE['green']}; background: #174b42; color: #eafff6; }}
            QPushButton#primaryAction:hover {{ border-color: #a5f2d1; background: #1e6657; }}
            QPushButton:hover {{ border-color: {PALETTE['cyan']}; background: #2a4967; color: #ffffff; }}
            QPushButton:pressed {{ background: #142a40; }}
            QPushButton:disabled {{ border-color: #39495b; background: #202b39; color: #a3adba; }}
            QComboBox:focus, QDateEdit:focus, QLineEdit:focus {{ border: 2px solid {PALETTE['cyan']}; }}
            QTableWidget, QListWidget {{ background: {PALETTE['panel_light']}; alternate-background-color: {PALETTE['panel']}; border: 1px solid {PALETTE['border']}; border-radius: 7px; gridline-color: {PALETTE['border']}; }}
            QHeaderView::section {{ background: {PALETTE['panel_light']}; color: #b7c8dc; border: 0; padding: 3px; font-size: 10px; font-weight: 650; }}
            QToolTip {{ background: {PALETTE['panel_light']}; color: {PALETTE['text']}; border: 1px solid {PALETTE['border']}; padding: 5px; }}
        """

    def _selected_symbol(self) -> str:
        return self.current_symbol

    def _show_key_ratios(self) -> None:
        self.ratio_window.show()
        self.ratio_window.raise_()
        self.ratio_window.activateWindow()

    def _company_index_changed(self, index: int) -> None:
        symbol = self.company_picker.itemData(index) if index >= 0 else None
        if not symbol or symbol not in self.company_by_symbol:
            return
        if symbol != self.current_symbol:
            self.current_symbol = symbol
            self.refresh()
            self._fetch_fundamentals(symbol)
            self._fetch_company_events(symbol)
        self._ensure_market_history(symbol)

    def _company_text_edited(self, text: str) -> None:
        query = text.strip()
        self.search_hint.setText(
            "Searching NSE symbol suggestions…" if len(query) >= 2 else
            "Type at least two characters to search NSE; configured company names match locally."
        )
        self._last_search_query = query
        if len(query) >= 2:
            self.search_timer.start()

    def _search_nse(self) -> None:
        query = self._last_search_query
        endpoint = self.endpoints.get("nse-bhavcopy", "")
        if len(query) < 2 or not endpoint or not self.search_tools_available:
            self._show_local_search_status(query)
            return
        worker = SymbolSearchWorker(query, endpoint)
        self.search_workers.append(worker)
        worker.complete.connect(
            lambda result_query, results, error, current_worker=worker:
            self._search_completed(current_worker, result_query, results, error)
        )
        worker.start()

    def _search_completed(
        self,
        worker: SymbolSearchWorker,
        query: str,
        results: object,
        error: str,
    ) -> None:
        if worker in self.search_workers:
            self.search_workers.remove(worker)
        worker.deleteLater()
        current_query = self.company_picker.lineEdit().text().strip()
        if current_query.casefold() != query.casefold():
            return
        if error:
            self._show_local_search_status(query, error)
            return
        if not isinstance(results, list):
            self._show_local_search_status(query, "NSE search returned invalid results.")
            return

        self.company_picker.blockSignals(True)
        for result in results:
            symbol = str(result.get("symbol", "")).strip().upper()
            if not symbol:
                continue
            company = self.company_by_symbol.get(symbol, _search_company_details(result, symbol))
            search_details = _search_company_details(result, symbol)
            if company.get("name") == symbol and search_details["name"] != symbol:
                company["name"] = search_details["name"]
            if company.get("sector") == "NSE-listed · sector unavailable":
                company["sector"] = search_details["sector"]
            self.company_by_symbol[symbol] = company
            if self.company_picker.findData(symbol) < 0:
                self.company_picker.addItem(
                    f'{symbol}  ·  {company["name"]}', symbol
                )
        self.company_picker.blockSignals(False)
        if results:
            self.search_hint.setText(
                f"{len(results)} NSE symbol suggestion(s). Choose a result from the list."
            )
            self.company_picker.completer().complete()
        else:
            self._show_local_search_status(query)

    def _show_local_search_status(self, query: str, error: str = "") -> None:
        normalized = query.casefold()
        matches = [
            company
            for company in self.company_by_symbol.values()
            if normalized in company["symbol"].casefold()
            or normalized in company["name"].casefold()
        ]
        if error:
            self.search_hint.setText(
                "NSE search unavailable; configured company names remain searchable locally."
            )
        elif matches:
            self.search_hint.setText(
                f"{len(matches)} configured company match(es). Select a suggestion from the list."
            )
        elif len(query) >= 2:
            self.search_hint.setText(
                "No matches. NSE search returns ticker symbols; try the company's listed NSE symbol."
            )

    def _commit_company_text(self) -> None:
        text = self.company_picker.lineEdit().text().strip()
        symbol = text.split("·", 1)[0].strip().upper()
        if symbol in self.company_by_symbol:
            index = self.company_picker.findData(symbol)
            if index >= 0:
                self.company_picker.setCurrentIndex(index)
                self.current_symbol = symbol
                self.refresh()
            return
        matches = [
            company["symbol"]
            for company in self.company_by_symbol.values()
            if company["name"].casefold() == text.casefold()
        ]
        if len(matches) == 1:
            index = self.company_picker.findData(matches[0])
            self.company_picker.setCurrentIndex(index)
            self.current_symbol = matches[0]
            self.refresh()
            return
        self._company_text_edited(text)
        self.search_hint.setText("Choose a company suggestion, or enter its exact NSE symbol.")

    def _range_preset_changed(self, index: int) -> None:
        if self._updating_range:
            return
        months = self.range_picker.itemData(index)
        if months is None:
            return
        today = QDate.currentDate()
        self._updating_range = True
        self.end_date.setDate(today)
        self.start_date.setDate(today.addMonths(-int(months)))
        self._updating_range = False

    def _custom_range_changed(self, _date: QDate) -> None:
        if self._updating_range:
            return
        custom_index = self.range_picker.count() - 1
        if self.range_picker.currentIndex() != custom_index:
            self.range_picker.setCurrentIndex(custom_index)

    def refresh(self, *_args) -> None:
        symbol = self._selected_symbol()
        self._evaluate_stock_alerts(symbol)
        company = self.company_by_symbol[symbol]
        cached_fundamentals = self.store.load_fundamentals(symbol)
        fundamental_snapshot = cached_fundamentals[1] if cached_fundamentals else None
        self._update_fundamentals_status(symbol, cached_fundamentals)
        self._update_key_ratios(fundamental_snapshot)
        self._update_tickertape_statements(symbol)
        bars, source = self.store.load_bars(symbol)
        provider_bars = self.tickertape_history.get(symbol, pd.DataFrame())
        use_tickertape_history = bool(
            not provider_bars.empty
            and (bars.empty or (source or "").casefold().startswith("synthetic"))
        )
        price_history = provider_bars if use_tickertape_history else bars
        price_source = (
            "Tickertape historical daily closes · OHLC and volume unavailable"
            if use_tickertape_history else source
        )
        self._update_company_insights(symbol, company, fundamental_snapshot, bars, source)
        self._update_company_events(symbol)
        if price_history.empty:
            self.as_of_label.setText(
                f'{company["sector"]}  ·  No cached history for {symbol}'
            )
            provider_price = self.tickertape_data.get(symbol, {}).get("price")
            self.quote_label.setText(
                f"Tickertape quote: ₹{self._format(provider_price, decimals=2)} · historical prices are separate"
                if provider_price is not None else
                "NSE/Tickertape live quote has not been fetched for this symbol."
            )
            self.chart.set_series(
                pd.DataFrame(columns=["Date", "Close"]),
                f"{symbol}   /   Price history unavailable",
            )
            for name in self.kpi_cards:
                self._set_kpi(name, "—", "No cached history")
            self.fit_value.setText("Not scoreable")
            self.fit_detail.setText(
                "AIVA is loading NSE history and will use Tickertape daily closes if needed."
            )
            self.band_value.setText("Data unavailable")
            self.band_detail.setText("Historical volatility requires price data.")
            self.risk_value.setText("Data unavailable")
            self.risk_detail.setText("Import CSV or fetch NSE history.")
            self._update_principle_cards(
                fundamental_snapshot,
                current_price=None,
                bars=price_history,
                sector=company["sector"],
                momentum_score=None,
            )
            self._update_investing_ratings(momentum_score=None, momentum_coverage=0)
            history_messages = []
            if symbol in self.history_errors:
                history_messages.append(f"NSE: {self.history_errors[symbol]}")
            if symbol in self.tickertape_history_errors:
                history_messages.append(
                    f"Tickertape: {self.tickertape_history_errors[symbol]}"
                )
            provider_detail = "  ".join(history_messages)
            self.detail_label.setText(
                f"No price history is available for {symbol}. AIVA tries NSE OHLCV and then Tickertape daily closes automatically. "
                + (f"Latest fetch issue: {provider_detail} " if provider_detail else "")
                + "Fundamental scores can still use available filings."
            )
            self.detail_label.setToolTip(provider_detail)
            return
        analysis = (
            analyze_close_history(price_history)
            if use_tickertape_history else analyze_bars(price_history)
        )
        m = analysis.metrics
        as_of = str(m["as_of"])
        source_text = price_source or "Source unavailable"
        self.as_of_label.setText(
            f'{company["sector"]}  ·  As of {as_of}  ·  {source_text}'
        )
        quote_entry = self.store.load_live_quote(symbol)
        if quote_entry:
            _, quote_payload = quote_entry
            quote = quote_payload.get("stock", {})
            self.quote_label.setText(
                f'NSE quote: ₹{self._format(quote.get("lastTradedPrice"), decimals=2)} '
                f'({self._format(quote.get("perChange"), suffix="%", decimals=2)}) · '
                f'published {quote.get("latestTimestamp", "timestamp unavailable")} · '
                "quote is separate from historical indicators"
            )
        else:
            provider_price = self.tickertape_data.get(symbol, {}).get("price")
            if provider_price is not None:
                self.quote_label.setText(
                    f"Tickertape quote: ₹{self._format(provider_price, decimals=2)} · "
                    "historical prices are displayed separately"
                )
            else:
                self.quote_label.setText(
                    "NSE/Tickertape live quote is not available. Historical closes are shown separately."
                )
        self.chart.set_series(price_history, f'{symbol}   /   Close with 50-day SMA')
        self._set_kpi("close", self._format(m["close"], prefix="₹", decimals=2), "last recorded daily close")
        self._set_kpi("position", self._format(m["position52w_pct"], suffix="%"), "position in available 52-week range")
        self._set_kpi("rsi", self._format(m["rsi14"], decimals=1), "14-day relative strength index")
        self._set_kpi("volatility", self._format(m["volatility60_pct"], suffix="%"), "annualised · 60 daily observations")

        if analysis.score is None:
            self.fit_value.setText("Not scoreable")
            self.fit_detail.setText("Insufficient daily price history for the available factors.")
        else:
            self.fit_value.setText(f'{analysis.score:.0f} / 100  ·  {score_label(analysis.score)}')
            self.fit_detail.setText(
                f"Evidence-fit rating {analysis.rating:.1f} / 10  ·  price-only profile; "
                f"{analysis.available_weight:.0f}% of the full Momentum profile  ·  "
                f"{analysis.data_coverage:.0%} of price-factor profile covered"
                + (" · daily closes only; volume unavailable" if use_tickertape_history else "")
            )

        if analysis.band_low is not None and analysis.band_high is not None:
            self.band_value.setText(f"₹{analysis.band_low:,.0f} — ₹{analysis.band_high:,.0f}")
            self.band_detail.setText(
                "Illustrative dispersion, not a forecast · 1 year · 10th–90th percentile · "
                "zero drift · price return only · confidence: Low"
            )
        else:
            self.band_value.setText("Data unavailable")
            self.band_detail.setText("A minimum history is required to estimate historical volatility.")

        self.risk_value.setText(
            "Review required" if analysis.flags else
            f'Max drawdown {self._format(m["max_drawdown252_pct"], suffix="%")}'
        )
        if analysis.flags:
            self.risk_detail.setText(f"{len(analysis.flags)} possible discontinuity flag(s); affected trend score suppressed.")
        elif use_tickertape_history:
            self.risk_detail.setText(
                f'Daily closes only · 52-week range ₹{self._format(m["low52w"], decimals=0)}–'
                f'₹{self._format(m["high52w"], decimals=0)} · volume and OHLC unavailable'
            )
        else:
            self.risk_detail.setText(
                f'ATR(14) {self._format(m["atr14"], prefix="₹", decimals=2)}  ·  '
                f'52-week range ₹{self._format(m["low52w"], decimals=0)}–₹{self._format(m["high52w"], decimals=0)}'
            )
        self._update_principle_cards(
            fundamental_snapshot,
            current_price=m["close"],
            bars=price_history,
            sector=company["sector"],
            momentum_coverage=analysis.available_weight,
            momentum_score=analysis.score,
            momentum_metrics=m,
        )
        self._update_investing_ratings(
            momentum_score=analysis.score,
            momentum_coverage=analysis.available_weight,
        )
        missing = " · ".join(MISSING_PRINCIPLE_DATA["Momentum"])
        observations_label = "daily closing prices" if use_tickertape_history else "daily OHLCV bars"
        self.detail_label.setText(
            f'{symbol} · {m["observations"]} {observations_label} · data source: {source_text}. '
            f"Momentum exit/invalidation conditions: close below SMA200 or deterioration in trend. "
            f"Unavailable Momentum evidence: {missing}. "
            "Fundamental strategy scores use quarterly NSE filings with coverage shown; "
            "unsupported qualitative evidence is not inferred."
        )

    def _update_investing_ratings(
        self, momentum_score: float | None, momentum_coverage: float
    ) -> None:
        fundamental_scores = self.current_principle_scores
        for name, (_, value_label, detail_label) in self.investing_rating_cards.items():
            if name == "Momentum":
                score = momentum_score
                coverage = momentum_coverage
                detail = (
                    f"{coverage:.0f}% of the full Momentum profile available · price-only"
                    if score is not None else
                    "Price history is unavailable; fetch NSE history to score momentum."
                )
            else:
                result = fundamental_scores.get(name, {})
                score = result.get("score")
                coverage = float(result.get("coverage", 0)) * 100
                cautions = result.get("cautions", [])
                detail = f"{coverage:.0f}% evidence coverage"
                if cautions:
                    detail += " · Caution: " + "; ".join(cautions)
            if score is None:
                value_label.setText("Not scoreable")
                detail_label.setText(detail)
            else:
                value_label.setText(f"{float(score) / 10:.1f} / 10")
                detail_label.setText(detail)

    def _update_company_insights(
        self,
        symbol: str,
        company: dict[str, str],
        snapshot: dict | None,
        bars: pd.DataFrame,
        source: str | None,
    ) -> None:
        quote_entry = self.store.load_live_quote(symbol)
        provider_metrics = self.tickertape_data.get(symbol, {})
        price: float | None = None
        price_source = ""
        if quote_entry:
            quote = quote_entry[1].get("stock", {})
            price = _safe_ui_float(quote.get("lastTradedPrice"))
            if price is not None and price > 0:
                price_source = "NSE quote"
            else:
                price = None
        provider_price = _safe_ui_float(provider_metrics.get("price"))
        if price is None and provider_price is not None and provider_price > 0:
            price = provider_price
            price_source = "Tickertape live quote"
        if price is None and not (source or "").casefold().startswith("synthetic") and not bars.empty:
            price = _safe_ui_float(bars["Close"].iloc[-1])
            if price is not None and price > 0:
                price_source = "latest real cached close"
            else:
                price = None
        if price is None and symbol in self.tickertape_history:
            close_series = self.tickertape_history[symbol]
            if not close_series.empty:
                price = _safe_ui_float(close_series["Close"].iloc[-1])
                if price is not None and price > 0:
                    price_source = "Tickertape latest daily close"

        nse_market_cap, shares_as_of = estimate_market_cap_crore(snapshot, price)
        provider_market_cap = _safe_ui_float(provider_metrics.get("market_cap_crore"))
        market_cap_crore = (
            provider_market_cap
            if provider_market_cap is not None and provider_market_cap > 0
            else nse_market_cap
        )
        cap_disagrees = bool(
            provider_market_cap is not None
            and provider_market_cap > 0
            and nse_market_cap is not None
            and abs(provider_market_cap - nse_market_cap) / max(provider_market_cap, nse_market_cap) > 0.05
        )
        category = market_cap_category(market_cap_crore)
        if market_cap_crore is None:
            self.company_size_value.setText("Size unavailable")
            self.company_size_market_value.setText("Market value unavailable")
            detail = market_cap_data_limitation(snapshot, price)
            annual = [
                row for row in (snapshot or {}).get("financials", [])
                if isinstance(row, dict) and row.get("period_kind") == "annual"
            ]
            annual.sort(key=lambda row: str(row.get("period_end", "")))
            share_capital = (
                _safe_ui_float(annual[-1].get("share_capital")) if annual else None
            )
            if price is not None and share_capital is not None and share_capital > 0:
                period = str(annual[-1].get("period_end", ""))
                year = period[:4] if period else "latest"
                detail = (
                    f"{price_source} ₹{price:,.2f} · FY {year} paid-up capital "
                    f"₹{share_capital / 10_000_000:,.0f} crore. {detail}"
                )
            self.company_size_detail.setText(detail)
        else:
            self.company_size_value.setText(category)
            self.company_size_market_value.setText(
                f"Market value {_format_market_cap(market_cap_crore)}"
            )
            annual = [
                row for row in (snapshot or {}).get("financials", [])
                if isinstance(row, dict) and row.get("period_kind") == "annual"
            ]
            annual.sort(key=lambda row: str(row.get("period_end", "")))
            latest = annual[-1] if annual else {}
            shares = _safe_ui_float(latest.get("shares_outstanding"))
            if shares is None or shares <= 0:
                share_capital = _safe_ui_float(latest.get("share_capital"))
                face_value = _safe_ui_float(latest.get("face_value"))
                shares = (
                    share_capital / face_value
                    if share_capital and face_value and share_capital > 0 and face_value > 0
                    else None
                )
            shares_detail = (
                f"{shares / 10_000_000:,.1f} crore shares"
                if shares is not None
                else "filed shares"
            )
            if provider_market_cap is not None and provider_market_cap > 0:
                detail = f"Tickertape market cap · {price_source}"
                if cap_disagrees:
                    detail += (
                        f" · NSE filing estimate {_format_market_cap(nse_market_cap)} differs by over 5%; "
                        "Tickertape value shown"
                    )
                self.company_size_detail.setText(detail)
            else:
                self.company_size_detail.setText(
                    f"₹{price:,.2f} × {shares_detail} · {price_source} · shares from FY "
                    f"{shares_as_of[:4] if shares_as_of else 'latest filing'}"
                )
        self.company_size_value.setToolTip(
            "July 2026 rank bands: Large cap (1st–100th), approximately ₹1,06,346 crore and above; "
            "Mid cap (101st–250th), approximately ₹33,664 crore to ₹1,06,300 crore; "
            "Small cap (251st onwards), below approximately ₹33,664 crore. "
            "NSE market cap uses latest real price × shares outstanding explicitly reported by NSE or derived from filed paid-up capital ÷ face value. A verified Tickertape market cap is preferred when available; provider differences are disclosed in the company-size detail."
        )
        self._update_peer_table(
            symbol, company.get("sector", ""), company.get("peer_group", "")
        )

    def _update_peer_table(
        self, symbol: str, sector: str, peer_group: str = ""
    ) -> None:
        peer_symbols = [
            peer_symbol for peer_symbol, company in self.company_by_symbol.items()
            if peer_symbol != symbol and (
                (peer_group and company.get("peer_group") == peer_group)
                or (not peer_group and _sector_key(company.get("sector", "")) == _sector_key(sector))
            )
        ][:5]
        rows = [symbol, *peer_symbols]
        self.peers_table.clearSpans()
        self.peers_table.setRowCount(len(rows))
        missing_fundamentals = []
        missing_quotes = []
        for row_index, peer_symbol in enumerate(rows):
            company = self.company_by_symbol[peer_symbol]
            quote = self.store.load_live_quote(peer_symbol)
            stock = quote[1].get("stock", {}) if quote else {}
            price = _safe_ui_float(stock.get("lastTradedPrice"))
            if price is None or price <= 0:
                bars, source = self.store.load_bars(peer_symbol)
                if source and not source.casefold().startswith("synthetic") and not bars.empty:
                    price = _safe_ui_float(bars["Close"].iloc[-1])
            cached = self.store.load_fundamentals(peer_symbol)
            snapshot = cached[1] if cached else None
            provider_metrics = self.tickertape_data.get(peer_symbol, {})
            provider_price = _safe_ui_float(provider_metrics.get("price"))
            if provider_price is not None and provider_price > 0:
                price = provider_price
            cap, pe, roce, debt_equity = _peer_financial_metrics(snapshot, price)
            for key in ("market_cap_crore", "pe", "roce", "debt_equity"):
                provider_value = _safe_ui_float(provider_metrics.get(key))
                if provider_value is not None:
                    if key == "market_cap_crore":
                        cap = provider_value
                    elif key == "pe":
                        pe = provider_value
                    elif key == "roce":
                        roce = provider_value
                    else:
                        debt_equity = provider_value
            cells = (
                QTableWidgetItem(peer_symbol),
                QTableWidgetItem(_indian_grouping(cap) if cap is not None else "—"),
                QTableWidgetItem(f"{pe:.2f}" if pe is not None else "—"),
                QTableWidgetItem(f"{roce:.2f}" if roce is not None else "—"),
                QTableWidgetItem(f"{debt_equity:.2f}" if debt_equity is not None else "—"),
            )
            cells[0].setToolTip(company.get("name", peer_symbol))
            for column, item in enumerate(cells):
                self.peers_table.setItem(row_index, column, item)
            if (
                (not snapshot or not self.store.fundamentals_are_fresh(peer_symbol, FUNDAMENTALS_TTL))
                and peer_symbol not in self.fundamentals_errors
            ):
                missing_fundamentals.append(peer_symbol)
                self._fetch_fundamentals(peer_symbol)
            if _quote_needs_refresh(quote) and peer_symbol not in self.peer_quote_errors:
                missing_quotes.append(peer_symbol)
                self._fetch_peer_quote(peer_symbol)
        if peer_symbols:
            group_label = sector or "configured peer group"
            source_label = "Tickertape + NSE" if self.tickertape_connected else "NSE"
            note = f"{group_label}: selected company plus {len(peer_symbols)} configured peers. {source_label} data; — means not reported or unavailable."
            updating = missing_fundamentals + missing_quotes
            failed = [
                peer for peer in peer_symbols
                if peer in self.fundamentals_errors or peer in self.peer_quote_errors
            ]
            if self.tickertape_connected and any(peer in self.tickertape_errors for peer in rows):
                note += " Tickertape lookup failed; see source status for details."
            if updating:
                note += " Updating: " + ", ".join(dict.fromkeys(updating)) + "."
            if failed:
                note += " NSE data unavailable for: " + ", ".join(failed) + "."
        else:
            note = (
                f"No configured peers for {sector or 'this sector'}. Add NSE symbols and their peer_group "
                "to config/universe.json."
            )
        if self.tickertape_connected:
            self._fetch_tickertape_peer_data(rows)
        self.peers_note.setText(note)

    def _fetch_tickertape_peer_data(self, symbols: list[str]) -> None:
        client = self.oauth_clients.get("tickertape")
        if not self.tickertape_connected or client is None:
            return
        selected = self.current_symbol
        unresolved = [
            symbol for symbol in symbols
            if (symbol not in self.tickertape_data and symbol not in self.tickertape_errors)
            or (
                symbol == selected
                and symbol not in self.tickertape_financial_statements
                and symbol not in self.tickertape_statement_errors
            )
        ]
        if not unresolved or any(worker.isRunning() for worker in self.tickertape_workers.values()):
            return
        statement_symbol = (
            selected if selected in unresolved
            and selected not in self.tickertape_financial_statements
            and selected not in self.tickertape_statement_errors
            else None
        )
        worker = TickertapePeerWorker(
            client, self.tickertape_tools, unresolved, statement_symbol
        )
        self.tickertape_workers["selected"] = worker
        worker.complete.connect(self._tickertape_peer_finished)
        worker.finished.connect(
            lambda current_worker=worker:
            self._tickertape_peer_worker_finished(current_worker)
        )
        worker.start()

    def _tickertape_peer_finished(self, result: object, error: str) -> None:
        worker = self.tickertape_workers.get("selected")
        symbols = worker.symbols if worker else []
        metrics_by_symbol = result.get("metrics", {}) if isinstance(result, dict) else {}
        profiles = result.get("profiles", {}) if isinstance(result, dict) else {}
        errors = result.get("errors", {}) if isinstance(result, dict) else {}
        statements = result.get("statements", {}) if isinstance(result, dict) else {}
        statement_errors = result.get("statement_errors", {}) if isinstance(result, dict) else {}
        if isinstance(metrics_by_symbol, dict):
            for symbol, metrics in metrics_by_symbol.items():
                if isinstance(metrics, dict):
                    self.tickertape_data[symbol] = metrics
                    self.tickertape_errors.pop(symbol, None)
        if isinstance(profiles, dict):
            for symbol, profile in profiles.items():
                if not isinstance(profile, dict) or symbol not in self.company_by_symbol:
                    continue
                company = self.company_by_symbol[symbol]
                provider_name = profile.get("name")
                provider_sector = profile.get("sector")
                if provider_name and company.get("name") == symbol:
                    company["name"] = provider_name
                if (
                    provider_sector
                    and company.get("sector") == "NSE-listed · sector unavailable"
                ):
                    company["sector"] = provider_sector
                provider_industry = profile.get("industry")
                if provider_industry:
                    company["industry"] = provider_industry
                index = self.company_picker.findData(symbol)
                if index >= 0:
                    self.company_picker.setItemText(
                        index, f"{symbol}  ·  {company.get('name', symbol)}"
                    )
        if isinstance(errors, dict):
            for symbol, message in errors.items():
                self.tickertape_errors[symbol] = str(message)
        if isinstance(statements, dict):
            for symbol, data in statements.items():
                if isinstance(data, dict):
                    self.tickertape_financial_statements[symbol] = data
                    self.tickertape_statement_errors.pop(symbol, None)
        if isinstance(statement_errors, dict):
            for symbol, message in statement_errors.items():
                self.tickertape_statement_errors[symbol] = str(message)
        if error:
            for symbol in symbols:
                if symbol not in self.tickertape_data:
                    self.tickertape_errors[symbol] = error
            self.provider_status.setText("Tickertape connected · company data fetch failed")
            self.provider_status.setToolTip(error)
        elif errors:
            detail = "; ".join(
                f"{symbol}: {message}" for symbol, message in errors.items()
            )
            self.provider_status.setText(
                f"Tickertape data loaded with unavailable fields for {len(errors)} symbol(s)."
            )
            self.provider_status.setToolTip(detail)
        elif statement_errors:
            detail = "; ".join(
                f"{symbol}: {message}" for symbol, message in statement_errors.items()
            )
            self.provider_status.setText(
                "Tickertape company data loaded; some financial statements are unavailable."
            )
            self.provider_status.setToolTip(detail)
        else:
            self.provider_status.setText(
                f"Tickertape authorized · data loaded for {len(self.tickertape_data)} company/peer symbols."
            )
            self.provider_status.setToolTip(
                "Tickertape read-only market-data tools provide quotes, ratios, annual/interim income statements, balance sheets and cash flows."
            )
        if self.current_symbol in self.company_by_symbol:
            self.refresh()

    def _tickertape_peer_worker_finished(self, worker: TickertapePeerWorker) -> None:
        if self.tickertape_workers.get("selected") is worker:
            self.tickertape_workers.pop("selected", None)
        worker.deleteLater()
        self._ensure_market_history(self.current_symbol)

    def _ensure_market_history(self, symbol: str) -> None:
        bars, source = self.store.load_bars(symbol)
        has_real_history = bool(
            not bars.empty
            and not (source or "").casefold().startswith("synthetic")
        )
        if has_real_history or symbol in self.tickertape_history:
            return
        if hasattr(self, "history_worker") and self.history_worker.isRunning():
            return
        if symbol in self.history_errors:
            self._request_tickertape_fallback(symbol)
            return
        if self.history_tools_available and self.endpoints.get("nse-bhavcopy"):
            self._start_history_fetch(symbol, automatic=True)
        else:
            self._request_tickertape_fallback(symbol)

    def _request_tickertape_fallback(self, symbol: str) -> None:
        if "tickertape" not in self.oauth_clients:
            return
        if not self.tickertape_connected:
            worker = self.research_provider_workers.get("tickertape")
            if worker is None or not worker.isRunning():
                self.connect_research_provider("tickertape")
            return
        self._fetch_tickertape_history(symbol)

    def _fetch_tickertape_history(self, symbol: str, force: bool = False) -> None:
        client = self.oauth_clients.get("tickertape")
        if not self.tickertape_connected or client is None:
            return
        if force:
            self.tickertape_history_errors.pop(symbol, None)
        if (
            symbol in self.tickertape_history
            or symbol in self.tickertape_history_workers
            or symbol in self.tickertape_history_errors
        ):
            return
        if not any(
            tool.get("name") == TICKERTAPE_HISTORY_TOOL for tool in self.tickertape_tools
        ):
            message = "Tickertape authorization does not include its historical daily-close chart tool."
            self.tickertape_history_errors[symbol] = message
            self.provider_status.setText("Tickertape connected · historical chart tool unavailable")
            self.provider_status.setToolTip(message)
            return
        if any(worker.isRunning() for worker in self.tickertape_workers.values()):
            return
        worker = TickertapeHistoryWorker(
            client,
            self.tickertape_tools,
            symbol,
            self.start_date.date().toPython(),
            self.end_date.date().toPython(),
        )
        self.tickertape_history_workers[symbol] = worker
        worker.complete.connect(self._tickertape_history_finished)
        worker.finished.connect(
            lambda current_worker=worker, current_symbol=symbol:
            self._tickertape_history_worker_finished(current_symbol, current_worker)
        )
        self.provider_status.setText(f"Tickertape connected · loading {symbol} daily closes…")
        worker.start()

    def _tickertape_history_finished(
        self, symbol: str, history: object, error: str
    ) -> None:
        if error:
            self.tickertape_history_errors[symbol] = error
            self.provider_status.setText(
                f"Tickertape historical prices unavailable for {symbol}."
            )
            self.provider_status.setToolTip(error)
            if symbol == self.current_symbol:
                self.refresh()
            return
        if not isinstance(history, pd.DataFrame) or history.empty:
            message = "Tickertape returned an invalid or empty historical close series."
            self.tickertape_history_errors[symbol] = message
            self.provider_status.setText(f"Tickertape history unavailable for {symbol}.")
            self.provider_status.setToolTip(message)
            if symbol == self.current_symbol:
                self.refresh()
            return
        self.tickertape_history[symbol] = history
        self.tickertape_history_errors.pop(symbol, None)
        self.provider_status.setText(
            f"Tickertape historical prices loaded · {len(history):,} daily closes for {symbol}."
        )
        self.provider_status.setToolTip(
            "Tickertape supplies daily closing prices only; volume and OHLC values are not inferred."
        )
        if symbol == self.current_symbol:
            self.refresh()

    def _tickertape_history_worker_finished(
        self, symbol: str, worker: TickertapeHistoryWorker
    ) -> None:
        if self.tickertape_history_workers.get(symbol) is worker:
            self.tickertape_history_workers.pop(symbol, None)
        worker.deleteLater()

    def _history_worker_finished(self, symbol: str) -> None:
        if symbol == self.current_symbol:
            self._ensure_market_history(symbol)

    def _fetch_peer_quote(self, symbol: str) -> None:
        endpoint = self.endpoints.get("cm-market", "")
        if (
            not self.quote_tools_available or not endpoint
            or symbol in self.peer_quote_workers
        ):
            return
        worker = QuoteWorker(symbol, endpoint)
        self.peer_quote_workers[symbol] = worker
        worker.complete.connect(self._peer_quote_finished)
        worker.finished.connect(
            lambda current_symbol=symbol, current_worker=worker:
            self._peer_quote_worker_finished(current_symbol, current_worker)
        )
        worker.start()

    def _peer_quote_finished(
        self, symbol: str, quote: object, tools: object, received_at: str, error: str
    ) -> None:
        if error or not isinstance(quote, dict) or not isinstance(tools, list):
            self.peer_quote_errors[symbol] = error or "NSE returned an invalid peer quote."
            self.peers_note.setToolTip(self.peer_quote_errors[symbol])
        else:
            self.peer_quote_errors.pop(symbol, None)
            self.store.save_catalogue("cm-market", self.endpoints["cm-market"], tools, received_at)
            self.store.save_live_quote(symbol, received_at, quote)
        if self.current_symbol in self.company_by_symbol:
            if (
                symbol == self.current_symbol
                and not error
                and isinstance(quote, dict)
                and isinstance(tools, list)
            ):
                self.refresh()
            else:
                current = self.company_by_symbol[self.current_symbol]
                self._update_peer_table(
                    self.current_symbol, current.get("sector", ""), current.get("peer_group", "")
                )

    def _peer_quote_worker_finished(self, symbol: str, worker: QuoteWorker) -> None:
        if self.peer_quote_workers.get(symbol) is worker:
            self.peer_quote_workers.pop(symbol, None)
        worker.deleteLater()

    def _update_company_events(self, symbol: str) -> None:
        self.company_events_list.clear()
        events = self.company_events.get(symbol, [])
        if events:
            for event in events[:5]:
                item = QListWidgetItem(f"{event['date']}  ·  {event['headline']}")
                if event.get("url"):
                    item.setToolTip(event["url"])
                self.company_events_list.addItem(item)
        elif symbol in self.company_event_errors:
            error = self.company_event_errors[symbol]
            if "404" in error:
                message = "NSE announcements endpoint returned HTTP 404. Refresh later or open NSE disclosures."
            elif "403" in error:
                message = "NSE denied the announcements request (HTTP 403). Check access and retry later."
            else:
                message = "NSE announcements are unavailable. Check your connection and refresh later."
            item = QListWidgetItem(message)
            item.setToolTip(error)
            self.company_events_list.addItem(item)
        elif symbol in self.company_event_workers:
            self.company_events_list.addItem(QListWidgetItem("Loading NSE company announcements…"))
        elif symbol in self.company_events:
            self.company_events_list.addItem(
                QListWidgetItem("NSE returned no recent announcements for this company.")
            )
        else:
            self.company_events_list.addItem(
                QListWidgetItem("No NSE announcements loaded. Use Refresh to try again.")
            )

    def _fetch_company_events(self, symbol: str, force: bool = False) -> None:
        if not force and symbol in self.company_events:
            return
        worker = self.company_event_workers.get(symbol)
        if worker and worker.isRunning():
            return
        worker = CompanyEventsWorker(symbol)
        self.company_event_workers[symbol] = worker
        worker.complete.connect(self._company_events_finished)
        worker.finished.connect(
            lambda current_symbol=symbol, current_worker=worker:
            self._company_events_worker_finished(current_symbol, current_worker)
        )
        if symbol == self.current_symbol:
            self.company_events_list.clear()
            self.company_events_list.addItem("Loading NSE company announcements…")
            self.refresh_events_button.setEnabled(False)
        worker.start()

    def _company_events_finished(
        self, symbol: str, events: object, error: str
    ) -> None:
        if error:
            self.company_event_errors[symbol] = error
        elif isinstance(events, list):
            self.company_events[symbol] = events
            self.company_event_errors.pop(symbol, None)
        if symbol == self.current_symbol:
            self._update_company_events(symbol)

    def _company_events_worker_finished(
        self, symbol: str, worker: CompanyEventsWorker
    ) -> None:
        if self.company_event_workers.get(symbol) is worker:
            self.company_event_workers.pop(symbol, None)
        worker.deleteLater()
        if symbol == self.current_symbol:
            self.refresh_events_button.setEnabled(True)
            self._update_company_events(symbol)

    def _update_tickertape_statements(self, symbol: str) -> None:
        statements = self.tickertape_financial_statements.get(symbol, {})
        errors = self.tickertape_statement_errors.get(symbol, "")
        if not statements:
            worker = self.tickertape_workers.get("selected")
            if symbol in self.tickertape_statement_errors:
                status = f"Tickertape statements unavailable for {symbol}."
                detail = errors
            elif self.tickertape_connected and worker is not None and symbol in worker.symbols:
                status = f"Loading Tickertape statements for {symbol}…"
                detail = ""
            elif symbol in self.tickertape_errors:
                status = "Tickertape could not load company financials."
                detail = self.tickertape_errors[symbol]
            else:
                status = "Connect Tickertape to load company income statements, balance sheet and cash flow."
                detail = ""
            self.tickertape_statements_status.setText(status)
            self.tickertape_statements_status.setToolTip(detail)
        else:
            available = sum(bool(payload) for payload in statements.values())
            self.tickertape_statements_status.setText(
                f"Tickertape statements for {symbol} · {available} statement views loaded. Values are reported as provided by Tickertape."
            )
            self.tickertape_statements_status.setToolTip(errors)
        for key, table in self.tickertape_statement_tables.items():
            payload = statements.get(key)
            if not payload:
                table.clear()
                table.setRowCount(1)
                table.setColumnCount(1)
                table.setHorizontalHeaderLabels(["Statement data"])
                message = "No statement data returned."
                if errors:
                    message = errors
                elif not self.tickertape_connected:
                    message = "Connect Tickertape to load this statement."
                table.setItem(0, 0, QTableWidgetItem(message))
                continue
            periods, rows = parse_statement_table(payload)
            if not rows:
                table.clear()
                table.setRowCount(1)
                table.setColumnCount(1)
                table.setHorizontalHeaderLabels(["Statement data"])
                table.setItem(
                    0, 0,
                    QTableWidgetItem("Tickertape returned no recognizable statement rows."),
                )
                continue
            headers = ["Financial item", *periods]
            table.clear()
            table.setRowCount(len(rows))
            table.setColumnCount(len(headers))
            table.setHorizontalHeaderLabels(headers)
            for row_index, (label, values) in enumerate(rows):
                table.setItem(row_index, 0, QTableWidgetItem(label))
                for column, value in enumerate(values, start=1):
                    table.setItem(row_index, column, QTableWidgetItem(str(value)))
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            for column in range(1, len(headers)):
                table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

    def _update_key_ratios(self, snapshot: dict | None) -> None:
        comparison = calculate_key_financial_ratios(snapshot)
        self.ratio_period_headers["current"].setText(
            str(comparison["current_period"] or "Latest FY")
        )
        self.ratio_period_headers["previous"].setText(
            str(comparison["previous_period"] or "Previous FY")
        )
        for ratio in comparison["rows"]:
            key = str(ratio["key"])
            current = ratio["current"]
            previous = ratio["previous"]
            unit = str(ratio["unit"])
            suffix = "%" if unit == "percent" else "x"
            current_label, previous_label, change_label = self.ratio_cells[key]
            current_label.setText(self._format(current, suffix=suffix))
            previous_label.setText(self._format(previous, suffix=suffix))
            if current is None or previous is None:
                change_label.setText("—")
            else:
                change = float(current) - float(previous)
                change_suffix = " pp" if unit == "percent" else "x"
                change_label.setText(f"{change:+.2f}{change_suffix}")

    def _update_principle_cards(
        self,
        snapshot: dict | None,
        current_price: float | None,
        bars: pd.DataFrame,
        sector: str,
        momentum_coverage: float = 0,
        momentum_score: float | None = None,
        momentum_metrics: dict[str, float | int | str | None] | None = None,
    ) -> None:
        scores = score_fundamental_principles(snapshot, current_price, bars, sector)
        self.current_principle_scores = scores
        for principle, (frame, value, detail) in self.principle_cards.items():
            if principle == "Momentum":
                if momentum_score is None:
                    frame.setStyleSheet("")
                    value.setText("Not scoreable")
                    detail.setText(
                        "Fetch daily NSE history to calculate price factors."
                        if bars.empty else
                        "Insufficient daily price history for the available factors."
                    )
                else:
                    frame.setStyleSheet(
                        f"QFrame#card {{ border: 1px solid {PALETTE['green']}; }}"
                    )
                    value.setText(f"{momentum_score:.0f} / 100")
                    factor_metrics = momentum_metrics or {}
                    factors = " · ".join(
                        f"{name}: {float(factor_metrics[key]):.0f}"
                        for name, key in (
                            ("Trend", "trend_factor"),
                            ("Volume", "volume_factor"),
                            ("Risk", "risk_factor"),
                        )
                        if factor_metrics.get(key) is not None
                    )
                    detail.setText(
                        f"{momentum_coverage:.0f}% profile coverage · "
                        f"{momentum_score / 10:.1f} / 10 evidence-fit · "
                        f"Price-only evidence{f' · {factors}' if factors else ''}"
                    )
                continue
            result = scores[principle]
            coverage = float(result["coverage"]) * 100
            score = result["score"]
            if score is not None:
                frame.setStyleSheet(
                    f"QFrame#card {{ border: 1px solid {PALETTE['green']}; }}"
                )
                value.setText(f"{float(score):.0f} / 100")
                detail.setText(
                    f"{coverage:.0f}% profile coverage · "
                    f"{float(score) / 10:.1f} / 10 evidence-fit · {result['detail']}"
                )
            else:
                frame.setStyleSheet("")
                value.setText("Not scoreable")
                missing = ", ".join(result["missing"])
                detail.setText(
                    f"No usable evidence available. Missing: {missing}"
                )

    def _update_fundamentals_status(
        self, symbol: str, cached: tuple[str, dict] | None
    ) -> None:
        if cached:
            fetched_at, payload = cached
            warnings = payload.get("warnings", [])
            status = f"NSE filings cached at {fetched_at} · refreshes every 24 hours."
            if warnings:
                status += f" Partial data: {'; '.join(warnings[:2])}"
            if symbol in self.fundamentals_errors:
                status += f" Latest refresh failed: {self.fundamentals_errors[symbol]}"
        elif symbol in self.fundamentals_errors:
            status = f"NSE filing refresh failed: {self.fundamentals_errors[symbol]}"
        elif symbol in self.fundamental_workers:
            status = "Fetching NSE quarterly XBRL financials, shareholding, and corporate actions…"
        else:
            status = "NSE quarterly filings have not been loaded."
        self.fundamentals_status.setText(status)

    def _fetch_fundamentals(self, symbol: str, force: bool = False) -> None:
        if not force and self.store.fundamentals_are_fresh(symbol, FUNDAMENTALS_TTL):
            return
        worker = self.fundamental_workers.get(symbol)
        if worker and worker.isRunning():
            return
        worker = FundamentalsWorker(symbol)
        self.fundamental_workers[symbol] = worker
        worker.complete.connect(self._fundamentals_finished)
        worker.finished.connect(
            lambda current_symbol=symbol, current_worker=worker:
            self._fundamentals_worker_finished(current_symbol, current_worker)
        )
        if symbol == self.current_symbol:
            self.fundamentals_status.setText(
                "Fetching NSE quarterly XBRL financials, shareholding, and corporate actions…"
            )
            self.refresh_fundamentals_button.setEnabled(False)
        worker.start()

    def _fundamentals_finished(
        self, symbol: str, snapshot: object, error: str
    ) -> None:
        if error:
            self.fundamentals_errors[symbol] = error
        elif isinstance(snapshot, dict):
            fetched_at = str(snapshot["fetched_at"])
            self.store.save_fundamentals(symbol, fetched_at, snapshot)
            self.fundamentals_errors.pop(symbol, None)
        if symbol == self.current_symbol:
            self.refresh()
        elif self.current_symbol in self.company_by_symbol:
            company = self.company_by_symbol[self.current_symbol]
            group = company.get("peer_group", "")
            if any(
                candidate == symbol and candidate != self.current_symbol
                and ((group and item.get("peer_group") == group)
                     or (not group and _sector_key(item.get("sector", "")) == _sector_key(company.get("sector", ""))))
                for candidate, item in self.company_by_symbol.items()
            ):
                self._update_peer_table(
                    self.current_symbol, company.get("sector", ""), group
                )

    def _fundamentals_worker_finished(
        self, symbol: str, worker: FundamentalsWorker
    ) -> None:
        if self.fundamental_workers.get(symbol) is worker:
            self.fundamental_workers.pop(symbol, None)
        worker.deleteLater()
        if symbol == self.current_symbol:
            self.refresh_fundamentals_button.setEnabled(True)
            self._update_fundamentals_status(symbol, self.store.load_fundamentals(symbol))

    def _set_kpi(self, name: str, value: str, detail: str) -> None:
        _, main, subtitle = self.kpi_cards[name]
        main.setText(value)
        subtitle.setText(detail)

    @staticmethod
    def _format(value: object, prefix: str = "", suffix: str = "", decimals: int = 2) -> str:
        if value is None or pd.isna(value):
            return "—"
        return f"{prefix}{float(value):,.{decimals}f}{suffix}"

    def manage_watchlist(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Stocks watchlist · maximum 5")
        dialog.resize(460, 560)
        layout = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText("Type a company name or NSE symbol to find a stock")
        layout.addWidget(search)
        stock_list = QListWidget()
        stock_list.setToolTip("Search by company name or ticker, then select up to five stocks.")
        selected = set(self.store.load_watchlist())
        saved_names = [
            f'{self.company_by_symbol[symbol]["name"]} ({symbol})'
            if symbol in self.company_by_symbol else symbol
            for symbol in sorted(selected)
        ]
        saved_label = QLabel("Saved watchlist: " + (", ".join(saved_names) if saved_names else "No stocks saved yet."))
        saved_label.setWordWrap(True)
        layout.addWidget(saved_label)
        for company in sorted(
            self.company_by_symbol.values(), key=lambda item: item["name"].casefold()
        ):
            item = QListWidgetItem(f'{company["name"]}  ·  {company["symbol"]}')
            item.setData(Qt.ItemDataRole.UserRole, company["symbol"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if company["symbol"] in selected else Qt.CheckState.Unchecked
            )
            stock_list.addItem(item)
        layout.addWidget(stock_list, 1)
        count_label = QLabel(f"{len(selected)} / 5 selected")
        layout.addWidget(count_label)
        buttons = QHBoxLayout()
        save = QPushButton("Save watchlist")
        cancel = QPushButton("Cancel")
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)

        def filter_stocks(query: str) -> None:
            normalized = query.strip().casefold()
            for index in range(stock_list.count()):
                item = stock_list.item(index)
                item.setHidden(normalized not in item.text().casefold())

        def selection_changed(item: QListWidgetItem) -> None:
            checked_symbols = [
                stock_list.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(stock_list.count())
                if stock_list.item(index).checkState() == Qt.CheckState.Checked
            ]
            if len(checked_symbols) > 5:
                item.setCheckState(Qt.CheckState.Unchecked)
                QMessageBox.warning(dialog, "Watchlist limit", "Select no more than 5 stocks.")
                checked_symbols = [
                    stock_list.item(index).data(Qt.ItemDataRole.UserRole)
                    for index in range(stock_list.count())
                    if stock_list.item(index).checkState() == Qt.CheckState.Checked
                ]
            count_label.setText(f"{len(checked_symbols)} / 5 selected")

        search.textChanged.connect(filter_stocks)
        stock_list.itemChanged.connect(selection_changed)
        save.clicked.connect(dialog.accept)
        cancel.clicked.connect(dialog.reject)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        symbols = [
            stock_list.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(stock_list.count())
            if stock_list.item(index).checkState() == Qt.CheckState.Checked
        ]
        self.store.set_watchlist(symbols)
        QMessageBox.information(
            self,
            "Watchlist saved",
            "Saved stocks: " + (", ".join(symbols) if symbols else "none") + ".",
        )

    def manage_stock_alert(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Saved stock alerts")
        dialog.resize(520, 360)
        layout = QVBoxLayout(dialog)
        alert_list = QListWidget()
        layout.addWidget(alert_list, 1)

        def refresh_alert_list() -> None:
            alert_list.clear()
            for alert in self.store.load_alerts():
                direction = str(alert["direction"]).capitalize()
                state = "Triggered" if alert["last_triggered_at"] else "Active"
                if not alert["enabled"]:
                    state = "Disabled"
                item = QListWidgetItem(
                    f'{alert["symbol"]} · {direction} ₹{float(alert["threshold"]):,.2f} · {state}'
                )
                item.setData(Qt.ItemDataRole.UserRole, int(alert["id"]))
                alert_list.addItem(item)
            if alert_list.count() == 0:
                alert_list.addItem("No saved alerts yet. Use Add alert to create one.")

        refresh_alert_list()
        actions = QHBoxLayout()
        add_alert = QPushButton("Add alert")
        delete_alert = QPushButton("Delete selected")
        close_alerts = QPushButton("Close")
        actions.addWidget(add_alert)
        actions.addWidget(delete_alert)
        actions.addWidget(close_alerts)
        layout.addLayout(actions)

        def add_and_refresh() -> None:
            self.create_stock_alert()
            refresh_alert_list()

        def delete_selected_alert() -> None:
            item = alert_list.currentItem()
            alert_id = item.data(Qt.ItemDataRole.UserRole) if item else None
            if alert_id is None:
                return
            self.store.delete_alert(int(alert_id))
            refresh_alert_list()

        add_alert.clicked.connect(add_and_refresh)
        delete_alert.clicked.connect(delete_selected_alert)
        close_alerts.clicked.connect(dialog.accept)
        dialog.exec()

    def create_stock_alert(self) -> None:
        stock_choices = [
            f'{item["symbol"]}  ·  {item["name"]}'
            for item in sorted(self.company_by_symbol.values(), key=lambda item: item["name"].casefold())
        ]
        current_choice = next(
            (index for index, choice in enumerate(stock_choices) if choice.startswith(self._selected_symbol() + "  ·")),
            0,
        )
        selected_stock, accepted = QInputDialog.getItem(
            self,
            "Stock-level alert",
            "Choose a stock (or type its name/symbol):",
            stock_choices,
            current_choice,
            True,
        )
        if not accepted:
            return
        symbol_text = selected_stock.split("·", 1)[0].strip().upper()
        company = self.company_by_symbol.get(symbol_text)
        if company is None:
            matches = [
                item for item in self.company_by_symbol.values()
                if item["name"].casefold() == selected_stock.strip().casefold()
            ]
            company = matches[0] if len(matches) == 1 else None
        if company is None:
            QMessageBox.warning(self, "Unknown stock", "Choose a listed stock from the suggestions or type its exact company name/symbol.")
            return
        symbol = company["symbol"]
        direction, accepted = QInputDialog.getItem(
            self,
            "Stock-level alert",
            f"Alert for {symbol} when price is:",
            ["Above", "Below"],
            0,
            False,
        )
        if not accepted:
            return
        threshold, accepted = QInputDialog.getDouble(
            self,
            "Stock-level alert",
            f"Target price in INR for {symbol}:",
            0.01,
            0.01,
            1000000.0,
            2,
        )
        if not accepted:
            return
        self.store.save_alert(symbol, direction.casefold(), threshold)
        QMessageBox.information(
            self,
            "Alert created",
            f"{symbol} will be marked when it moves {direction.lower()} ₹{threshold:,.2f}.",
        )

    def _evaluate_stock_alerts(self, symbol: str) -> None:
        alerts = [alert for alert in self.store.load_alerts(symbol) if alert["enabled"]]
        if not alerts:
            return
        price = None
        quote_entry = self.store.load_live_quote(symbol)
        if quote_entry:
            quote_payload = quote_entry[1]
            stock = quote_payload.get("stock", {})
            price = stock.get("lastTradedPrice")
        if price is None:
            bars, _ = self.store.load_bars(symbol)
            if not bars.empty:
                price = float(bars.iloc[-1]["Close"])
        if price is None:
            return
        triggered: list[str] = []
        for alert in alerts:
            threshold = float(alert["threshold"])
            condition = price >= threshold if alert["direction"] == "above" else price <= threshold
            if condition:
                if not alert["last_triggered_at"]:
                    triggered.append(
                        f'{symbol}: ₹{price:,.2f} is {alert["direction"]} target ₹{threshold:,.2f}'
                    )
                self.store.trigger_alert(int(alert["id"]))
        if triggered:
            self.connection_status.setText("Stock alert triggered: " + "; ".join(triggered))

    def manage_portfolio(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Saved portfolios")
        dialog.resize(520, 380)
        layout = QVBoxLayout(dialog)
        portfolio_list = QListWidget()
        layout.addWidget(portfolio_list, 1)

        def refresh_portfolios(select_id: int | None = None) -> None:
            portfolio_list.clear()
            selected_row = -1
            for portfolio in self.store.load_portfolios():
                item = QListWidgetItem(portfolio["name"])
                item.setData(Qt.ItemDataRole.UserRole, int(portfolio["id"]))
                portfolio_list.addItem(item)
                if int(portfolio["id"]) == select_id:
                    selected_row = portfolio_list.count() - 1
            if portfolio_list.count() == 0:
                portfolio_list.addItem("No portfolios saved yet. Use Create portfolio to begin.")
            if selected_row >= 0:
                portfolio_list.setCurrentRow(selected_row)
            elif portfolio_list.count() and portfolio_list.item(0).data(Qt.ItemDataRole.UserRole) is not None:
                portfolio_list.setCurrentRow(0)

        refresh_portfolios()
        actions = QHBoxLayout()
        view_portfolio = QPushButton("View holdings")
        add_holding = QPushButton("Add / update holding")
        create_portfolio = QPushButton("Create portfolio")
        close_portfolios = QPushButton("Close")
        for button in (view_portfolio, add_holding, create_portfolio, close_portfolios):
            actions.addWidget(button)
        layout.addLayout(actions)

        def selected_portfolio() -> dict | None:
            item = portfolio_list.currentItem()
            portfolio_id = item.data(Qt.ItemDataRole.UserRole) if item else None
            if portfolio_id is None:
                return None
            return next(
                (portfolio for portfolio in self.store.load_portfolios()
                 if int(portfolio["id"]) == int(portfolio_id)),
                None,
            )

        def view_selected_portfolio() -> None:
            portfolio = selected_portfolio()
            if portfolio:
                self._show_portfolio_summary(portfolio)

        def add_to_selected_portfolio() -> None:
            portfolio = selected_portfolio()
            if portfolio:
                self._add_portfolio_holding(portfolio)

        def create_new_portfolio() -> None:
            name, accepted = QInputDialog.getText(self, "New portfolio", "Portfolio name:")
            if not accepted or not name.strip():
                return
            portfolio_id = self.store.create_portfolio(name.strip())
            refresh_portfolios(portfolio_id)

        view_portfolio.clicked.connect(view_selected_portfolio)
        add_holding.clicked.connect(add_to_selected_portfolio)
        create_portfolio.clicked.connect(create_new_portfolio)
        close_portfolios.clicked.connect(dialog.accept)
        portfolio_list.itemDoubleClicked.connect(lambda _item: view_selected_portfolio())
        dialog.exec()

    def _add_portfolio_holding(self, portfolio: dict) -> None:
        name = str(portfolio["name"])
        symbol, accepted = QInputDialog.getItem(
            self,
            name,
            "Add or replace a holding:",
            [company["symbol"] for company in self.company_by_symbol.values()],
            0,
            False,
        )
        if not accepted:
            return
        quantity, accepted = QInputDialog.getDouble(
            self, name, f"Quantity for {symbol}:", 1.0, 0.0001, 100000000.0, 4
        )
        if not accepted:
            return
        average_cost, accepted = QInputDialog.getDouble(
            self, name, f"Average purchase price for {symbol}:", 0.01, 0.01, 1000000.0, 2
        )
        if not accepted:
            return
        self.store.save_holding(int(portfolio["id"]), symbol, quantity, average_cost)
        self._show_portfolio_summary(portfolio)

    def _show_portfolio_summary(self, portfolio: dict) -> None:
        lines = []
        total_cost = 0.0
        total_value = 0.0
        known_unrealized_pnl = 0.0
        value_count = 0
        holdings = self.store.load_holdings(int(portfolio["id"]))
        for holding in holdings:
            symbol = holding["symbol"]
            quote_entry = self.store.load_live_quote(symbol)
            price = None
            if quote_entry:
                price = _safe_ui_float(quote_entry[1].get("stock", {}).get("lastTradedPrice"))
            if price is None:
                bars, _ = self.store.load_bars(symbol)
                if not bars.empty:
                    price = _safe_ui_float(bars.iloc[-1]["Close"])
            quantity = float(holding["quantity"])
            cost = quantity * float(holding["average_cost"])
            total_cost += cost
            if price is not None:
                market_value = quantity * price
                total_value += market_value
                known_unrealized_pnl += market_value - cost
                value_count += 1
                pnl = market_value - cost
                lines.append(
                    f'{symbol}: {quantity:.4f} units · average cost ₹{float(holding["average_cost"]):,.2f} '
                    f'· value ₹{market_value:,.2f} · P/L ₹{pnl:,.2f}'
                )
            else:
                lines.append(
                    f'{symbol}: {quantity:.4f} units · average cost ₹{float(holding["average_cost"]):,.2f} '
                    "· current value unavailable (no quote or cached price)"
                )
        if value_count:
            lines.append(f"Known market value: ₹{total_value:,.2f}")
            lines.append(f"Total cost basis: ₹{total_cost:,.2f}")
            lines.append(f"Known unrealized P/L: ₹{known_unrealized_pnl:,.2f}")
        QMessageBox.information(
            self,
            f'Portfolio: {portfolio["name"]}',
            "\n".join(lines) if lines else "This portfolio has no holdings yet. Use Add / update holding to add stocks.",
        )

    def _ai_research_context(self, symbol: str) -> str:
        company = self.company_by_symbol[symbol]
        bars, source = self.store.load_bars(symbol)
        fundamentals_entry = self.store.load_fundamentals(symbol)
        fundamentals = fundamentals_entry[1] if fundamentals_entry else None
        comparison = calculate_key_financial_ratios(fundamentals)
        ratio_lines = []
        for ratio in comparison["rows"]:
            unit = "%" if ratio["unit"] == "percent" else "x"
            current = self._format(ratio["current"], suffix=unit)
            previous = self._format(ratio["previous"], suffix=unit)
            ratio_lines.append(f"{ratio['name']}: {current} (previous: {previous})")

        provider_metrics = self.tickertape_data.get(symbol, {})
        provider_lines = [
            f"Tickertape {name}: {self._format(provider_metrics.get(key), prefix='₹' if key in {'price', 'market_cap_crore'} else '', suffix=' crore' if key == 'market_cap_crore' else 'x' if key in {'pe', 'debt_equity'} else '%' if key == 'roce' else '')}"
            for key, name in (
                ("price", "latest price"),
                ("market_cap_crore", "market cap"),
                ("pe", "P/E"),
                ("roce", "ROCE"),
                ("debt_equity", "debt/equity"),
            )
            if provider_metrics.get(key) is not None
        ]
        statement_lines = []
        statements = self.tickertape_financial_statements.get(symbol, {})
        for statement_key, payload in statements.items():
            periods, rows = parse_statement_table(payload)
            if not rows:
                continue
            period_columns = periods[:5]
            for label, values in rows[:50]:
                selected_values = values[:len(period_columns)]
                statement_lines.append(
                    f"{statement_key} · {label}: "
                    + "; ".join(
                        f"{period}: {value}"
                        for period, value in zip(period_columns, selected_values)
                    )
                )
        events = self.company_events.get(symbol, [])
        event_lines = [f"{event['date']}: {event['headline']}" for event in events[:5]]
        recent_prices = "No cached OHLCV history."
        if not bars.empty:
            recent_prices = bars.tail(10).to_csv(index=False, float_format="%.4f")
        quote_entry = self.store.load_live_quote(symbol)
        latest_quote = "unavailable"
        if quote_entry:
            latest_quote = str(
                quote_entry[1].get("stock", {}).get("lastTradedPrice", "unavailable")
            )
        data_sections = []
        if fundamentals:
            data_sections.append("NSE filings and calculated ratios")
        if provider_lines:
            data_sections.append("Tickertape quote and metrics")
        if statement_lines:
            data_sections.append("Tickertape financial statements")
        if not bars.empty:
            data_sections.append("cached daily price history")
        if event_lines:
            data_sections.append("NSE announcements")
        refresh_error = self.fundamentals_errors.get(symbol, "")
        fundamentals_status = (
            f"NSE filing refresh issue: {refresh_error}" if refresh_error
            else "NSE filing snapshot is not cached; use Refresh NSE filings to load it."
            if not fundamentals else ""
        )
        return (
            f"Selected company: {symbol} — {company['name']} ({company['sector']}). "
            "When the user asks for this company, summarize the supplied company data first; "
            "do not claim no company data was provided if any section below contains figures.\n"
            f"Available research sections: {', '.join(data_sections) or 'No cached numeric research data'}\n"
            f"Latest cached NSE quote: {latest_quote}; price history source: {source or 'unavailable'}\n"
            f"Key annual ratios (NSE filings):\n{chr(10).join(ratio_lines) or 'unavailable'}\n"
            f"Other provider metrics:\n{chr(10).join(provider_lines) or 'unavailable'}\n"
            f"Tickertape statements (reported values; not independently verified):\n"
            f"{chr(10).join(statement_lines) or 'not loaded'}\n"
            f"Latest NSE announcements:\n{chr(10).join(event_lines) or 'not loaded'}\n"
            f"Recent daily price rows (CSV):\n{recent_prices}\n"
            f"Data status: {fundamentals_status or 'Use only these cached/provider values; report missing values explicitly.'}"
        )

    def open_ai_research_chat(self) -> None:
        providers = ["Gemini (free tier)", "Ollama (local)", "OpenAI-compatible"]
        configured_provider = os.environ.get("AIVA_AI_PROVIDER", "Gemini (free tier)")
        provider, accepted = QInputDialog.getItem(
            self, "AI research provider", "Choose an AI chat provider:",
            providers, max(0, providers.index(configured_provider) if configured_provider in providers else 0), False,
        )
        if not accepted:
            return

        if provider == "Gemini (free tier)":
            provider_key = "gemini"
            endpoint = "https://generativelanguage.googleapis.com/v1beta"
            model = os.environ.get("AIVA_GEMINI_MODEL", "gemini-2.0-flash").strip()
            api_key = os.environ.get("AIVA_GEMINI_API_KEY", "").strip()
            if not api_key:
                api_key, accepted = QInputDialog.getText(
                    self, "Gemini API key",
                    "Enter your Gemini API key (kept in memory for this session only):",
                    QLineEdit.EchoMode.Password,
                )
                if not accepted or not api_key.strip():
                    return
                api_key = api_key.strip()
            provider_label = "Google Gemini (remote; check current free-tier limits)"
        elif provider == "Ollama (local)":
            provider_key = "ollama"
            endpoint = os.environ.get("AIVA_OLLAMA_URL", "http://localhost:11434/api/chat").strip()
            model = os.environ.get("AIVA_OLLAMA_MODEL", "llama3.2").strip()
            api_key = ""
            provider_label = f"Ollama at {endpoint} (local; prompts stay on this device if Ollama is local)"
        else:
            provider_key = "openai-compatible"
            endpoint = os.environ.get("AIVA_AI_API_URL", "https://api.openai.com/v1/chat/completions").strip()
            model = os.environ.get("AIVA_AI_MODEL", "gpt-4o-mini").strip()
            api_key = self.ai_api_key
            if not api_key:
                api_key, accepted = QInputDialog.getText(
                    self, "AI provider API key",
                    "Enter an OpenAI-compatible API key (kept in memory for this session only):",
                    QLineEdit.EchoMode.Password,
                )
                if not accepted or not api_key.strip():
                    return
                api_key = api_key.strip()
                self.ai_api_key = api_key
            provider_label = f"OpenAI-compatible remote provider: {endpoint}"

        if provider_key != "ollama" and provider_key not in self.ai_data_sharing_confirmed:
            answer = QMessageBox.question(
                self,
                "AI research data sharing",
                "Your question and selected-company cached quote, ratios, Tickertape financial statements and metrics, "
                "announcements, and recent prices "
                f"will be sent to {provider_label}. The provider may process/store requests and free tiers "
                "may have usage limits. AIVA does not save your API key or chat transcript. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.ai_data_sharing_confirmed.add(provider_key)
        elif provider_key == "ollama":
            answer = QMessageBox.question(
                self,
                "Local AI research chat",
                f"AIVA will send your question and selected-company cached research, including any loaded Tickertape statements, to {endpoint}. "
                "Confirm this is your own trusted local Ollama service; AIVA cannot verify where a custom server forwards data.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        dialog = AIChatDialog(
            self, provider_key, api_key, endpoint, model,
            self._ai_research_context(self.current_symbol),
        )
        dialog.exec()

    def export_research_pdf(self) -> None:
        symbol = self._selected_symbol()
        company = self.company_by_symbol[symbol]
        bars, source = self.store.load_bars(symbol)
        quote_entry = self.store.load_live_quote(symbol)
        fundamentals_entry = self.store.load_fundamentals(symbol)
        fundamentals = fundamentals_entry[1] if fundamentals_entry else None
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export research PDF",
            f"{symbol.lower()}-aiva-research.pdf",
            "PDF files (*.pdf)",
        )
        if not path:
            return
        try:
            latest_price = None
            if quote_entry:
                latest_price = quote_entry[1].get("stock", {}).get("lastTradedPrice")
            if latest_price is None and not bars.empty:
                latest_price = float(bars.iloc[-1]["Close"])
            analysis = analyze_bars(bars) if not bars.empty else None
            technical_rows = ""
            if analysis:
                metrics = analysis.metrics
                technical_rows = "".join(
                    f"<tr><td>{html.escape(label)}</td><td>{html.escape(value)}</td></tr>"
                    for label, value in (
                        ("Close", f"₹{metrics['close']:,.2f}" if metrics["close"] is not None else "Unavailable"),
                        ("Momentum score", f"{analysis.score:.0f}/100" if analysis.score is not None else "Not scoreable"),
                        ("RSI 14", f"{metrics['rsi14']:.2f}" if metrics["rsi14"] is not None else "Unavailable"),
                        ("MACD", f"{metrics['macd']:.4f}" if metrics["macd"] is not None else "Unavailable"),
                        ("ATR 14", f"₹{metrics['atr14']:,.2f}" if metrics["atr14"] is not None else "Unavailable"),
                        ("Volatility 60D", f"{metrics['volatility60_pct']:.2f}%" if metrics["volatility60_pct"] is not None else "Unavailable"),
                        ("Maximum drawdown", f"{metrics['max_drawdown252_pct']:.2f}%" if metrics["max_drawdown252_pct"] is not None else "Unavailable"),
                        ("SMA 50", f"₹{metrics['sma50']:,.2f}" if metrics["sma50"] is not None else "Unavailable"),
                        ("SMA 200", f"₹{metrics['sma200']:,.2f}" if metrics["sma200"] is not None else "Unavailable"),
                        ("52-week low", f"₹{metrics['low52w']:,.2f}" if metrics["low52w"] is not None else "Unavailable"),
                        ("52-week high", f"₹{metrics['high52w']:,.2f}" if metrics["high52w"] is not None else "Unavailable"),
                    )
                )
            ratio_comparison = calculate_key_financial_ratios(fundamentals)
            ratio_rows = []
            for ratio in ratio_comparison["rows"]:
                suffix = "%" if ratio["unit"] == "percent" else "x"
                current = ratio["current"]
                previous = ratio["previous"]
                current_text = self._format(current, suffix=suffix)
                previous_text = self._format(previous, suffix=suffix)
                if current is None or previous is None:
                    change_text = "—"
                else:
                    change_suffix = " pp" if ratio["unit"] == "percent" else "x"
                    change_text = f"{float(current) - float(previous):+.2f}{change_suffix}"
                ratio_rows.append(
                    "<tr>"
                    f"<td>{html.escape(str(ratio['name']))}</td>"
                    f"<td>{html.escape(str(ratio['definition']))}</td>"
                    f"<td>{html.escape(current_text)}</td>"
                    f"<td>{html.escape(previous_text)}</td>"
                    f"<td>{html.escape(change_text)}</td></tr>"
                )
            ratio_table = "".join(ratio_rows) or '<tr><td colspan="5">No ratio definitions available.</td></tr>'

            announcements = self.company_events.get(symbol, [])[:5]
            announcement_rows = []
            for event in announcements:
                date_text = html.escape(str(event.get("date", "Date unavailable")))
                headline = html.escape(str(event.get("headline", "")))
                url = str(event.get("url", "")).strip()
                if url:
                    safe_url = html.escape(url, quote=True)
                    headline = f'<a href="{safe_url}">{headline}</a>'
                announcement_rows.append(f"<tr><td>{date_text}</td><td>{headline}</td></tr>")
            event_status = self.company_event_errors.get(
                symbol, "NSE announcements are not loaded in this session."
            )
            announcement_table = "".join(announcement_rows) or (
                f'<tr><td colspan="2">{html.escape(event_status)}</td></tr>'
            )

            dividend_rows = []
            actions = fundamentals.get("corporate_actions", []) if fundamentals else []
            dividend_actions = []
            for action in actions:
                if not isinstance(action, dict):
                    continue
                description = str(
                    action.get("purpose") or action.get("subject") or action.get("actionType") or ""
                ).strip()
                action_type = str(action.get("actionType", "")).strip()
                if "dividend" in (description + " " + action_type).casefold():
                    dividend_actions.append((action, description))
            dividend_actions.sort(
                key=lambda item: str(item[0].get("exDate") or item[0].get("ex_date") or ""),
                reverse=True,
            )
            for action, description in dividend_actions[:10]:
                event_date = str(
                    action.get("exDate") or action.get("ex_date") or action.get("recordDate")
                    or action.get("record_date") or "Date unavailable"
                )
                action_type = str(action.get("actionType", "")).strip()
                dividend_rows.append(
                    f"<tr><td>{html.escape(event_date)}</td>"
                    f"<td>{html.escape(action_type or 'Dividend')}</td>"
                    f"<td>{html.escape(description or 'Dividend')}</td></tr>"
                )
            dividend_table = "".join(dividend_rows) or (
                '<tr><td colspan="3">No dividend corporate actions were available in the cached NSE filing snapshot.</td></tr>'
            )

            price_rows = []
            for row in bars.itertuples(index=False):
                date_text = html.escape(pd.to_datetime(row.Date).strftime("%Y-%m-%d"))
                price_rows.append(
                    f"<tr><td>{date_text}</td><td>{float(row.Open):.4f}</td>"
                    f"<td>{float(row.High):.4f}</td><td>{float(row.Low):.4f}</td>"
                    f"<td>{float(row.Close):.4f}</td><td>{float(row.Volume):.2f}</td></tr>"
                )
            price_table = "".join(price_rows) or (
                '<tr><td colspan="6">No cached daily OHLCV history is available.</td></tr>'
            )

            watchlist = ", ".join(self.store.load_watchlist()) or "None"
            portfolios = []
            for portfolio in self.store.load_portfolios():
                holdings = self.store.load_holdings(int(portfolio["id"]))
                holding_text = ", ".join(
                    f"{holding['symbol']} {holding['quantity']:.4f}@₹{holding['average_cost']:.2f}"
                    for holding in holdings
                ) or "No holdings"
                portfolios.append(f"{html.escape(portfolio['name'])}: {html.escape(holding_text)}")
            snapshot_status = (
                f"Cached at {html.escape(str(fundamentals_entry[0]))}"
                if fundamentals_entry else "No cached NSE filing snapshot"
            )
            csv_path = Path(path).with_suffix(".csv")
            if not bars.empty:
                csv_output = bars.copy()
                csv_output.insert(0, "Symbol", symbol)
                csv_output["Source"] = source or "Unavailable"
                csv_output.to_csv(csv_path, index=False, float_format="%.8f")

            html_content = f"""
            <html><head><meta charset="utf-8"><style>
            body {{ font-family: sans-serif; color: #172033; }}
            table {{ border-collapse: collapse; width: 100%; font-size: 8pt; }}
            th, td {{ border: 1px solid #9aa8b8; padding: 3px 5px; }}
            th {{ background: #e7edf4; }}
            thead {{ display: table-header-group; }}
            .prices {{ font-family: monospace; font-size: 7pt; }}
            </style></head><body>
            <h1>AIVA Research Report</h1>
            <h2>{html.escape(symbol)} · {html.escape(company['name'])}</h2>
            <p><b>Sector:</b> {html.escape(company['sector'])}<br>
            <b>Latest available price:</b> {('₹{:,.2f}'.format(float(latest_price)) if latest_price is not None else 'Unavailable')}<br>
            <b>Market data source:</b> {html.escape(source or 'Unavailable')}<br>
            <b>Financial filing snapshot:</b> {snapshot_status}</p>
            <h3>Technical analysis</h3>
            <table><thead><tr><th>Metric</th><th>Value</th></tr></thead><tbody>{technical_rows or '<tr><td colspan="2">No cached history for analysis.</td></tr>'}</tbody></table>
            <h3>Key financial ratios · {html.escape(str(ratio_comparison['current_period'] or 'Latest FY'))} vs {html.escape(str(ratio_comparison['previous_period'] or 'Previous FY'))}</h3>
            <table><thead><tr><th>Ratio</th><th>Definition</th><th>Latest</th><th>Previous</th><th>Change</th></tr></thead><tbody>{ratio_table}</tbody></table>
            <h3>Latest NSE announcements and events</h3>
            <table><thead><tr><th>Date</th><th>Disclosure</th></tr></thead><tbody>{announcement_table}</tbody></table>
            <h3>NSE dividend corporate actions</h3>
            <table><thead><tr><th>Ex/record date</th><th>Type</th><th>Details as reported</th></tr></thead><tbody>{dividend_table}</tbody></table>
            <h3>Historical prices · CSV columns</h3>
            <p>Date, Open, High, Low, Close, Volume. {len(bars)} rows; values are the cached daily OHLCV data. A companion CSV is saved beside this PDF as {html.escape(csv_path.name) if not bars.empty else 'not available'}.</p>
            <table class="prices"><thead><tr><th>Date</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th></tr></thead><tbody>{price_table}</tbody></table>
            <h3>Watchlist</h3><p>{html.escape(watchlist)}</p>
            <h3>Portfolios</h3><p>{'<br>'.join(portfolios) if portfolios else 'No portfolios created'}</p>
            <p><b>Educational disclaimer:</b> {html.escape(DISCLAIMER)} This report is not investment advice.</p>
            </body></html>
            """
            printer = QPrinter(QPrinter.PrinterMode.ScreenResolution)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(path)
            document = QTextDocument()
            document.setHtml(html_content)
            document.print_(printer)
            exported_files = f"Research report saved to:\n{path}"
            if not bars.empty:
                exported_files += f"\nHistorical price CSV saved to:\n{csv_path}"
            QMessageBox.information(self, "PDF exported", exported_files)
        except (OSError, RuntimeError, ValueError) as error:
            QMessageBox.critical(self, "PDF export failed", str(error))

    def import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import daily OHLCV CSV", "", "CSV files (*.csv)")
        if not path:
            return
        try:
            frame = pd.read_csv(path)
            columns = {column.casefold(): column for column in frame.columns}
            if "symbol" in columns:
                frame = frame.rename(columns={columns["symbol"]: "Symbol"})
            symbol = str(frame["Symbol"].iloc[0]).strip().upper() if "Symbol" in frame.columns else self._selected_symbol()
            if symbol not in self.company_by_symbol:
                raise ValueError(f"{symbol} is not in the configured company universe.")
            frame.columns = [column.strip().title() for column in frame.columns]
            self.store.save_bars(
                symbol, frame, f"CSV import: {Path(path).name}", replace_existing=True
            )
            self.company_picker.setCurrentIndex(self.company_picker.findData(symbol))
            self.refresh()
            QMessageBox.information(self, "Import complete", f"Imported {len(frame)} rows for {symbol}.")
        except (OSError, ValueError, KeyError, pd.errors.ParserError) as error:
            QMessageBox.critical(self, "Import failed", str(error))

    def export_csv(self) -> None:
        symbol = self._selected_symbol()
        bars, source = self.store.load_bars(symbol)
        if bars.empty:
            QMessageBox.warning(self, "Export unavailable", "There is no cached price history to export.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export analysis CSV", f"{symbol.lower()}-technical-analysis.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        try:
            analysis = analyze_bars(bars)
            output = bars.copy()
            output.insert(0, "Symbol", symbol)
            output["Source"] = source
            output["Disclaimer"] = DISCLAIMER
            output.to_csv(path, index=False)
            summary_path = Path(path).with_name(Path(path).stem + "-summary.json")
            summary_path.write_text(
                json.dumps(
                    {
                        "symbol": symbol,
                        "as_of": analysis.metrics["as_of"],
                        "price_only_score": analysis.score,
                        "rating_1_to_10": analysis.rating,
                        "price_profile_coverage_percent": analysis.available_weight,
                        "confidence": analysis.confidence,
                        "dispersion_band_1y": [analysis.band_low, analysis.band_high],
                        "disclaimer": DISCLAIMER,
                        "source": source,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            QMessageBox.information(self, "Export complete", f"Saved price history and summary:\n{path}")
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, "Export failed", str(error))

    def connect_research_provider(self, provider: str) -> None:
        client = self.oauth_clients.get(provider)
        if client is None:
            self.provider_status.setText(
                f"{provider.title()} MCP endpoint or read-only OAuth scope is not configured."
            )
            return
        worker = self.research_provider_workers.get(provider)
        if worker and worker.isRunning():
            return

        if provider != "tickertape":
            self.provider_status.setText(f"{provider.title()} connection is not available in this interface.")
            return
        button = self.tickertape_connect_button
        button.setEnabled(False)
        self.provider_status.setText(
            f"Connecting to {provider.title()}…"
        )
        worker = ResearchProviderWorker(self.store, provider, client)
        self.research_provider_workers[provider] = worker
        worker.complete.connect(self.research_provider_finished)
        worker.finished.connect(
            lambda name=provider, current_worker=worker:
            self._research_provider_worker_finished(name, current_worker)
        )
        worker.start()

    def research_provider_finished(
        self, provider: str, _timestamp: str, tools: object, error: str
    ) -> None:
        if error:
            self.research_provider_errors[provider] = error
            self.provider_status.setText(
                f"{provider.title()} connection failed. Check the endpoint, OAuth authorization, and read scope."
            )
            self.provider_status.setToolTip(error)
            if provider == "tickertape":
                history_error = self.history_errors.get(self.current_symbol)
                if history_error:
                    self.connection_status.setText(
                        f"Tickertape unavailable; NSE history also failed for {self.current_symbol}"
                    )
                    self.connection_status.setToolTip(
                        f"NSE history: {history_error}\nTickertape: {error}"
                    )
            return
        if not isinstance(tools, list):
            self.research_provider_errors[provider] = "MCP returned an invalid tool catalogue."
            self.provider_status.setText(
                f"{provider.title()} returned an invalid tool catalogue."
            )
            return
        self.research_provider_tools[provider] = tools
        self.research_provider_errors.pop(provider, None)
        if provider == "tickertape":
            try:
                validate_tool_schemas(tools)
            except ValueError as schema_error:
                self.tickertape_connected = False
                self.provider_status.setText(
                    "Tickertape authorized, but its company-data tools are incompatible."
                )
                self.provider_status.setToolTip(str(schema_error))
                return
            self.tickertape_connected = True
            self.tickertape_tools = tools
            self.tickertape_errors.clear()
            self.tickertape_data.clear()
            self.tickertape_financial_statements.clear()
            self.tickertape_statement_errors.clear()
            self.tickertape_history.clear()
            self.tickertape_history_errors.clear()
            self.provider_status.setText(
                f"Tickertape authorized · {len(tools)} tools discovered. Loading company and peer data…"
            )
            company = self.company_by_symbol[self.current_symbol]
            self._update_peer_table(
                self.current_symbol, company.get("sector", ""), company.get("peer_group", "")
            )
        else:
            self.provider_status.setText(
                f"{provider.title()} authorized · {len(tools)} tools discovered."
            )
            self.provider_status.setToolTip(
                json.dumps(tools, ensure_ascii=True, indent=2)[:8000]
            )

    def _research_provider_worker_finished(
        self, provider: str, worker: ResearchProviderWorker
    ) -> None:
        if self.research_provider_workers.get(provider) is worker:
            self.research_provider_workers.pop(provider, None)
        if provider == "tickertape":
            self.tickertape_connect_button.setEnabled(provider in self.oauth_clients)
        worker.deleteLater()

    def start_discovery(self) -> None:
        configured = {
            name: self.endpoints[name]
            for name in ("nse-bhavcopy", "cm-market")
            if self.endpoints.get(name)
        }
        if not configured:
            self.connection_status.setText("MCP endpoints not configured · offline cache active")
            self.history_tools_available = False
            self.quote_tools_available = False
            self.search_tools_available = False
            self.fetch_button.setEnabled(False)
            self.quote_button.setEnabled(False)
            self.discover_button.setEnabled(True)
            return
        if hasattr(self, "discovery_worker") and self.discovery_worker.isRunning():
            return
        self.connection_status.setText("Discovering live MCP tool catalogues…")
        self.discover_button.setEnabled(False)
        self.discovery_worker = DiscoveryWorker(self.store, configured)
        self.discovery_worker.complete.connect(self.discovery_finished)
        self.discovery_worker.start()

    def discovery_finished(self, discovered: dict, errors: dict) -> None:
        self.discover_button.setEnabled(True)
        tools = {item.get("name") for item in discovered.get("nse-bhavcopy", [])}
        self.history_tools_available = {
            "get_stock_history",
            "get_corporate_actions",
        }.issubset(tools)
        self.search_tools_available = bool(
            {"search_symbols", "nse_lookup_symbol"}.intersection(tools)
        )
        quote_tool_names = {
            item.get("name") for item in discovered.get("cm-market", [])
        }
        self.quote_tools_available = "cm_get_stock_quote" in quote_tool_names
        self.fetch_button.setEnabled(
            self.history_tools_available and bool(self.endpoints.get("nse-bhavcopy"))
        )
        self.quote_button.setEnabled(
            self.quote_tools_available and bool(self.endpoints.get("cm-market"))
        )
        if errors:
            details = "; ".join(f"{name}: {error}" for name, error in errors.items())
            self.connection_status.setText(
                "Some MCP discovery failed · cached data remains available"
            )
            QMessageBox.warning(self, "NSE MCP discovery failed", details)
        elif discovered:
            counts = ", ".join(
                f"{name}: {len(server_tools)} tools"
                for name, server_tools in discovered.items()
            )
            self.connection_status.setText(f"Tool catalogues discovered · {counts}")
        else:
            self.connection_status.setText("MCP endpoints not configured · offline cache active")
        if not self.history_tools_available and discovered.get("nse-bhavcopy"):
            self.connection_status.setText(
                "NSE connected · historical OHLCV or corporate-action tool unavailable"
            )
        company = self.company_by_symbol.get(self.current_symbol, {})
        self._update_peer_table(
            self.current_symbol, company.get("sector", ""), company.get("peer_group", "")
        )
        self._ensure_market_history(self.current_symbol)

    def fetch_selected_history(self) -> None:
        symbol = self._selected_symbol()
        if self.history_tools_available and self.endpoints.get("nse-bhavcopy"):
            self._start_history_fetch(symbol, automatic=False)
        else:
            if self.tickertape_connected:
                self._fetch_tickertape_history(symbol, force=True)
            else:
                self.tickertape_history_errors.pop(symbol, None)
                self._request_tickertape_fallback(symbol)
                self.connection_status.setText(
                    f"Connecting to Tickertape to load history for {symbol}…"
                )

    def _start_history_fetch(self, symbol: str, automatic: bool) -> None:
        endpoint = self.endpoints.get("nse-bhavcopy", "")
        if not endpoint or not self.history_tools_available:
            if automatic:
                if self.tickertape_connected:
                    self._fetch_tickertape_history(symbol)
                return
            QMessageBox.warning(
                self,
                "NSE history unavailable",
                "The NSE history and corporate-action tools were not found in the live catalogue.",
            )
            return
        if hasattr(self, "history_worker") and self.history_worker.isRunning():
            return
        start_date = self.start_date.date().toPython()
        end_date = self.end_date.date().toPython()
        if start_date > end_date:
            if not automatic:
                QMessageBox.warning(
                    self, "Invalid date range", "The From date must be on or before the To date."
                )
            return
        self.history_errors.pop(symbol, None)
        if automatic:
            self.automatic_history_symbols.add(symbol)
        else:
            self.automatic_history_symbols.discard(symbol)
        self.fetch_button.setEnabled(False)
        self.connection_status.setText(
            f"Fetching {symbol} from {start_date:%Y-%m-%d} to {end_date:%Y-%m-%d}; "
            "checking corporate actions…"
        )
        self.range_picker.setEnabled(False)
        self.start_date.setEnabled(False)
        self.end_date.setEnabled(False)
        self.history_worker = HistoryWorker(symbol, endpoint, start_date, end_date)
        self.history_worker.complete.connect(self.history_fetch_finished)
        self.history_worker.finished.connect(
            lambda current_symbol=symbol: self._history_worker_finished(current_symbol)
        )
        self.history_worker.start()

    def history_fetch_finished(
        self,
        symbol: str,
        bars: object,
        actions: object,
        tools: object,
        discovered_at: str,
        source: str,
        error: str,
    ) -> None:
        automatic = symbol in self.automatic_history_symbols
        self.automatic_history_symbols.discard(symbol)
        self.fetch_button.setEnabled(self.history_tools_available)
        self.range_picker.setEnabled(True)
        self.start_date.setEnabled(True)
        self.end_date.setEnabled(True)
        if error:
            self.history_errors[symbol] = error
            tickertape_worker = self.research_provider_workers.get("tickertape")
            tickertape_connecting = bool(
                tickertape_worker and tickertape_worker.isRunning()
            )
            if self.tickertape_connected:
                self.connection_status.setText(
                    f"NSE history unavailable for {symbol} · trying Tickertape fallback"
                )
                self._fetch_tickertape_history(symbol, force=not automatic)
            elif tickertape_connecting:
                self.connection_status.setText(
                    f"NSE history unavailable for {symbol} · waiting for Tickertape fallback"
                )
            elif "tickertape" in self.oauth_clients:
                self.connection_status.setText(
                    f"NSE history unavailable for {symbol} · connecting to Tickertape fallback"
                )
                self._request_tickertape_fallback(symbol)
            else:
                self.connection_status.setText(
                    f"NSE history fetch failed for {symbol} · cached data unchanged"
                )
                self.connection_status.setToolTip(error)
                if not automatic:
                    QMessageBox.warning(
                        self, "NSE history fetch failed", error
                    )
            if symbol == self.current_symbol:
                self.refresh()
            return
        if not isinstance(bars, pd.DataFrame) or not isinstance(actions, list) or not isinstance(tools, list):
            message = "The fetch returned data in an unexpected format."
            self.history_errors[symbol] = message
            self.connection_status.setText("NSE history fetch failed · trying Tickertape fallback")
            if self.tickertape_connected:
                self._fetch_tickertape_history(symbol, force=not automatic)
            elif "tickertape" in self.oauth_clients:
                self._request_tickertape_fallback(symbol)
            elif not automatic:
                QMessageBox.critical(self, "Invalid NSE response", message)
            if symbol == self.current_symbol:
                self.refresh()
            return

        self.history_errors.pop(symbol, None)
        self.tickertape_history.pop(symbol, None)
        self.tickertape_history_errors.pop(symbol, None)
        self.store.save_catalogue(
            "nse-bhavcopy",
            self.endpoints["nse-bhavcopy"],
            tools,
            discovered_at,
        )
        self.store.save_corporate_actions(symbol, actions)
        self.store.save_bars(symbol, bars, source, replace_existing=True)
        self.company_picker.setCurrentIndex(self.company_picker.findData(symbol))
        self.refresh()
        self.connection_status.setText(
            f"NSE history imported · {len(bars):,} trading days · {len(actions)} corporate actions checked"
        )
        if not automatic:
            QMessageBox.information(
                self,
                "NSE history updated",
                f"Imported {len(bars):,} OHLCV rows for {symbol}.\n"
                f"Requested range: {self.start_date.date().toString('yyyy-MM-dd')} to "
                f"{self.end_date.date().toString('yyyy-MM-dd')}.\n"
                f"{len(actions)} corporate-action events checked.\n"
                "Split/bonus adjustments were applied where NSE supplied adjustment factors.",
            )

    def fetch_selected_quote(self) -> None:
        endpoint = self.endpoints.get("cm-market", "")
        if not endpoint or not self.quote_tools_available:
            QMessageBox.warning(
                self,
                "NSE quote unavailable",
                "The NSE live-quote tool was not found in the live cm-market catalogue.",
            )
            return
        if hasattr(self, "quote_worker") and self.quote_worker.isRunning():
            return
        symbol = self._selected_symbol()
        self.quote_button.setEnabled(False)
        self.connection_status.setText(f"Fetching latest NSE quote for {symbol}…")
        self.quote_worker = QuoteWorker(symbol, endpoint)
        self.quote_worker.complete.connect(self.quote_fetch_finished)
        self.quote_worker.start()

    def quote_fetch_finished(
        self, symbol: str, quote: object, tools: object, received_at: str, error: str
    ) -> None:
        self.quote_button.setEnabled(self.quote_tools_available)
        if error:
            self.connection_status.setText("NSE quote fetch failed · cached data remains available")
            QMessageBox.warning(self, "NSE quote fetch failed", error)
            return
        if not isinstance(quote, dict) or not isinstance(tools, list):
            self.connection_status.setText("NSE quote fetch failed · invalid response")
            QMessageBox.critical(
                self, "Invalid NSE response", "The quote response was in an unexpected format."
            )
            return
        self.store.save_catalogue(
            "cm-market",
            self.endpoints["cm-market"],
            tools,
            received_at,
        )
        self.store.save_live_quote(symbol, received_at, quote)
        if symbol == self._selected_symbol():
            self.refresh()
        self.connection_status.setText(f"NSE quote updated for {symbol}")

    def _ai_chat_worker_finished(self, worker: AIChatWorker) -> None:
        if worker in self.ai_chat_workers:
            self.ai_chat_workers.remove(worker)

    def closeEvent(self, event) -> None:
        self.search_timer.stop()
        for worker in self.ai_chat_workers:
            worker.wait(2000)
        if any(worker.isRunning() for worker in self.ai_chat_workers):
            self.connection_status.setText("Waiting for the AI provider request to finish before closing…")
            event.ignore()
            QTimer.singleShot(250, self.close)
            return
        for worker in self.search_workers:
            worker.wait(2000)
        for worker in self.company_event_workers.values():
            worker.wait(2000)
        for worker in self.fundamental_workers.values():
            worker.wait(2000)
        for worker in self.peer_quote_workers.values():
            worker.wait(2000)
        for worker in self.tickertape_workers.values():
            worker.wait(2000)
        if hasattr(self, "discovery_worker") and self.discovery_worker.isRunning():
            self.discovery_worker.wait(2000)
        if hasattr(self, "history_worker") and self.history_worker.isRunning():
            self.history_worker.wait(2000)
        if hasattr(self, "quote_worker") and self.quote_worker.isRunning():
            self.quote_worker.wait(2000)
        event.accept()
