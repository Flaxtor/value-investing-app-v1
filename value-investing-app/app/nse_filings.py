from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

import requests

from .external_config import EXTERNAL_SERVICES
from .storage import FUNDAMENTALS_SCHEMA_VERSION

_NSE_CONFIG = EXTERNAL_SERVICES.nse_filings
FINANCIAL_RESULTS_URL = _NSE_CONFIG.financial_results_api
INTEGRATED_RESULTS_URL = _NSE_CONFIG.integrated_results_api
SHAREHOLDING_URL = _NSE_CONFIG.shareholding_api
CORPORATE_ACTIONS_URL = _NSE_CONFIG.corporate_actions_api
CORPORATE_ANNOUNCEMENTS_URL = _NSE_CONFIG.corporate_announcements_api
FINANCIAL_RESULTS_PAGE = _NSE_CONFIG.financial_results_page
SHAREHOLDING_PAGE = _NSE_CONFIG.shareholding_page
CORPORATE_ACTIONS_PAGE = _NSE_CONFIG.corporate_actions_page
CORPORATE_ANNOUNCEMENTS_PAGE = _NSE_CONFIG.corporate_announcements_page
NSE_ARCHIVE_ORIGIN = _NSE_CONFIG.archive_origin
FUNDAMENTALS_TTL = timedelta(hours=24)
MAX_QUARTERLY_FILINGS = 16
MAX_ANNUAL_FILINGS = 5

_HEADERS = {
    "User-Agent": _NSE_CONFIG.user_agent,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
}

_FLOW_TAGS = {
    "revenue": (
        "RevenueFromOperations",
        "RevenueFromOperation",
        "Revenue",
        "RevenueFromSaleOfProducts",
    ),
    "net_profit": (
        "ProfitLossForPeriodFromContinuingOperations",
        "ProfitLossForPeriod",
        "ProfitLossForThePeriod",
        "ProfitLoss",
    ),
    "profit_before_tax": (
        "ProfitLossBeforeTax",
        "ProfitBeforeTax",
        "ProfitLossBeforeTaxFromContinuingOperations",
    ),
    "eps": (
        "BasicEarningsLossPerShareFromContinuingOperations",
        "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
        "BasicEarningsPerShare",
        "EarningsPerShareBasic",
    ),
    "operating_cash_flow": (
        "NetCashFlowsFromOperatingActivities",
        "NetCashFlowsFromUsedInOperatingActivities",
        "CashFlowsFromUsedInOperatingActivities",
        "CashFlowsFromOperatingActivities",
        "NetCashFlowsFromUsedInOperatingActivitiesContinuingOperations",
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashFromOperatingActivities",
    ),
    "capex": (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PurchaseOfPropertyPlantAndEquipment",
        "PaymentsToAcquirePropertyPlantAndEquipmentAndIntangibleAssets",
        "PurchaseOfPropertyPlantAndEquipmentAndIntangibleAssets",
        "PaymentsForPropertyPlantAndEquipment",
        "PaymentsForAcquisitionOfPropertyPlantAndEquipment",
    ),
    "interest_expense": ("FinanceCosts", "InterestExpense"),
    "dividends_paid": ("DividendsPaid", "DividendPaid"),
    "gross_profit": ("GrossProfit", "GrossProfitLoss"),
}
_INSTANT_TAGS = {
    "assets": ("Assets", "TotalAssets"),
    "current_assets": (
        "CurrentAssets",
        "CurrentAssetsIncludingNonCurrentAssetsOrDisposalGroupsClassifiedAsHeldForSale",
    ),
    "current_liabilities": (
        "CurrentLiabilities",
        "CurrentLiabilitiesIncludingLiabilitiesOfDisposalGroupsClassifiedAsHeldForSale",
    ),
    "inventories": ("Inventories", "Inventory"),
    "fixed_assets": (
        "PropertyPlantAndEquipment",
        "PropertyPlantAndEquipmentNet",
        "PropertyPlantAndEquipmentIncludingRightOfUseAssets",
        "CarryingAmountOfPropertyPlantAndEquipment",
    ),
    "equity": ("Equity", "TotalEquity", "TotalEquityAttributableToOwnersOfParent"),
    "share_capital": ("PaidUpValueOfEquityShareCapital", "EquityShareCapital"),
    "shares_outstanding": (
        "NumberOfEquityShares",
        "NumberOfEquitySharesOutstanding",
        "EquitySharesOutstanding",
        "NumberOfSharesOutstanding",
    ),
    "face_value": (
        "FaceValueOfEquityShareCapital",
        "FaceValueOfShare",
        "FaceValue",
        "FaceValuePerShare",
    ),
    "cash": ("CashAndCashEquivalents", "CashAndCashEquivalentsAtCarryingValue"),
    "current_debt": ("BorrowingsCurrent", "CurrentBorrowings", "ShortTermBorrowings"),
    "noncurrent_debt": (
        "BorrowingsNoncurrent",
        "NonCurrentBorrowings",
        "LongTermBorrowings",
    ),
    "total_debt": ("Borrowings", "TotalBorrowings"),
}


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_date(value: object) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d-%B-%Y"):
        for candidate in (text, text[:10]):
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue
    return None


def _record_period_end(record: dict[str, Any]) -> date | None:
    for key in (
        "qe_Date", "periodEnd", "periodEndDate", "toDate", "to_date", "period_end"
    ):
        if record.get(key):
            parsed = _parse_date(record[key])
            if parsed:
                return parsed
    return None


def _json_records(payload: object) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("data", "results", "records"):
            records = payload.get(key)
            if isinstance(records, list):
                return [row for row in records if isinstance(row, dict)]
    return []


def _read_xbrl_bytes(content: bytes) -> bytes:
    if content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            xml_name = next((name for name in archive.namelist() if name.lower().endswith(".xml")), None)
            if not xml_name:
                raise ValueError("NSE XBRL archive did not contain an XML filing.")
            return archive.read(xml_name)
    return content


def parse_xbrl_filing(
    content: bytes,
    expected_period_end: date | None = None,
    period_kind: str = "quarterly",
) -> dict[str, object]:
    root = ET.fromstring(_read_xbrl_bytes(content))
    contexts: dict[str, dict[str, object]] = {}
    for context in root.iter():
        if _local_name(context.tag) != "context":
            continue
        identifier = context.attrib.get("id")
        if not identifier:
            continue
        start = end = instant = None
        for child in context.iter():
            name = _local_name(child.tag)
            if name == "startDate":
                start = _parse_date(child.text)
            elif name == "endDate":
                end = _parse_date(child.text)
            elif name == "instant":
                instant = _parse_date(child.text)
        contexts[identifier] = {
            "id": identifier,
            "start": start,
            "end": end or instant,
            "days": (end - start).days + 1 if start and end else None,
            "dimensional": any(
                _local_name(child.tag) in {"explicitMember", "typedMember"}
                for child in context.iter()
            ),
        }

    facts: dict[str, list[tuple[dict[str, object], float]]] = {}
    for element in root.iter():
        context_id = element.attrib.get("contextRef")
        context = contexts.get(context_id or "")
        if context is None or context["dimensional"] or not element.text:
            continue
        try:
            value = float(element.text.strip().replace(",", ""))
        except ValueError:
            continue
        if value != value or value in (float("inf"), float("-inf")):
            continue
        facts.setdefault(_local_name(element.tag), []).append((context, value))

    dates = [context["end"] for context in contexts.values() if context["end"]]
    period_end = (
        expected_period_end
        if expected_period_end in dates
        else max(dates) if dates else None
    )
    if period_end is None:
        raise ValueError("NSE XBRL filing has no reporting period end date.")

    preferred_days = 365 if period_kind == "annual" else 90

    def select(
        names: tuple[str, ...], flow: bool, allow_duration: bool = False
    ) -> tuple[float | None, int | None]:
        candidates: list[tuple[tuple[int, int, int], float, int | None]] = []
        for name in names:
            for context, value in facts.get(name, []):
                if context["end"] != period_end:
                    continue
                days = context["days"]
                if flow or (allow_duration and context["start"] is not None):
                    if not isinstance(days, int) or not 1 <= days <= 380:
                        continue
                    context_id = str(context["id"]).casefold()
                    if period_kind == "annual":
                        annual_context = any(
                            marker in context_id for marker in ("four", "annual", "year")
                        )
                        rank = (
                            0 if annual_context else 1,
                            0 if days >= 250 else 1,
                            abs(days - preferred_days),
                        )
                    else:
                        quarterly_context = any(
                            marker in context_id for marker in ("one", "quarter")
                        )
                        rank = (
                            0 if quarterly_context else 1,
                            0 if days <= 125 else 1,
                            abs(days - preferred_days),
                        )
                else:
                    if context["start"] is not None:
                        continue
                    rank = (0, 0, 0)
                candidates.append((rank, value, days if isinstance(days, int) else None))
        if not candidates:
            return None, None
        selected_rank, value, days = min(candidates, key=lambda item: item[0])
        if period_kind == "annual" and selected_rank[0] == 0:
            days = max(days or 0, 365)
        return value, days

    result: dict[str, object] = {
        "period_end": period_end.isoformat(),
        "period_kind": period_kind,
    }
    selected_days: list[int] = []
    for name, tags in _FLOW_TAGS.items():
        result[name], days = select(tags, flow=True)
        if days is not None:
            selected_days.append(days)
    for name, tags in _INSTANT_TAGS.items():
        result[name], _ = select(tags, flow=False, allow_duration=name == "face_value")
    shares = result.get("shares_outstanding")
    if shares is None:
        share_capital = result.get("share_capital")
        face_value = result.get("face_value")
        if (
            isinstance(share_capital, (int, float))
            and isinstance(face_value, (int, float))
            and share_capital > 0
            and face_value > 0
        ):
            result["shares_outstanding"] = share_capital / face_value
    debt_parts = [result.get("current_debt"), result.get("noncurrent_debt")]
    if result.get("total_debt") is None and all(value is not None for value in debt_parts):
        result["total_debt"] = sum(float(value) for value in debt_parts)
    result["period_days"] = (
        min(
            selected_days,
            key=lambda days: (
                0 if (
                    (period_kind == "annual" and days >= 250)
                    or (period_kind != "annual" and days <= 125)
                ) else 1,
                abs(days - preferred_days),
            ),
        )
        if selected_days else None
    )
    return result


def parse_shareholding_xbrl(content: bytes) -> float | None:
    root = ET.fromstring(_read_xbrl_bytes(content))
    contexts: dict[str, str] = {}
    for context in root.iter():
        if _local_name(context.tag) != "context":
            continue
        identifier = context.attrib.get("id")
        if identifier:
            contexts[identifier] = " ".join(
                (child.text or "") for child in context.iter()
            ).casefold()

    pledged_shares: list[float] = []
    promoter_shares: list[float] = []
    pledged_names = {
        "numberofsharesencumberedunderpledged",
        "numberofsharespledgedorotherwiseencumbered",
        "numberofsharespledged",
    }
    for element in root.iter():
        context_id = element.attrib.get("contextRef", "")
        context_text = contexts.get(context_id, "")
        if "promoter" not in context_text:
            continue
        try:
            value = float((element.text or "").strip().replace(",", ""))
        except ValueError:
            continue
        name = _local_name(element.tag).casefold()
        if name in pledged_names:
            pledged_shares.append(value)
        elif name in {"numberofshares", "numberofsharesheld"}:
            promoter_shares.append(value)

    if not pledged_shares or not promoter_shares or max(promoter_shares) <= 0:
        return None
    percent = max(pledged_shares) / max(promoter_shares) * 100
    return percent if 0 <= percent <= 100 else None


def _filing_url(value: object) -> str | None:
    text = str(value or "").strip()
    if not text or text in {"-", "/-"} or text.endswith("/-"):
        return None
    if text.startswith("//"):
        return f"https:{text}"
    return urljoin(NSE_ARCHIVE_ORIGIN, text)


def _is_consolidated(record: dict[str, Any]) -> bool:
    return str(record.get("consolidated", "")).strip().casefold() in {
        "yes", "true", "consolidated", "c"
    }


def _is_audited(record: dict[str, Any]) -> bool:
    return str(record.get("audited", "")).strip().casefold() in {
        "yes", "true", "audited", "a"
    }


def _choose_filings(
    records: list[dict[str, Any]], limit: int = MAX_QUARTERLY_FILINGS
) -> list[dict[str, Any]]:
    by_period: dict[str, dict[str, Any]] = {}
    for record in records:
        end = _record_period_end(record)
        xbrl = _filing_url(
            record.get("xbrl") or record.get("XBRL") or record.get("xbrlUrl")
        )
        if not xbrl:
            continue
        key = end.isoformat() if end else str(record.get("seqNumber") or xbrl)
        existing = by_period.get(key)
        preference = (_is_consolidated(record), _is_audited(record))
        existing_preference = (
            (_is_consolidated(existing), _is_audited(existing))
            if existing else (False, False)
        )
        if existing is None or preference > existing_preference:
            by_period[key] = {**record, "_period_end": end, "_xbrl_url": xbrl}
    chosen = sorted(
        by_period.values(),
        key=lambda record: record["_period_end"] or date.min,
    )
    return chosen[-limit:]


def _choose_annual_filings(
    annual_records: list[dict[str, Any]],
    integrated_records: list[dict[str, Any]],
    limit: int = MAX_ANNUAL_FILINGS,
) -> list[dict[str, Any]]:
    fiscal_year_ends = {
        (end.month, end.day)
        for record in annual_records
        if (end := _record_period_end(record)) is not None
    }
    integrated_year_ends = [
        record for record in integrated_records
        if (end := _record_period_end(record)) is not None
        and (end.month, end.day) in fiscal_year_ends
        and _is_audited(record)
    ]
    return _choose_filings(annual_records + integrated_year_ends, limit)


def normalize_company_announcements(
    records: list[dict[str, Any]], limit: int = 5
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for record in records:
        headline = str(
            record.get("attchmntText")
            or record.get("voiceSummary")
            or record.get("desc")
            or ""
        ).strip()
        if not headline:
            continue
        event_date = str(
            record.get("an_dt") or record.get("exchdisstime")
            or record.get("sort_date") or "Date unavailable"
        ).strip()
        normalized.append(
            {
                "date": event_date,
                "headline": headline,
                "industry": str(record.get("smIndustry") or "").strip(),
                "url": str(record.get("attchmntFile") or "").strip(),
            }
        )
    normalized.sort(
        key=lambda item: _parse_date(item["date"]) or date.min,
        reverse=True,
    )
    return normalized[:max(0, limit)]


def fetch_nse_company_announcements(symbol: str) -> list[dict[str, str]]:
    symbol = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9&._-]{1,30}", symbol):
        raise ValueError(f"Invalid NSE symbol: {symbol!r}")
    session = requests.Session()
    session.headers.update(_HEADERS)
    try:
        bootstrap = session.get(
            CORPORATE_ANNOUNCEMENTS_PAGE,
            timeout=_NSE_CONFIG.request_timeout_seconds,
        )
        bootstrap.raise_for_status()
        response = session.get(
            CORPORATE_ANNOUNCEMENTS_URL,
            params={"index": "equities", "symbol": symbol},
            headers={"Referer": CORPORATE_ANNOUNCEMENTS_PAGE},
            timeout=_NSE_CONFIG.request_timeout_seconds,
        )
        response.raise_for_status()
        return normalize_company_announcements(_json_records(response.json()))
    except (requests.RequestException, json.JSONDecodeError, ValueError) as error:
        raise RuntimeError(
            f"NSE company announcements unavailable for {symbol}: "
            f"{type(error).__name__}: {error}"
        ) from error


def fetch_nse_fundamentals(symbol: str) -> dict[str, object]:
    symbol = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9&._-]{1,30}", symbol):
        raise ValueError(f"Invalid NSE symbol: {symbol!r}")

    session = requests.Session()
    session.headers.update(_HEADERS)
    # NSE issues the session cookies from its public filing pages.
    try:
        bootstrap = session.get(
            FINANCIAL_RESULTS_PAGE, timeout=_NSE_CONFIG.request_timeout_seconds
        )
        bootstrap.raise_for_status()
    except requests.RequestException as error:
        raise RuntimeError(
            f"NSE session-cookie request failed: {type(error).__name__}: {error}"
        ) from error

    errors: list[str] = []

    def fetch_records(url: str, page: str, params: dict[str, str]) -> list[dict[str, Any]]:
        try:
            response = session.get(
                url,
                params=params,
                headers={"Referer": page},
                timeout=_NSE_CONFIG.request_timeout_seconds,
            )
            response.raise_for_status()
            return _json_records(response.json())
        except (requests.RequestException, json.JSONDecodeError, ValueError) as error:
            errors.append(f"{url.rsplit('/', 1)[-1]}: {type(error).__name__}: {error}")
            return []

    today = date.today()
    from_date = today - timedelta(days=365 * 5)
    financial_records = fetch_records(
        FINANCIAL_RESULTS_URL,
        FINANCIAL_RESULTS_PAGE,
        {
            "index": "equities",
            "symbol": symbol,
            "period": "Quarterly",
        },
    )
    annual_records = fetch_records(
        FINANCIAL_RESULTS_URL,
        FINANCIAL_RESULTS_PAGE,
        {
            "index": "equities",
            "symbol": symbol,
            "period": "Annual",
        },
    )
    integrated_records = fetch_records(
        INTEGRATED_RESULTS_URL,
        FINANCIAL_RESULTS_PAGE,
        {
            "index": "equities",
            "symbol": symbol,
            "type": "Integrated Filing- Financials",
            "size": "500",
        },
    )
    shareholding = fetch_records(
        SHAREHOLDING_URL,
        SHAREHOLDING_PAGE,
        {"index": "equities", "symbol": symbol},
    )
    corporate_actions = fetch_records(
        CORPORATE_ACTIONS_URL,
        CORPORATE_ACTIONS_PAGE,
        {
            "index": "equities",
            "symbol": symbol,
            "from_date": from_date.strftime("%d-%m-%Y"),
            "to_date": today.strftime("%d-%m-%Y"),
        },
    )

    financials: list[dict[str, object]] = []
    filings = [
        (record, "quarterly")
        for record in _choose_filings(financial_records + integrated_records)
    ] + [
        (record, "annual")
        for record in _choose_annual_filings(annual_records, integrated_records)
    ]
    for record, period_kind in filings:
        url = str(record["_xbrl_url"])
        try:
            response = session.get(
                url,
                headers={"Referer": FINANCIAL_RESULTS_PAGE},
                timeout=_NSE_CONFIG.request_timeout_seconds,
            )
            response.raise_for_status()
            filing = parse_xbrl_filing(
                response.content, record.get("_period_end"), period_kind
            )
            filing["source_url"] = url
            filing["consolidated"] = record.get("consolidated")
            financials.append(filing)
        except (requests.RequestException, ET.ParseError, ValueError, zipfile.BadZipFile) as error:
            errors.append(f"XBRL {url}: {type(error).__name__}: {error}")

    pledge_percent = None
    latest_shareholding = sorted(
        shareholding, key=lambda row: _parse_date(row.get("date")) or date.min
    )
    if latest_shareholding:
        shareholding_url = _filing_url(
            latest_shareholding[-1].get("xbrl")
            or latest_shareholding[-1].get("XBRL")
        )
        if shareholding_url:
            try:
                response = session.get(
                    shareholding_url,
                    headers={"Referer": SHAREHOLDING_PAGE},
                    timeout=_NSE_CONFIG.request_timeout_seconds,
                )
                response.raise_for_status()
                pledge_percent = parse_shareholding_xbrl(response.content)
            except (
                requests.RequestException,
                ET.ParseError,
                ValueError,
                zipfile.BadZipFile,
            ) as error:
                errors.append(
                    f"Shareholding XBRL {shareholding_url}: "
                    f"{type(error).__name__}: {error}"
                )

    if not (financials or shareholding or corporate_actions):
        details = "; ".join(errors) or "NSE returned no filing records for this symbol."
        raise RuntimeError(f"NSE filings unavailable for {symbol}: {details}")

    deduplicated: dict[tuple[str, str], dict[str, object]] = {}
    for filing in financials:
        key = (str(filing["period_kind"]), str(filing["period_end"]))
        existing = deduplicated.get(key)
        preference = str(filing.get("consolidated", "")).casefold()
        existing_preference = str((existing or {}).get("consolidated", "")).casefold()
        if existing is None or (
            preference in {"consolidated", "yes", "true", "c"}
            and existing_preference not in {"consolidated", "yes", "true", "c"}
        ):
            deduplicated[key] = filing

    return {
        "schema_version": FUNDAMENTALS_SCHEMA_VERSION,
        "symbol": symbol,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "financials": sorted(
            deduplicated.values(),
            key=lambda item: (str(item["period_end"]), str(item["period_kind"])),
        ),
        "shareholding": shareholding,
        "promoter_pledge_pct": pledge_percent,
        "corporate_actions": corporate_actions,
        "warnings": errors,
    }
