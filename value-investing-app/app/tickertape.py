from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timezone
from math import isfinite
from typing import Any


TICKERTAPE_TOOLS = (
    "in_resolve_sid_read",
    "in_stock_overview_read",
    "in_stock_financials_read",
)
TICKERTAPE_HISTORY_TOOL = "in_stock_chart_read"


def _numeric(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if isfinite(parsed) else None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("%", "")
        try:
            parsed = float(cleaned)
        except ValueError:
            return None
        return parsed if isfinite(parsed) else None
    if isinstance(value, dict):
        for key in ("value", "raw", "amount"):
            if key in value:
                parsed = _numeric(value[key])
                if parsed is not None:
                    return parsed
    return None


def _walk(value: object):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _normal_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _find_number(payload: object, aliases: set[str]) -> tuple[float | None, str | None]:
    identity_keys = {"key", "name", "field", "label", "metric"}
    for item in _walk(payload):
        for key, value in item.items():
            normalized = _normal_key(key)
            if normalized in aliases:
                result = _numeric(value)
                if result is not None:
                    return result, normalized
        identity = next(
            (
                _normal_key(value)
                for key, value in item.items()
                if _normal_key(key) in identity_keys and isinstance(value, str)
            ),
            "",
        )
        if identity in aliases and "value" in item:
            result = _numeric(item["value"])
            if result is not None:
                return result, identity
    return None, None


def _find_company_record(
    payload: object, symbol: str, sid: str | None = None
) -> dict[str, Any]:
    symbol_aliases = {"ticker", "symbol", "tradingsymbol", "nseticker", "exchangesymbol"}
    sid_aliases = {"sid", "stocksid", "assetid"}
    target = symbol.casefold()
    sid_target = sid.casefold() if sid else None
    matches = []
    for item in _walk(payload):
        if any(
            _normal_key(key) in symbol_aliases
            and isinstance(value, str)
            and value.casefold() == target
            for key, value in item.items()
        ) or (sid_target and any(
            _normal_key(key) in sid_aliases
            and isinstance(value, str)
            and value.casefold() == sid_target
            for key, value in item.items()
        )):
            matches.append(item)
    merged: dict[str, Any] = {}
    for item in matches:
        merged.update(item)
    return merged


def company_profile(
    symbol: str, overview: object, sid: str | None = None
) -> dict[str, str]:
    record = _find_company_record(overview, symbol, sid)
    aliases = {
        "name": {"companyname", "company", "securityname", "longname", "name"},
        "sector": {"sector", "sectorname", "industrysector"},
        "industry": {"industry", "industryname"},
    }
    profile: dict[str, str] = {}
    for field, names in aliases.items():
        value = next(
            (
                candidate.strip()
                for key, candidate in record.items()
                if _normal_key(key) in names
                and isinstance(candidate, str)
                and candidate.strip()
            ),
            None,
        )
        if value:
            profile[field] = value
    return profile


def resolved_sids(
    payload: object, symbols: list[str], require_all: bool = True
) -> dict[str, str]:
    symbol_keys = {"ticker", "symbol", "tradingsymbol", "nseticker", "exchangesymbol", "identifier"}
    sid_keys = {"sid", "stocksid", "stockid", "assetid"}
    output: dict[str, str] = {}
    for item in _walk(payload):
        ticker = next(
            (
                value.strip().upper()
                for key, value in item.items()
                if _normal_key(key) in symbol_keys and isinstance(value, str)
            ),
            None,
        )
        sid = next(
            (
                str(value).strip()
                for key, value in item.items()
                if _normal_key(key) in sid_keys
                and isinstance(value, (str, int))
                and not isinstance(value, bool)
                and str(value).strip()
            ),
            None,
        )
        if ticker and sid and ticker in symbols:
            output[ticker] = sid
    missing = [symbol for symbol in symbols if symbol not in output]
    if missing and require_all:
        raise ValueError(
            "Tickertape did not resolve NSE symbol(s) to stock SIDs: " + ", ".join(missing)
        )
    return output


def build_history_arguments(
    sid: str, start_date: date, end_date: date
) -> dict[str, Any]:
    if not sid.strip():
        raise ValueError("Tickertape history requires a resolved stock SID.")
    if start_date > end_date:
        raise ValueError("Tickertape history start date must be on or before its end date.")
    start = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end = datetime.combine(end_date, time.max, tzinfo=timezone.utc)
    return {
        "type": "historical",
        "historical": {
            "sids": [sid],
            "start": int(start.timestamp() * 1000),
            "end": int(end.timestamp() * 1000),
            "granularity": "1d",
        },
    }


def _chart_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if value >= 1_000_000_000_000:
                return datetime.fromtimestamp(value / 1000, timezone.utc).date()
            if value >= 1_000_000_000:
                return datetime.fromtimestamp(value, timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            return None
        return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.isdigit():
        try:
            if len(text) == 8:
                return datetime.strptime(text, "%Y%m%d").date()
            if len(text) == 13:
                return datetime.fromtimestamp(int(text) / 1000, timezone.utc).date()
            if len(text) == 10:
                return datetime.fromtimestamp(int(text), timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.date()


def parse_historical_closes(payload: object) -> list[dict[str, object]]:
    date_keys = {"date", "dates", "datetime", "timestamp", "timestamps", "time", "times", "tradingdate", "x"}
    close_keys = {"close", "closes", "closeprice", "closingprice", "price", "prices", "value", "values", "y"}
    points: dict[date, float] = {}

    def add_record(record: dict[str, Any]) -> None:
        date_values = next(
            (
                value for key, value in record.items()
                if _normal_key(key) in {"dates", "timestamps", "times", "x"}
                and isinstance(value, list)
            ),
            None,
        )
        close_values = next(
            (
                value for key, value in record.items()
                if _normal_key(key) in {"closes", "prices", "values", "y"}
                and isinstance(value, list)
            ),
            None,
        )
        if date_values is not None and close_values is not None:
            if len(date_values) != len(close_values):
                return
            for raw_date, raw_close in zip(date_values, close_values):
                point_date = _chart_date(raw_date)
                close = _numeric(raw_close)
                if point_date is not None and close is not None and close > 0:
                    points[point_date] = close
            return
        point_date = next(
            (
                parsed
                for key, value in record.items()
                if _normal_key(key) in date_keys
                for parsed in [_chart_date(value)]
                if parsed is not None
            ),
            None,
        )
        if point_date is None:
            return
        close = next(
            (
                parsed
                for key, value in record.items()
                if _normal_key(key) in close_keys
                for parsed in [_numeric(value)]
                if parsed is not None
            ),
            None,
        )
        if close is not None and close > 0:
            points[point_date] = close

    def add_pair(pair: object) -> None:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            return
        point_date = _chart_date(pair[0])
        close = _numeric(pair[1])
        if (
            point_date is not None
            and close is not None
            and 0 < close < 1_000_000_000
        ):
            points[point_date] = close

    def visit(value: object) -> None:
        if isinstance(value, dict):
            add_record(value)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for point in value:
                add_pair(point)
                visit(point)

    visit(payload)
    return [
        {"Date": point_date.isoformat(), "Close": points[point_date]}
        for point_date in sorted(points)
    ]


def _market_cap_crore(overview: object) -> float | None:
    cap, _ = _find_number(
        overview,
        {"marketcapcrore", "marketcapcr", "marketcapitalizationcrore", "marketcapitalizationcr"},
    )
    if cap is not None:
        return cap
    cap, _ = _find_number(overview, {"marketcaplakhcrore", "marketcapcrorelakh"})
    if cap is not None:
        return cap * 100_000
    for item in _walk(overview):
        for key, value in item.items():
            if _normal_key(key) not in {"marketcap", "marketcapitalization"}:
                continue
            amount = _numeric(value)
            if amount is None:
                continue
            unit_value = (
                value.get("unit", value.get("currency", value.get("displayUnit", "")))
                if isinstance(value, dict)
                else item.get("unit", item.get("currency", item.get("displayUnit", "")))
            )
            unit = _normal_key(unit_value)
            if unit in {"cr", "crore", "crores", "inrcrore"}:
                return amount
            if unit in {"inr", "rupee", "rupees", "inrrupees"}:
                return amount / 10_000_000
            if unit in {"lakh", "lakhs", "inrlakh"}:
                return amount / 100
            if unit in {"lakhcrore", "lakhcrores"}:
                return amount * 100_000
    return None


def company_metrics(
    symbol: str, overview: object, ratios: object, sid: str | None = None
) -> dict[str, float | None]:
    quote = _find_company_record(overview, symbol, sid)
    quote_price, _ = _find_number(
        quote,
        {"lasttradedprice", "lastprice", "ltp", "currentprice", "price"},
    )
    cap = _market_cap_crore(quote)

    price = quote_price
    shares, _ = _find_number(
        quote,
        {"sharesoutstanding", "totalsharesoutstanding", "numberofsharesoutstanding"},
    )
    if cap is None and price is not None and shares is not None and price > 0 and shares > 0:
        cap = price * shares / 10_000_000

    pe, _ = _find_number(
        ratios,
        {
            "ttmpe", "petratio", "pe", "peratio", "priceearnings",
            "priceearningsratio", "pricetoearningsratio",
        }
    )
    roce, _ = _find_number(
        ratios,
        {"roce", "roceratio", "returnoncapitalemployed", "returnoncapitalemployedpercent"},
    )
    debt_equity, _ = _find_number(
        ratios,
        {"debtequity", "debtequityratio", "debttoequity", "debttoequityratio"},
    )
    return {
        "price": price,
        "market_cap_crore": cap,
        "pe": pe,
        "roce": roce,
        "debt_equity": debt_equity,
    }


def _tool_schema(tools: list[dict[str, Any]], name: str) -> dict[str, Any]:
    for tool in tools:
        if tool.get("name") == name:
            schema = tool.get("inputSchema")
            if isinstance(schema, dict) and schema.get("type") == "object":
                return schema
            break
    raise ValueError(f"Tickertape tool {name} has no supported object input schema.")


def validate_tool_schemas(tools: list[dict[str, Any]]) -> None:
    missing = [
        name for name in TICKERTAPE_TOOLS
        if not any(tool.get("name") == name for tool in tools)
    ]
    if missing:
        raise ValueError("Tickertape is missing required read-only tools: " + ", ".join(missing))
    for name in TICKERTAPE_TOOLS:
        _tool_schema(tools, name)
    resolve = _tool_schema(tools, "in_resolve_sid_read")
    overview = _tool_schema(tools, "in_stock_overview_read")
    financials = _tool_schema(tools, "in_stock_financials_read")
    if not {"identifiers", "assetType"}.issubset(resolve.get("properties", {})):
        raise ValueError("Tickertape SID resolver schema is incompatible with ticker lookup.")
    if not {"tickers", "exchange"}.issubset(overview.get("properties", {})):
        raise ValueError("Tickertape overview schema does not support NSE ticker batches.")
    ratio_schema = financials.get("properties", {}).get("ratios", {})
    if (
        "type" not in financials.get("properties", {})
        or not isinstance(ratio_schema, dict)
        or "sid" not in ratio_schema.get("properties", {})
    ):
        raise ValueError("Tickertape financial ratios schema is incompatible with SID queries.")
    chart = next(
        (tool for tool in tools if tool.get("name") == TICKERTAPE_HISTORY_TOOL), None
    )
    if chart is not None:
        schema = chart.get("inputSchema")
        historical = (
            schema.get("properties", {}).get("historical")
            if isinstance(schema, dict) else None
        )
        if (
            not isinstance(schema, dict)
            or "type" not in schema.get("properties", {})
            or not isinstance(historical, dict)
            or "sids" not in historical.get("properties", {})
        ):
            raise ValueError("Tickertape historical chart schema is incompatible with SID queries.")


def build_resolve_arguments(symbols: list[str], tools: list[dict[str, Any]]) -> dict[str, Any]:
    validate_tool_schemas(tools)
    return {
        "identifiers": [{"ticker": symbol} for symbol in symbols],
        "assetType": "stock",
        "exchange": "NSE",
    }


def build_company_calls(
    symbols: list[str], sids: dict[str, str], tools: list[dict[str, Any]]
) -> list[tuple[str, dict[str, Any]]]:
    validate_tool_schemas(tools)
    if any(symbol not in sids for symbol in symbols):
        raise ValueError("Tickertape company queries require resolved stock SIDs.")
    calls: list[tuple[str, dict[str, Any]]] = [
        ("in_stock_overview_read", {"tickers": symbols, "exchange": "NSE"})
    ]
    calls.extend(
        (
            "in_stock_financials_read",
            {"type": "ratios", "ratios": {"sid": sids[symbol]}},
        )
        for symbol in symbols
    )
    return calls


def build_statement_calls(
    sid: str, tools: list[dict[str, Any]]
) -> list[tuple[str, dict[str, Any]]]:
    if not sid.strip():
        raise ValueError("Tickertape financial statements require a resolved stock SID.")
    financials = _tool_schema(tools, "in_stock_financials_read")
    properties = financials.get("properties", {})
    requests = (
        ("income_annual", "income", {"period": "annual", "count": 5}),
        ("income_interim", "income", {"period": "interim", "count": 8}),
        ("balance", "balance", {"period": "annual", "count": 5}),
        ("cashflow", "cashflow", {"period": "annual", "count": 5}),
    )
    calls = []
    for _key, statement_type, options in requests:
        statement_schema = properties.get(statement_type)
        if not isinstance(statement_schema, dict) or "sid" not in statement_schema.get("properties", {}):
            raise ValueError(
                f"Tickertape financial tool does not support {statement_type} statements."
            )
        arguments = {"sid": sid, **options}
        allowed = statement_schema["properties"]
        arguments = {key: value for key, value in arguments.items() if key in allowed}
        calls.append(("in_stock_financials_read", {"type": statement_type, statement_type: arguments}))
    return calls


def parse_statement_table(payload: object) -> tuple[list[str], list[tuple[str, list[object]]]]:
    period_keys = {"period", "periodlabel", "fiscalperiod", "fiscalyear", "financialyear", "year", "date", "reportingdate"}
    label_keys = {"name", "label", "metric", "field", "particular", "item", "key"}
    value_keys = {"value", "amount", "values", "data", "current"}
    wrapper_keys = {"data", "result", "results", "statement", "financials", "items", "rows", "records"}

    def display(value: object) -> str:
        if value is None:
            return "—"
        if isinstance(value, bool):
            return str(value)
        if isinstance(value, (int, float)):
            return f"{value:,.2f}" if isinstance(value, float) else f"{value:,}"
        if isinstance(value, dict):
            for key in ("value", "raw", "amount", "displayValue"):
                if key in value:
                    return display(value[key])
            return json.dumps(value, ensure_ascii=True, sort_keys=True)
        if isinstance(value, list):
            return ", ".join(display(part) for part in value)
        return str(value)

    def period_value(record: dict[str, Any]) -> str | None:
        for key, value in record.items():
            if _normal_key(key) in period_keys and value is not None and not isinstance(value, (dict, list)):
                return display(value)
        return None

    def find_rows(value: object) -> tuple[list[str], list[tuple[str, list[object]]]] | None:
        if isinstance(value, list):
            records = [item for item in value if isinstance(item, dict)]
            if records and len(records) == len(value):
                periods = [period_value(record) for record in records]
                if all(periods):
                    labels = list(dict.fromkeys(
                        key for record in records for key in record
                        if _normal_key(key) not in period_keys and _normal_key(key) not in {"sid", "ticker", "symbol", "currency", "unit"}
                    ))
                    rows = []
                    for label in labels:
                        values = [next((item for key, item in record.items() if key == label), None) for record in records]
                        if any(item is not None for item in values):
                            rows.append((str(label), values))
                    if rows:
                        return periods, rows
                item_rows = []
                for record in records:
                    label = next((display(item) for key, item in record.items() if _normal_key(key) in label_keys), None)
                    values = next((item for key, item in record.items() if _normal_key(key) in value_keys), None)
                    if label and isinstance(values, list):
                        item_rows.append((label, values))
                if item_rows:
                    periods = [str(index + 1) for index in range(max(len(values) for _, values in item_rows))]
                    return periods, [(label, values) for label, values in item_rows]
            for item in value:
                found = find_rows(item)
                if found:
                    return found
        elif isinstance(value, dict):
            period_list = next((item for key, item in value.items() if _normal_key(key) in {"periods", "periodlabels", "dates", "years", "columns"} and isinstance(item, list)), None)
            if period_list:
                periods = [display(item) for item in period_list]
                rows = []
                for key, item in value.items():
                    if (
                        _normal_key(key) in {"periods", "periodlabels", "dates", "years", "columns"}
                        or _normal_key(key) in wrapper_keys
                    ):
                        continue
                    if isinstance(item, list) and len(item) == len(periods):
                        rows.append((str(key), item))
                    elif isinstance(item, dict):
                        nested = [(str(nested_key), nested_value) for nested_key, nested_value in item.items() if isinstance(nested_value, list) and len(nested_value) == len(periods)]
                        rows.extend((f"{key} · {nested_key}", nested_value) for nested_key, nested_value in nested)
                if rows:
                    return periods, rows
            for key, child in value.items():
                if _normal_key(key) in wrapper_keys:
                    found = find_rows(child)
                    if found:
                        return found
            for child in value.values():
                if isinstance(child, (dict, list)):
                    found = find_rows(child)
                    if found:
                        return found
        return None

    parsed = find_rows(payload)
    if parsed:
        periods, rows = parsed
        return periods, [(label, [display(value) for value in values]) for label, values in rows]

    flattened: list[tuple[str, list[object]]] = []
    def flatten(value: object, prefix: str = "") -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                name = f"{prefix} · {key}" if prefix else str(key)
                if isinstance(child, (dict, list)):
                    flatten(child, name)
                elif child is not None:
                    flattened.append((name, [display(child)]))
        elif isinstance(value, list):
            for index, child in enumerate(value, start=1):
                flatten(child, f"{prefix} {index}".strip())
    flatten(payload)
    return (["Value"], flattened)
