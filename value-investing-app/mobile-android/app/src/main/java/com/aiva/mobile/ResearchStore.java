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

final class ResearchStore extends SQLiteOpenHelper {
	private static final String DATABASE_NAME = "aiva-mobile.db";
	private static final int DATABASE_VERSION = 2;

	ResearchStore(Context context) {
		super(context, DATABASE_NAME, null, DATABASE_VERSION);
	}

	@Override public void onCreate(SQLiteDatabase db) {
		db.execSQL("CREATE TABLE bars (symbol TEXT NOT NULL, date TEXT NOT NULL, open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL, source TEXT NOT NULL, PRIMARY KEY(symbol,date))");
		db.execSQL("CREATE INDEX bars_symbol_date ON bars(symbol,date)");
		db.execSQL("CREATE TABLE quotes (symbol TEXT PRIMARY KEY, price REAL NOT NULL, received_at TEXT NOT NULL)");
		createFundamentalsTable(db);
	}

	@Override public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
		if (oldVersion < 2) createFundamentalsTable(db);
	}

	private static void createFundamentalsTable(SQLiteDatabase db) {
		db.execSQL("CREATE TABLE IF NOT EXISTS fundamentals (symbol TEXT PRIMARY KEY, payload_json TEXT NOT NULL)");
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

	synchronized FundamentalData loadFundamentals(String symbol) throws JSONException {
		try (Cursor cursor = getReadableDatabase().rawQuery(
				"SELECT payload_json FROM fundamentals WHERE symbol=?", new String[]{symbol})) {
			return cursor.moveToFirst() ? FundamentalData.fromJson(new JSONObject(cursor.getString(0))) : null;
		}
	}
}
