from __future__ import annotations

import asyncio
import json
import math
from datetime import date, datetime, timezone
from typing import Any

import pandas as pd

from .engine import prepare_bars
from .external_config import EXTERNAL_SERVICES


HISTORY_TOOL = "get_stock_history"
CORPORATE_ACTION_TOOL = "get_corporate_actions"
MAX_HISTORY_CHUNKS = 22
LIVE_QUOTE_TOOL = "cm_get_stock_quote"
_MCP_REQUEST_TIMEOUT = EXTERNAL_SERVICES.mcp_request_timeout_seconds
_MCP_SSE_READ_TIMEOUT = EXTERNAL_SERVICES.mcp_sse_read_timeout_seconds


async def _discover(endpoint: str) -> list[dict[str, Any]]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(
        endpoint,
        timeout=_MCP_REQUEST_TIMEOUT,
        sse_read_timeout=_MCP_SSE_READ_TIMEOUT,
    ) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.list_tools()
            return [
                {
                    "name": tool.name,
                    "description": tool.description or "",
                    "inputSchema": tool.inputSchema,
                }
                for tool in result.tools
            ]


def discover_tools(endpoint: str) -> tuple[str, list[dict[str, Any]]]:
    tools = asyncio.run(_discover(endpoint))
    return datetime.now(timezone.utc).isoformat(timespec="seconds"), tools


def _arguments_for(tool: Any, requested: dict[str, Any]) -> dict[str, Any]:
    schema = tool.inputSchema
    properties = schema.get("properties", {})
    normalized = {key.casefold().replace("_", ""): value for key, value in requested.items()}
    arguments = {
        key: normalized[key.casefold().replace("_", "")]
        for key in properties
        if key.casefold().replace("_", "") in normalized
    }
    missing = set(schema.get("required", ())).difference(arguments)
    if missing:
        raise RuntimeError(
            f"{tool.name} requires unsupported arguments: {', '.join(sorted(missing))}"
        )
    return arguments


def _decode_tool_result(result: Any, tool_name: str) -> dict[str, Any]:
    if result.isError:
        details = " ".join(
            getattr(item, "text", "") for item in result.content if getattr(item, "text", "")
        )
        raise RuntimeError(f"{tool_name} failed: {details or 'MCP tool returned an error.'}")

    payload: Any = result.structuredContent
    if not isinstance(payload, dict):
        for item in result.content:
            text = getattr(item, "text", "")
            if not text:
                continue
            try:
                payload = json.loads(text)
                break
            except json.JSONDecodeError:
                continue
    if not isinstance(payload, dict):
        raise RuntimeError(f"{tool_name} returned no structured JSON data.")
    if payload.get("error"):
        raise RuntimeError(f"{tool_name} failed: {payload['error']}")
    return payload


def _five_year_start(today: date) -> date:
    try:
        return today.replace(year=today.year - 5)
    except ValueError:
        return today.replace(year=today.year - 5, day=28)


def _validate_history_range(start_date: date, end_date: date, today: date) -> None:
    if start_date > end_date:
        raise ValueError("The history start date must be on or before its end date.")
    if start_date < _five_year_start(today):
        raise ValueError("NSE history requests are limited to the last five years.")
    if end_date > today:
        raise ValueError("The history end date cannot be in the future.")


def _rank_symbol_matches(matches: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    if matches and matches[0]:
        return matches[0]
    nonempty = [items for items in matches[1:] if items]
    if not nonempty:
        return []
    query_counts: dict[str, int] = {}
    first_match: dict[str, dict[str, Any]] = {}
    for items in nonempty:
        for item in items:
            symbol = item["symbol"]
            query_counts[symbol] = query_counts.get(symbol, 0) + 1
            first_match.setdefault(symbol, item)
    intersection = set(first_match)
    for items in nonempty:
        intersection.intersection_update(item["symbol"] for item in items)
    candidates = intersection or set(first_match)
    return sorted(
        (first_match[symbol] for symbol in candidates),
        key=lambda item: (-query_counts[item["symbol"]], item["symbol"]),
    )


def _apply_split_bonus_adjustments(
    bars: pd.DataFrame, actions: list[dict[str, Any]]
) -> tuple[pd.DataFrame, list[str]]:
    adjusted = bars.copy()
    notes: list[str] = []
    for action in actions:
        action_type = str(action.get("actionType", "")).upper()
        ex_date_value = action.get("exDate")
        if action_type not in {"SPLIT", "BONUS"}:
            if action_type == "OTHER":
                notes.append(
                    f"Unadjusted corporate action: {action.get('purpose', 'other action')} "
                    f"(ex-date {ex_date_value or 'unknown'})"
                )
            continue
        if not ex_date_value:
            raise RuntimeError(f"{action_type} corporate action is missing its ex-date.")
        try:
            factor = float(action["adjustmentFactor"])
        except (KeyError, TypeError, ValueError) as error:
            raise RuntimeError(
                f"{action_type} action on {ex_date_value} has no valid adjustment factor."
            ) from error
        if not math.isfinite(factor) or factor <= 0:
            raise RuntimeError(
                f"{action_type} action on {ex_date_value} has an invalid adjustment factor."
            )
        ex_date = pd.to_datetime(ex_date_value, errors="coerce")
        if pd.isna(ex_date):
            raise RuntimeError(f"{action_type} action has an invalid ex-date: {ex_date_value}.")
        before_event = pd.to_datetime(adjusted["Date"]) < ex_date
        for column in ("Open", "High", "Low", "Close"):
            adjusted.loc[before_event, column] *= factor
        adjusted.loc[before_event, "Volume"] /= factor
        notes.append(f"{action_type} adjusted before {ex_date:%Y-%m-%d} (factor {factor:g})")
    return adjusted, notes


async def _fetch_stock_history(
    endpoint: str, symbol: str, start_date: date, end_date: date
) -> tuple[str, pd.DataFrame, list[dict[str, Any]], list[dict[str, Any]], str]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    today = date.today()
    _validate_history_range(start_date, end_date, today)
    async with streamablehttp_client(
        endpoint,
        timeout=_MCP_REQUEST_TIMEOUT,
        sse_read_timeout=_MCP_SSE_READ_TIMEOUT,
    ) as (
        read_stream,
        write_stream,
        _,
    ):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            catalogue_result = await session.list_tools()
            tool_catalogue = [
                {
                    "name": tool.name,
                    "description": tool.description or "",
                    "inputSchema": tool.inputSchema,
                }
                for tool in catalogue_result.tools
            ]
            tools = {tool.name: tool for tool in catalogue_result.tools}
            missing = {HISTORY_TOOL, CORPORATE_ACTION_TOOL}.difference(tools)
            if missing:
                raise RuntimeError(
                    "Required NSE market-data tools are unavailable: "
                    + ", ".join(sorted(missing))
                )

            action_tool = tools[CORPORATE_ACTION_TOOL]
            action_arguments = _arguments_for(
                action_tool,
                {
                    "symbol": symbol,
                    "fromDate": start_date.isoformat(),
                    "toDate": end_date.isoformat(),
                },
            )
            action_payload = _decode_tool_result(
                await session.call_tool(action_tool.name, action_arguments), action_tool.name
            )
            if action_payload.get("warning"):
                raise RuntimeError(
                    "NSE corporate-action data is incomplete: "
                    f"{action_payload['warning']}. Price history was not imported."
                )
            actions = action_payload.get("actions")
            if not isinstance(actions, list):
                raise RuntimeError("NSE corporate-action response did not contain an actions list.")

            history_tool = tools[HISTORY_TOOL]
            history_pages: list[dict[str, Any]] = []
            current_end = end_date.isoformat()
            previous_end = end_date.isoformat()
            for chunk_index in range(MAX_HISTORY_CHUNKS):
                if chunk_index:
                    await asyncio.sleep(0.25)
                arguments = _arguments_for(
                    history_tool,
                    {"symbol": symbol, "months": 3, "endDate": current_end},
                )
                page = _decode_tool_result(
                    await session.call_tool(history_tool.name, arguments), history_tool.name
                )
                page_data = page.get("data")
                if not isinstance(page_data, list):
                    raise RuntimeError("NSE price history response did not contain a data list.")
                history_pages.extend(page_data)
                next_end = page.get("next_end_date")
                if not next_end:
                    break
                next_end = str(next_end)
                if next_end >= previous_end:
                    raise RuntimeError(
                        f"NSE returned a non-decreasing history cursor ({next_end}); "
                        "stopped to avoid duplicate or repeated data."
                    )
                if next_end <= start_date.isoformat():
                    break
                current_end = next_end
                previous_end = next_end
            else:
                raise RuntimeError(
                    f"NSE history exceeded the {MAX_HISTORY_CHUNKS}-chunk safety limit."
                )

    if not history_pages:
        raise RuntimeError(f"NSE returned no historical price rows for {symbol}.")
    bars = pd.DataFrame(history_pages)
    column_names = {str(column).casefold(): column for column in bars.columns}
    required_columns = ("date", "open", "high", "low", "close", "volume")
    missing_columns = [name for name in required_columns if name not in column_names]
    if missing_columns:
        raise RuntimeError(
            "NSE price data is missing required OHLCV fields: " + ", ".join(missing_columns)
        )
    bars = bars.rename(
        columns={
            column_names["date"]: "Date",
            column_names["open"]: "Open",
            column_names["high"]: "High",
            column_names["low"]: "Low",
            column_names["close"]: "Close",
            column_names["volume"]: "Volume",
        }
    )
    bars["Date"] = pd.to_datetime(bars["Date"], errors="coerce")
    bars = bars[
        (bars["Date"] >= pd.Timestamp(start_date))
        & (bars["Date"] <= pd.Timestamp(end_date))
    ]
    bars = prepare_bars(bars[["Date", "Open", "High", "Low", "Close", "Volume"]])
    if bars.empty:
        raise RuntimeError(f"NSE returned no valid OHLCV rows for {symbol} in the requested period.")

    bars, adjustment_notes = _apply_split_bonus_adjustments(bars, actions)
    as_of = bars["Date"].max().strftime("%Y-%m-%d")
    action_status = (
        f"{len(actions)} corporate-action event(s) checked"
        if not adjustment_notes
        else "; ".join(adjustment_notes)
    )
    source = (
        f"NSE MCP bhavcopy · split/bonus adjusted · {action_status} · "
        f"{start_date.isoformat()} to {end_date.isoformat()} (latest bar {as_of})"
    )
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return timestamp, bars, actions, tool_catalogue, source


def fetch_stock_history(
    endpoint: str, symbol: str, start_date: date, end_date: date
) -> tuple[str, pd.DataFrame, list[dict[str, Any]], list[dict[str, Any]], str]:
    return asyncio.run(_fetch_stock_history(endpoint, symbol, start_date, end_date))


def format_exception_details(error: Exception) -> str:
    if isinstance(error, ExceptionGroup):
        details = []
        for nested in error.exceptions:
            detail = format_exception_details(nested)
            if detail not in details:
                details.append(detail)
        return "; ".join(details)
    message = str(error).strip()
    return f"{type(error).__name__}: {message}" if message else type(error).__name__


async def _search_nse_symbols(endpoint: str, query: str) -> list[dict[str, Any]]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(
        endpoint,
        timeout=_MCP_REQUEST_TIMEOUT,
        sse_read_timeout=_MCP_SSE_READ_TIMEOUT,
    ) as (
        read_stream,
        write_stream,
        _,
    ):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            catalogue = {tool.name: tool for tool in (await session.list_tools()).tools}
            tool = catalogue.get("search_symbols") or catalogue.get("nse_lookup_symbol")
            if tool is None:
                raise RuntimeError("The NSE symbol-search tool is not available.")

            queries = [query.strip()]
            queries.extend(
                token for token in query.split()
                if len(token) >= 2 and token.casefold() != query.strip().casefold()
            )
            unique_queries = list(dict.fromkeys(item for item in queries if item))
            matches: list[list[dict[str, Any]]] = []
            for index, term in enumerate(unique_queries):
                if index:
                    await asyncio.sleep(0.15)
                arguments = _arguments_for(tool, {"query": term})
                payload = _decode_tool_result(
                    await session.call_tool(tool.name, arguments), tool.name
                )
                result_items = payload.get("results", payload.get("symbols", []))
                if not isinstance(result_items, list):
                    raise RuntimeError("NSE symbol search returned an invalid results list.")
                normalized: list[dict[str, Any]] = []
                for item in result_items[:100]:
                    symbol = item.get("symbol") if isinstance(item, dict) else item
                    if isinstance(symbol, str) and symbol.strip():
                        normalized.append(
                            dict(item, symbol=symbol.strip().upper())
                            if isinstance(item, dict)
                            else {"symbol": symbol.strip().upper()}
                        )
                matches.append(normalized)

    return _rank_symbol_matches(matches)


def search_nse_symbols(endpoint: str, query: str) -> list[dict[str, Any]]:
    return asyncio.run(_search_nse_symbols(endpoint, query))


async def _fetch_live_quote(
    endpoint: str, symbol: str
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(
        endpoint,
        timeout=_MCP_REQUEST_TIMEOUT,
        sse_read_timeout=_MCP_SSE_READ_TIMEOUT,
    ) as (
        read_stream,
        write_stream,
        _,
    ):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            catalogue_result = await session.list_tools()
            tools = [
                {
                    "name": tool.name,
                    "description": tool.description or "",
                    "inputSchema": tool.inputSchema,
                }
                for tool in catalogue_result.tools
            ]
            quote_tool = next(
                (tool for tool in catalogue_result.tools if tool.name == LIVE_QUOTE_TOOL), None
            )
            if quote_tool is None:
                raise RuntimeError(f"Required NSE live-quote tool is unavailable: {LIVE_QUOTE_TOOL}")
            arguments = _arguments_for(quote_tool, {"symbol": symbol})
            payload = _decode_tool_result(
                await session.call_tool(quote_tool.name, arguments), quote_tool.name
            )
    stock = payload.get("stock")
    if not isinstance(stock, dict):
        raise RuntimeError("NSE live-quote response did not contain a stock object.")
    if stock.get("lastTradedPrice") is None or not stock.get("latestTimestamp"):
        raise RuntimeError("NSE live-quote response is missing its price or market timestamp.")
    received_at = str(payload.get("updatedAt") or datetime.now(timezone.utc).isoformat())
    return received_at, payload, tools


def fetch_live_quote(
    endpoint: str, symbol: str
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    return asyncio.run(_fetch_live_quote(endpoint, symbol))
