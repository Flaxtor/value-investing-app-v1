from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd


FUNDAMENTALS_SCHEMA_VERSION = 6


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS bars (
                    symbol TEXT NOT NULL,
                    date TEXT NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL,
                    source TEXT NOT NULL,
                    PRIMARY KEY (symbol, date)
                );
                CREATE TABLE IF NOT EXISTS tool_catalogues (
                    server_name TEXT PRIMARY KEY,
                    endpoint TEXT NOT NULL,
                    discovered_at TEXT NOT NULL,
                    tools_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS corporate_actions (
                    symbol TEXT NOT NULL,
                    ex_date TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    adjustment_factor REAL,
                    raw_json TEXT NOT NULL,
                    PRIMARY KEY (symbol, ex_date, action_type, purpose)
                );
                CREATE TABLE IF NOT EXISTS live_quotes (
                    symbol TEXT PRIMARY KEY,
                    received_at TEXT NOT NULL,
                    quote_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fundamental_snapshots (
                    symbol TEXT PRIMARY KEY,
                    fetched_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                """
            )

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def has_bars(self, symbol: str) -> bool:
        with self.connect() as db:
            row = db.execute("SELECT 1 FROM bars WHERE symbol = ? LIMIT 1", (symbol,)).fetchone()
        return row is not None

    def save_bars(
        self, symbol: str, frame: pd.DataFrame, source: str, replace_existing: bool = False
    ) -> None:
        records = [
            (
                symbol, pd.to_datetime(row.Date).strftime("%Y-%m-%d"), float(row.Open), float(row.High),
                float(row.Low), float(row.Close), float(row.Volume), source,
            )
            for row in frame.itertuples(index=False)
        ]
        with self.connect() as db:
            if replace_existing:
                db.execute("DELETE FROM bars WHERE symbol = ?", (symbol,))
            db.executemany(
                """INSERT OR REPLACE INTO bars
                   (symbol, date, open, high, low, close, volume, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                records,
            )

    def save_corporate_actions(self, symbol: str, actions: list[dict]) -> None:
        rows = [
            (
                symbol,
                str(action.get("exDate", "")),
                str(action.get("actionType", "UNKNOWN")),
                str(action.get("purpose", "")),
                float(action["adjustmentFactor"]) if action.get("adjustmentFactor") is not None else None,
                json.dumps(action, ensure_ascii=True),
            )
            for action in actions
        ]
        with self.connect() as db:
            db.execute("DELETE FROM corporate_actions WHERE symbol = ?", (symbol,))
            db.executemany(
                """INSERT OR REPLACE INTO corporate_actions
                   (symbol, ex_date, action_type, purpose, adjustment_factor, raw_json)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                rows,
            )

    def load_bars(self, symbol: str) -> tuple[pd.DataFrame, str | None]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT date, open, high, low, close, volume, source FROM bars WHERE symbol = ? ORDER BY date",
                (symbol,),
            ).fetchall()
        if not rows:
            return pd.DataFrame(), None
        frame = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume", "Source"])
        source = str(frame["Source"].iloc[-1])
        return frame.drop(columns=["Source"]), source

    def save_catalogue(self, server_name: str, endpoint: str, tools: list[dict], discovered_at: str) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO tool_catalogues
                   (server_name, endpoint, discovered_at, tools_json) VALUES (?, ?, ?, ?)""",
                (server_name, endpoint, discovered_at, json.dumps(tools, ensure_ascii=True)),
            )

    def load_catalogue(self, server_name: str) -> tuple[str, list[dict]] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT discovered_at, tools_json FROM tool_catalogues WHERE server_name = ?",
                (server_name,),
            ).fetchone()
        return None if row is None else (str(row[0]), json.loads(row[1]))

    def save_live_quote(self, symbol: str, received_at: str, quote: dict) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO live_quotes (symbol, received_at, quote_json)
                   VALUES (?, ?, ?)""",
                (symbol, received_at, json.dumps(quote, ensure_ascii=True)),
            )

    def load_live_quote(self, symbol: str) -> tuple[str, dict] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT received_at, quote_json FROM live_quotes WHERE symbol = ?",
                (symbol,),
            ).fetchone()
        return None if row is None else (str(row[0]), json.loads(row[1]))

    def save_fundamentals(self, symbol: str, fetched_at: str, payload: dict) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO fundamental_snapshots
                   (symbol, fetched_at, payload_json) VALUES (?, ?, ?)""",
                (symbol, fetched_at, json.dumps(payload, ensure_ascii=True)),
            )

    def load_fundamentals(self, symbol: str) -> tuple[str, dict] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT fetched_at, payload_json FROM fundamental_snapshots WHERE symbol = ?",
                (symbol,),
            ).fetchone()
        return None if row is None else (str(row[0]), json.loads(row[1]))

    def fundamentals_are_fresh(
        self, symbol: str, ttl: timedelta, now: datetime | None = None
    ) -> bool:
        cached = self.load_fundamentals(symbol)
        if cached is None:
            return False
        fetched_at, payload = cached
        if payload.get("schema_version") != FUNDAMENTALS_SCHEMA_VERSION:
            return False
        fetched_at = datetime.fromisoformat(fetched_at)
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        age = current - fetched_at
        return timedelta(0) <= age < ttl
