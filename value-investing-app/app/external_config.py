from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


@dataclass(frozen=True)
class NseFilingsConfig:
    financial_results_api: str
    integrated_results_api: str
    shareholding_api: str
    corporate_actions_api: str
    corporate_announcements_api: str
    financial_results_page: str
    shareholding_page: str
    corporate_actions_page: str
    corporate_announcements_page: str
    archive_origin: str
    request_timeout_seconds: int
    user_agent: str


@dataclass(frozen=True)
class ExternalServicesConfig:
    mcp_servers: dict[str, str]
    mcp_scopes: dict[str, str]
    mcp_request_timeout_seconds: int
    mcp_sse_read_timeout_seconds: int
    nse_filings: NseFilingsConfig


def _section(source: dict[str, object], key: str, parent: str) -> dict[str, object]:
    value = source.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"External services config requires an object at {parent}.{key}.")
    return value


def _text(source: dict[str, object], key: str, parent: str) -> str:
    value = source.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"External services config requires a non-empty string at {parent}.{key}.")
    return value.strip()


def _url(source: dict[str, object], key: str, parent: str) -> str:
    value = _text(source, key, parent)
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"External services config has an invalid URL at {parent}.{key}.")
    return value


def _positive_integer(source: dict[str, object], key: str, parent: str) -> int:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"External services config requires a positive integer at {parent}.{key}.")
    return value


def load_external_services(path: Path | None = None) -> ExternalServicesConfig:
    config_path = path or Path(__file__).resolve().parents[1] / "config" / "external_services.json"
    with config_path.open(encoding="utf-8") as file:
        raw: object = json.load(file)
    if not isinstance(raw, dict):
        raise ValueError("External services config must contain a JSON object.")

    mcp = _section(raw, "mcp", "root")
    mcp_server_values = _section(mcp, "servers", "mcp")
    mcp_servers: dict[str, str] = {}
    mcp_scopes: dict[str, str] = {}
    for name, value in mcp_server_values.items():
        if not isinstance(name, str) or not isinstance(value, dict):
            raise ValueError("Each MCP server must be named and configured as an object.")
        mcp_servers[name] = _url(value, "url", f"mcp.servers.{name}")
        scope = value.get("oauth_scope")
        if scope is not None:
            if not isinstance(scope, str) or not scope.strip():
                raise ValueError(
                    f"MCP OAuth scope must be a non-empty string at mcp.servers.{name}.oauth_scope."
                )
            mcp_scopes[name] = scope.strip()
    if not mcp_servers:
        raise ValueError("External services config must define at least one MCP server.")

    nse = _section(raw, "nse_filings", "root")
    api = _section(nse, "api", "nse_filings")
    pages = _section(nse, "pages", "nse_filings")
    nse_filings = NseFilingsConfig(
        financial_results_api=_url(api, "financial_results", "nse_filings.api"),
        integrated_results_api=_url(api, "integrated_results", "nse_filings.api"),
        shareholding_api=_url(api, "shareholding", "nse_filings.api"),
        corporate_actions_api=_url(api, "corporate_actions", "nse_filings.api"),
        corporate_announcements_api=_url(
            api, "corporate_announcements", "nse_filings.api"
        ),
        financial_results_page=_url(pages, "financial_results", "nse_filings.pages"),
        shareholding_page=_url(pages, "shareholding", "nse_filings.pages"),
        corporate_actions_page=_url(pages, "corporate_actions", "nse_filings.pages"),
        corporate_announcements_page=_url(
            pages, "corporate_announcements", "nse_filings.pages"
        ),
        archive_origin=_url(nse, "archive_origin", "nse_filings"),
        request_timeout_seconds=_positive_integer(
            nse, "request_timeout_seconds", "nse_filings"
        ),
        user_agent=_text(nse, "user_agent", "nse_filings"),
    )
    return ExternalServicesConfig(
        mcp_servers=mcp_servers,
        mcp_scopes=mcp_scopes,
        mcp_request_timeout_seconds=_positive_integer(
            mcp, "request_timeout_seconds", "mcp"
        ),
        mcp_sse_read_timeout_seconds=_positive_integer(
            mcp, "sse_read_timeout_seconds", "mcp"
        ),
        nse_filings=nse_filings,
    )


EXTERNAL_SERVICES = load_external_services()
