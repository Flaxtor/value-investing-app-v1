package com.aiva.mobile;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

final class ResearchStore extends SQLiteOpenHelper {
	private static final String DATABASE_NAME = "aiva-mobile.db";
	private static final int DATABASE_VERSION = 3;

	ResearchStore(Context context) {
		super(context, DATABASE_NAME, null, DATABASE_VERSION);
	}

	@Override public void onCreate(SQLiteDatabase db) {
		db.execSQL("CREATE TABLE bars (symbol TEXT NOT NULL, date TEXT NOT NULL, open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL, source TEXT NOT NULL, PRIMARY KEY(symbol,date))");
		db.execSQL("CREATE INDEX bars_symbol_date ON bars(symbol,date)");
		db.execSQL("CREATE TABLE quotes (symbol TEXT PRIMARY KEY, price REAL NOT NULL, received_at TEXT NOT NULL)");
		createFundamentalsTable(db);
		createUserResearchTables(db);
	}

	@Override public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
		if (oldVersion < 2) createFundamentalsTable(db);
		if (oldVersion < 3) createUserResearchTables(db);
	}

	private static void createFundamentalsTable(SQLiteDatabase db) {
		db.execSQL("CREATE TABLE IF NOT EXISTS fundamentals (symbol TEXT PRIMARY KEY, payload_json TEXT NOT NULL)");
	}

	private static void createUserResearchTables(SQLiteDatabase db) {
		db.execSQL("CREATE TABLE IF NOT EXISTS watchlist (symbol TEXT PRIMARY KEY, added_at TEXT NOT NULL)");
		db.execSQL("CREATE TABLE IF NOT EXISTS stock_alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, direction TEXT NOT NULL, threshold REAL NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, last_triggered_at TEXT)");
		db.execSQL("CREATE TABLE IF NOT EXISTS portfolios (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)");
		db.execSQL("CREATE TABLE IF NOT EXISTS portfolio_holdings (portfolio_id INTEGER NOT NULL, symbol TEXT NOT NULL, quantity REAL NOT NULL, average_cost REAL NOT NULL, PRIMARY KEY(portfolio_id,symbol))");
	}

	synchronized List<PriceBar> loadBars(String symbol) {
		ArrayList<PriceBar> bars = new ArrayList<>();
		try (Cursor cursor = getReadableDatabase().query("bars",
				new String[]{"date", "open", "high", "low", "close", "volume"},
				"symbol=?", new String[]{symbol}, null, null, "date ASC")) {
			while (cursor.moveToNext()) {
				bars.add(new PriceBar(cursor.getString(0), cursor.getDouble(1), cursor.getDouble(2),
						cursor.getDouble(3), cursor.getDouble(4), cursor.getDouble(5)));
			}
		}
		return bars;
	}

	synchronized void saveBars(String symbol, List<PriceBar> bars, String source, boolean replace) {
		SQLiteDatabase db = getWritableDatabase();
		db.beginTransaction();
		try {
			if (replace) db.delete("bars", "symbol=?", new String[]{symbol});
			for (PriceBar bar : bars) {
				ContentValues values = new ContentValues();
				values.put("symbol", symbol);
				values.put("date", bar.date);
				values.put("open", bar.open);
				values.put("high", bar.high);
				values.put("low", bar.low);
				values.put("close", bar.close);
				values.put("volume", bar.volume);
				values.put("source", source);
				db.insertWithOnConflict("bars", null, values, SQLiteDatabase.CONFLICT_REPLACE);
			}
			db.setTransactionSuccessful();
		} finally {
			db.endTransaction();
		}
	}

	synchronized String getSource(String symbol) {
		try (Cursor cursor = getReadableDatabase().rawQuery(
				"SELECT source FROM bars WHERE symbol=? ORDER BY date DESC LIMIT 1", new String[]{symbol})) {
			return cursor.moveToFirst() ? cursor.getString(0) : null;
		}
	}

	synchronized void saveQuote(String symbol, double price, String receivedAt) {
		ContentValues values = new ContentValues();
		values.put("symbol", symbol);
		values.put("price", price);
		values.put("received_at", receivedAt);
		getWritableDatabase().insertWithOnConflict("quotes", null, values, SQLiteDatabase.CONFLICT_REPLACE);
	}

	synchronized double getQuote(String symbol) {
		try (Cursor cursor = getReadableDatabase().rawQuery(
				"SELECT price FROM quotes WHERE symbol=?", new String[]{symbol})) {
			return cursor.moveToFirst() ? cursor.getDouble(0) : Double.NaN;
		}
	}

	synchronized String getQuoteTime(String symbol) {
		try (Cursor cursor = getReadableDatabase().rawQuery(
				"SELECT received_at FROM quotes WHERE symbol=?", new String[]{symbol})) {
			return cursor.moveToFirst() ? cursor.getString(0) : null;
		}
	}

	synchronized void saveFundamentals(String symbol, FundamentalData data) throws JSONException {
		ContentValues values = new ContentValues();
		values.put("symbol", symbol);
		values.put("payload_json", data.toJson().toString());
		getWritableDatabase().insertWithOnConflict("fundamentals", null, values, SQLiteDatabase.CONFLICT_REPLACE);
	}

	synchronized void setWatchlist(List<String> symbols) {
		SQLiteDatabase db = getWritableDatabase();
		db.beginTransaction();
		try {
			db.delete("watchlist", null, null);
			for (String symbol : symbols) {
				if (symbol == null || symbol.trim().isEmpty()) continue;
				ContentValues values = new ContentValues();
				values.put("symbol", symbol.trim().toUpperCase(Locale.ROOT));
				values.put("added_at", java.time.Instant.now().toString());
				db.insertWithOnConflict("watchlist", null, values, SQLiteDatabase.CONFLICT_REPLACE);
			}
			db.setTransactionSuccessful();
		} finally { db.endTransaction(); }
	}

	synchronized List<String> loadWatchlist() {
		ArrayList<String> symbols = new ArrayList<>();
		try (Cursor cursor = getReadableDatabase().rawQuery("SELECT symbol FROM watchlist ORDER BY added_at,symbol LIMIT 5", null)) {
			while (cursor.moveToNext()) symbols.add(cursor.getString(0));
		}
		return symbols;
	}

	synchronized void saveAlert(String symbol, String direction, double threshold) {
		ContentValues values = new ContentValues();
		values.put("symbol", symbol);
		values.put("direction", direction);
		values.put("threshold", threshold);
		values.put("enabled", 1);
		values.put("created_at", java.time.Instant.now().toString());
		getWritableDatabase().insert("stock_alerts", null, values);
	}

	synchronized List<StockAlert> loadAlerts(String symbol) {
		ArrayList<StockAlert> alerts = new ArrayList<>();
		try (Cursor cursor = getReadableDatabase().query("stock_alerts", new String[]{"id","symbol","direction","threshold","last_triggered_at"},
				"symbol=? AND enabled=1", new String[]{symbol}, null, null, "id")) {
			while (cursor.moveToNext()) alerts.add(new StockAlert(cursor.getInt(0), cursor.getString(1), cursor.getString(2), cursor.getDouble(3), cursor.getString(4)));
		}
		return alerts;
	}

	synchronized void triggerAlert(int id) {
		ContentValues values = new ContentValues();
		values.put("last_triggered_at", java.time.Instant.now().toString());
		getWritableDatabase().update("stock_alerts", values, "id=?", new String[]{String.valueOf(id)});
	}

	static final class StockAlert {
		final int id;
		final String symbol;
		final String direction;
		final double threshold;
		final String lastTriggeredAt;
		StockAlert(int id, String symbol, String direction, double threshold, String lastTriggeredAt) {
			this.id = id; this.symbol = symbol; this.direction = direction; this.threshold = threshold; this.lastTriggeredAt = lastTriggeredAt;
		}
	}

	synchronized long createPortfolio(String name) {
		SQLiteDatabase db = getWritableDatabase();
		ContentValues values = new ContentValues();
		values.put("name", name);
		values.put("created_at", java.time.Instant.now().toString());
		long id = db.insertWithOnConflict("portfolios", null, values, SQLiteDatabase.CONFLICT_IGNORE);
		if (id < 0) {
			try (Cursor cursor = db.query("portfolios", new String[]{"id"}, "name=?", new String[]{name}, null, null, null)) {
				if (cursor.moveToFirst()) return cursor.getLong(0);
			}
		}
		return id;
	}

	synchronized List<String> loadPortfolioNames() {
		ArrayList<String> names = new ArrayList<>();
		try (Cursor cursor = getReadableDatabase().query("portfolios", new String[]{"name"}, null, null, null, null, "name")) {
			while (cursor.moveToNext()) names.add(cursor.getString(0));
		}
		return names;
	}

	synchronized long getPortfolioId(String name) {
		try (Cursor cursor = getReadableDatabase().query("portfolios", new String[]{"id"}, "name=?", new String[]{name}, null, null, null)) {
			return cursor.moveToFirst() ? cursor.getLong(0) : -1;
		}
	}

	synchronized void saveHolding(long portfolioId, String symbol, double quantity, double averageCost) {
		ContentValues values = new ContentValues();
		values.put("portfolio_id", portfolioId);
		values.put("symbol", symbol);
		values.put("quantity", quantity);
		values.put("average_cost", averageCost);
		getWritableDatabase().insertWithOnConflict("portfolio_holdings", null, values, SQLiteDatabase.CONFLICT_REPLACE);
	}

	synchronized List<Holding> loadHoldings(long portfolioId) {
		ArrayList<Holding> holdings = new ArrayList<>();
		try (Cursor cursor = getReadableDatabase().query("portfolio_holdings", new String[]{"symbol","quantity","average_cost"},
				"portfolio_id=?", new String[]{String.valueOf(portfolioId)}, null, null, "symbol")) {
			while (cursor.moveToNext()) holdings.add(new Holding(cursor.getString(0), cursor.getDouble(1), cursor.getDouble(2)));
		}
		return holdings;
	}

	static final class Holding {
		final String symbol;
		final double quantity;
		final double averageCost;
		Holding(String symbol, double quantity, double averageCost) { this.symbol=symbol; this.quantity=quantity; this.averageCost=averageCost; }
	}

	synchronized FundamentalData loadFundamentals(String symbol) throws JSONException {
		try (Cursor cursor = getReadableDatabase().rawQuery(
				"SELECT payload_json FROM fundamentals WHERE symbol=?", new String[]{symbol})) {
			return cursor.moveToFirst() ? FundamentalData.fromJson(new JSONObject(cursor.getString(0))) : null;
		}
	}
}
