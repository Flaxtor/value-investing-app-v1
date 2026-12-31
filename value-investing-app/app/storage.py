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
                CREATE TABLE IF NOT EXISTS watchlist (
                    symbol TEXT PRIMARY KEY,
                    added_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stock_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    threshold REAL NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_triggered_at TEXT
                );
                CREATE TABLE IF NOT EXISTS portfolios (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS portfolio_holdings (
                    portfolio_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    average_cost REAL NOT NULL,
                    PRIMARY KEY (portfolio_id, symbol),
                    FOREIGN KEY (portfolio_id) REFERENCES portfolios(id) ON DELETE CASCADE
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

    def load_watchlist(self) -> list[str]:
        with self.connect() as db:
            rows = db.execute("SELECT symbol FROM watchlist ORDER BY added_at, symbol").fetchall()
        return [str(row[0]) for row in rows]

    def set_watchlist(self, symbols: list[str]) -> None:
        unique = list(dict.fromkeys(str(symbol).upper() for symbol in symbols))[:5]
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute("DELETE FROM watchlist")
            db.executemany(
                "INSERT INTO watchlist (symbol, added_at) VALUES (?, ?)",
                [(symbol, now) for symbol in unique],
            )

    def save_alert(self, symbol: str, direction: str, threshold: float) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute(
                """INSERT INTO stock_alerts
                   (symbol, direction, threshold, enabled, created_at)
                   VALUES (?, ?, ?, 1, ?)""",
                (symbol.upper(), direction, float(threshold), now),
            )

    def load_alerts(self, symbol: str | None = None) -> list[dict]:
        with self.connect() as db:
            if symbol:
                rows = db.execute(
                    "SELECT id, symbol, direction, threshold, enabled, created_at, last_triggered_at FROM stock_alerts WHERE symbol=? ORDER BY id",
                    (symbol.upper(),),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT id, symbol, direction, threshold, enabled, created_at, last_triggered_at FROM stock_alerts ORDER BY id"
                ).fetchall()
        return [
            {"id": row[0], "symbol": row[1], "direction": row[2], "threshold": row[3], "enabled": bool(row[4]), "created_at": row[5], "last_triggered_at": row[6]}
            for row in rows
        ]

    def delete_alert(self, alert_id: int) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM stock_alerts WHERE id=?", (alert_id,))

    def trigger_alert(self, alert_id: int) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE stock_alerts SET last_triggered_at=? WHERE id=?",
                (datetime.now(timezone.utc).isoformat(), alert_id),
            )

    def create_portfolio(self, name: str) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as db:
            cursor = db.execute("INSERT OR IGNORE INTO portfolios (name, created_at) VALUES (?, ?)", (name.strip(), now))
            row = db.execute("SELECT id FROM portfolios WHERE name=?", (name.strip(),)).fetchone()
            if row is None:
                raise ValueError("Portfolio name could not be created.")
            return int(row[0])

    def load_portfolios(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT id, name, created_at FROM portfolios ORDER BY name").fetchall()
        return [{"id": row[0], "name": row[1], "created_at": row[2]} for row in rows]

    def save_holding(self, portfolio_id: int, symbol: str, quantity: float, average_cost: float) -> None:
        if quantity <= 0 or average_cost < 0:
            raise ValueError("Quantity must be positive and average cost cannot be negative.")
        with self.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO portfolio_holdings
                   (portfolio_id, symbol, quantity, average_cost)
                   VALUES (?, ?, ?, ?)""",
                (portfolio_id, symbol.upper(), float(quantity), float(average_cost)),
            )

    def remove_holding(self, portfolio_id: int, symbol: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM portfolio_holdings WHERE portfolio_id=? AND symbol=?", (portfolio_id, symbol.upper()))

    def load_holdings(self, portfolio_id: int) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT symbol, quantity, average_cost FROM portfolio_holdings WHERE portfolio_id=? ORDER BY symbol",
                (portfolio_id,),
            ).fetchall()
        return [{"symbol": row[0], "quantity": row[1], "average_cost": row[2]} for row in rows]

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
