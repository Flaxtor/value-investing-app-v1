package com.aiva.mobile;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

final class FundamentalData {
	final String companyName;
	final String fetchedAt;
	final String sourceUrl;
	final Double marketCapCrore;
	final Double priceEarnings;
	final Double bookValue;
	final Double dividendYieldPct;
	final Double returnOnCapitalPct;
	final Double returnOnEquityPct;
	final Double faceValue;
	final List<AnnualFinancials> annual;

	FundamentalData(String companyName, String fetchedAt, String sourceUrl,
					Double marketCapCrore, Double priceEarnings, Double bookValue,
					Double dividendYieldPct, Double returnOnCapitalPct,
					Double returnOnEquityPct, Double faceValue,
					List<AnnualFinancials> annual) {
		this.companyName = companyName;
		this.fetchedAt = fetchedAt;
		this.sourceUrl = sourceUrl;
		this.marketCapCrore = marketCapCrore;
		this.priceEarnings = priceEarnings;
		this.bookValue = bookValue;
		this.dividendYieldPct = dividendYieldPct;
		this.returnOnCapitalPct = returnOnCapitalPct;
		this.returnOnEquityPct = returnOnEquityPct;
		this.faceValue = faceValue;
		this.annual = Collections.unmodifiableList(new ArrayList<>(annual));
	}

	JSONObject toJson() throws JSONException {
		JSONObject out = new JSONObject();
		out.put("companyName", companyName);
		out.put("fetchedAt", fetchedAt);
		out.put("sourceUrl", sourceUrl);
		put(out, "marketCapCrore", marketCapCrore);
		put(out, "priceEarnings", priceEarnings);
		put(out, "bookValue", bookValue);
		put(out, "dividendYieldPct", dividendYieldPct);
		put(out, "returnOnCapitalPct", returnOnCapitalPct);
		put(out, "returnOnEquityPct", returnOnEquityPct);
		put(out, "faceValue", faceValue);
		JSONArray rows = new JSONArray();
		for (AnnualFinancials row : annual) {
			JSONObject item = new JSONObject();
			item.put("periodEnd", row.periodEnd);
			put(item, "revenue", row.revenue);
			put(item, "netProfit", row.netProfit);
			put(item, "eps", row.eps);
			put(item, "dividendsPayoutPct", row.dividendsPayoutPct);
			put(item, "interest", row.interest);
			put(item, "equityCapital", row.equityCapital);
			put(item, "reserves", row.reserves);
			put(item, "borrowings", row.borrowings);
			put(item, "totalAssets", row.totalAssets);
			put(item, "fixedAssets", row.fixedAssets);
			put(item, "operatingCashFlow", row.operatingCashFlow);
			put(item, "freeCashFlow", row.freeCashFlow);
			rows.put(item);
		}
		out.put("annual", rows);
		return out;
	}

	static FundamentalData fromJson(JSONObject json) throws JSONException {
		ArrayList<AnnualFinancials> annual = new ArrayList<>();
		JSONArray rows = json.optJSONArray("annual");
		if (rows != null) {
			for (int i = 0; i < rows.length(); i++) {
				JSONObject item = rows.optJSONObject(i);
				if (item == null) continue;
				AnnualFinancials row = new AnnualFinancials(item.optString("periodEnd", ""));
				row.revenue = number(item, "revenue");
				row.netProfit = number(item, "netProfit");
				row.eps = number(item, "eps");
				row.dividendsPayoutPct = number(item, "dividendsPayoutPct");
				row.interest = number(item, "interest");
				row.equityCapital = number(item, "equityCapital");
				row.reserves = number(item, "reserves");
				row.borrowings = number(item, "borrowings");
				row.totalAssets = number(item, "totalAssets");
				row.fixedAssets = number(item, "fixedAssets");
				row.operatingCashFlow = number(item, "operatingCashFlow");
				row.freeCashFlow = number(item, "freeCashFlow");
				annual.add(row);
			}
		}
		return new FundamentalData(json.optString("companyName", ""),
				json.optString("fetchedAt", ""), json.optString("sourceUrl", ""),
				number(json, "marketCapCrore"), number(json, "priceEarnings"),
				number(json, "bookValue"), number(json, "dividendYieldPct"),
				number(json, "returnOnCapitalPct"), number(json, "returnOnEquityPct"),
				number(json, "faceValue"), annual);
	}

	private static Double number(JSONObject object, String key) {
		if (!object.has(key) || object.isNull(key)) return null;
		double value = object.optDouble(key, Double.NaN);
		return Double.isFinite(value) ? value : null;
	}

	private static void put(JSONObject object, String key, Double value) throws JSONException {
		object.put(key, value == null ? JSONObject.NULL : value);
	}
}
