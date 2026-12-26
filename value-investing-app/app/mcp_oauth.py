from __future__ import annotations

import asyncio
import hashlib
import json
import queue
import threading
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

import keyring
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider, TokenStorage
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)

from .external_config import EXTERNAL_SERVICES


class KeyringTokenStorage(TokenStorage):
    def __init__(self, provider_name: str, endpoint: str):
        endpoint_id = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:16]
        self.service_name = (
            f"AIVA MCP OAuth ({provider_name.casefold()}:{endpoint_id})"
        )

    async def _get(self, account: str) -> str | None:
        return await asyncio.to_thread(keyring.get_password, self.service_name, account)

    async def _set(self, account: str, secret: str) -> None:
        await asyncio.to_thread(keyring.set_password, self.service_name, account, secret)

    async def get_tokens(self) -> OAuthToken | None:
        saved = await self._get("tokens")
        if saved is None:
            return None
        try:
            return OAuthToken.model_validate_json(saved)
        except ValueError as error:
            raise RuntimeError("Stored provider OAuth tokens are invalid; reconnect the provider.") from error

    async def set_tokens(self, tokens: OAuthToken) -> None:
        await self._set("tokens", tokens.model_dump_json())

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        saved = await self._get("client-info")
        if saved is None:
            return None
        try:
            return OAuthClientInformationFull.model_validate_json(saved)
        except ValueError as error:
            raise RuntimeError("Stored provider OAuth client details are invalid; reconnect the provider.") from error

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        await self._set("client-info", client_info.model_dump_json())


class _OAuthCallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/oauth/callback":
            self.send_error(404)
            return

        query = parse_qs(parsed.query)
        code = query.get("code", [""])[0]
        state = query.get("state", [None])[0]
        error = query.get("error_description", query.get("error", [None]))[0]
        self.server.callback_queue.put((code, state, error))

        body = (
            b"<!doctype html><html><body><h2>AIVA authorization received</h2>"
            b"<p>You can close this browser tab and return to AIVA.</p></body></html>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


class _OAuthCallbackServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _OAuthCallbackHandler)
        self.callback_queue: queue.Queue[tuple[str, str | None, str | None]] = queue.Queue()
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    def __enter__(self) -> _OAuthCallbackServer:
        self._thread.start()
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        self.shutdown()
        self.server_close()
        self._thread.join(timeout=2)


class McpOAuthClient:
    READ_ONLY_SCOPES = {
        "screener": "stockscans:read",
        "tickertape": "market_data",
    }

    def __init__(self, endpoint: str, scope: str, provider_name: str):
        if not endpoint.strip() or not scope.strip() or not provider_name.strip():
            raise ValueError("An MCP endpoint, OAuth scope, and provider name are required.")
        required_scope = self.READ_ONLY_SCOPES.get(provider_name.casefold())
        if required_scope and scope.strip() != required_scope:
            raise ValueError(
                f"{provider_name} OAuth is limited to the read-only {required_scope!r} scope."
            )
        self.endpoint = endpoint
        self.scope = scope
        self.provider_name = provider_name
        self.storage = KeyringTokenStorage(provider_name, endpoint)

    def discover(self) -> tuple[str, list[dict[str, Any]]]:
        tools = asyncio.run(self._discover())
        return datetime.now(timezone.utc).isoformat(timespec="seconds"), tools

    async def _discover(self) -> list[dict[str, Any]]:
        with _OAuthCallbackServer() as callback_server:
            callback_url = (
                f"http://127.0.0.1:{callback_server.server_port}/oauth/callback"
            )
            auth = self._oauth_provider(callback_server, callback_url)
            async with streamablehttp_client(
                self.endpoint,
                timeout=EXTERNAL_SERVICES.mcp_request_timeout_seconds,
                sse_read_timeout=EXTERNAL_SERVICES.mcp_sse_read_timeout_seconds,
                auth=auth,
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

    async def _call_tools(
        self, calls: list[tuple[str, dict[str, Any]]]
    ) -> list[dict[str, Any]]:
        if not calls:
            return []
        with _OAuthCallbackServer() as callback_server:
            callback_url = (
                f"http://127.0.0.1:{callback_server.server_port}/oauth/callback"
            )
            auth = self._oauth_provider(callback_server, callback_url)
            async with streamablehttp_client(
                self.endpoint,
                timeout=EXTERNAL_SERVICES.mcp_request_timeout_seconds,
                sse_read_timeout=EXTERNAL_SERVICES.mcp_sse_read_timeout_seconds,
                auth=auth,
            ) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    outputs = []
                    for tool_name, arguments in calls:
                        result = await session.call_tool(tool_name, arguments)
                        if result.isError:
                            details = " ".join(
                                getattr(item, "text", "")
                                for item in result.content
                                if getattr(item, "text", "")
                            )
                            raise RuntimeError(
                                f"{tool_name} failed: {details or 'MCP tool returned an error.'}"
                            )
                        if isinstance(result.structuredContent, dict):
                            outputs.append(result.structuredContent)
                            continue
                        decoded_result = None
                        for item in result.content:
                            text = getattr(item, "text", "")
                            if not text:
                                continue
                            try:
                                decoded = json.loads(text)
                            except json.JSONDecodeError:
                                continue
                            if isinstance(decoded, dict):
                                decoded_result = decoded
                                break
                        if decoded_result is None:
                            raise RuntimeError(
                                f"{tool_name} returned no structured JSON data."
                            )
                        outputs.append(decoded_result)
                    return outputs

    async def _call_tool(
        self, tool_name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        return (await self._call_tools([(tool_name, arguments)]))[0]

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return asyncio.run(self._call_tool(tool_name, arguments))

    def call_tools(
        self, calls: list[tuple[str, dict[str, Any]]]
    ) -> list[dict[str, Any]]:
        return asyncio.run(self._call_tools(calls))

    def _oauth_provider(
        self, callback_server: _OAuthCallbackServer, callback_url: str
    ) -> OAuthClientProvider:
        async def open_authorization_page(url: str) -> None:
            opened = await asyncio.to_thread(webbrowser.open, url, 2)
            if not opened:
                raise RuntimeError(
                    "Could not open the provider authorization page in a browser."
                )

        async def receive_callback() -> tuple[str, str | None]:
            try:
                code, state, error = await asyncio.to_thread(
                    callback_server.callback_queue.get, True, 300
                )
            except queue.Empty as exception:
                raise TimeoutError(
                    "Timed out waiting for provider authorization in the browser."
                ) from exception
            if error:
                raise RuntimeError(f"Provider authorization failed: {error}")
            if not code:
                raise RuntimeError("Provider authorization returned no code.")
            return code, state

        metadata = OAuthClientMetadata(
            redirect_uris=[callback_url],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            scope=self.scope,
            client_name=f"AIVA - AI for Value Investing ({self.provider_name.title()})",
        )
        return OAuthClientProvider(
            server_url=self.endpoint,
            client_metadata=metadata,
            storage=self.storage,
            redirect_handler=open_authorization_page,
            callback_handler=receive_callback,
            timeout=300,
        )
