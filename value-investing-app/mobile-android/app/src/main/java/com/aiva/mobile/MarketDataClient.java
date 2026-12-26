package com.aiva.mobile;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.stream.Collectors;

final class MarketDataClient {
	private static final String ORIGIN = "https://query1.finance.yahoo.com";
	private static final String USER_AGENT = "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36";

	static final class Result {
		final List<PriceBar> bars;
		final Double quote;
		final String quoteTime;
		final List<String> errors;

		Result(List<PriceBar> bars, Double quote, String quoteTime, List<String> errors) {
			this.bars = bars;
			this.quote = quote;
			this.quoteTime = quoteTime;
			this.errors = errors;
		}
	}

	private MarketDataClient() { }

	static Result fetch(String symbol) {
		ArrayList<String> errors = new ArrayList<>();
		try {
			JSONObject response = getJson(ORIGIN + "/v8/finance/chart/" + encode(symbol)
					+ ".NS?range=5y&interval=1d");
			JSONObject chart = response.optJSONObject("chart");
			if (chart == null) throw new JSONException("The market-data response did not contain chart data.");
			JSONObject chartError = chart.optJSONObject("error");
			if (chartError != null && !chartError.isNull("description")) {
				throw new IOException(chartError.optString("description", "Market-data provider returned an error."));
			}
			JSONArray results = chart.optJSONArray("result");
			if (results == null || results.length() == 0) {
				throw new IOException("No price history was returned for " + symbol + ".");
			}
			JSONObject result = results.getJSONObject(0);
			JSONObject meta = result.optJSONObject("meta");
			JSONArray timestamps = result.optJSONArray("timestamp");
			JSONObject indicators = result.optJSONObject("indicators");
			JSONArray quotes = indicators == null ? null : indicators.optJSONArray("quote");
			if (timestamps == null || quotes == null || quotes.length() == 0) {
				throw new IOException("The provider returned an incomplete price-history response.");
			}
			JSONObject quote = quotes.getJSONObject(0);
			JSONArray opens = quote.optJSONArray("open");
			JSONArray highs = quote.optJSONArray("high");
			JSONArray lows = quote.optJSONArray("low");
			JSONArray closes = quote.optJSONArray("close");
			JSONArray volumes = quote.optJSONArray("volume");
			if (opens == null || highs == null || lows == null || closes == null || volumes == null) {
				throw new IOException("The provider did not return OHLCV history.");
			}
			String timezone = meta == null ? "Asia/Kolkata" : meta.optString("exchangeTimezoneName", "Asia/Kolkata");
			DateTimeFormatter dateFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd", Locale.US);
			ArrayList<PriceBar> bars = new ArrayList<>();
			for (int i = 0; i < timestamps.length(); i++) {
				long timestamp = timestamps.optLong(i, 0);
				if (timestamp <= 0) continue;
				Double open = arrayNumber(opens, i);
				Double high = arrayNumber(highs, i);
				Double low = arrayNumber(lows, i);
				Double close = arrayNumber(closes, i);
				Double volume = arrayNumber(volumes, i);
				if (open == null || high == null || low == null || close == null || volume == null
						|| open <= 0 || high <= 0 || low <= 0 || close <= 0 || volume <= 0 || high < low) continue;
				String date = Instant.ofEpochSecond(timestamp).atZone(ZoneId.of(timezone)).toLocalDate().format(dateFormatter);
				bars.add(new PriceBar(date, open, high, low, close, volume));
			}
			bars.sort((left, right) -> left.date.compareTo(right.date));
			if (bars.isEmpty()) throw new IOException("No valid daily OHLCV rows were returned for " + symbol + ".");
			Double currentPrice = meta == null ? null : parseNumber(meta.opt("regularMarketPrice"));
			if (currentPrice == null) currentPrice = bars.get(bars.size() - 1).close;
			long quoteEpoch = meta == null ? 0 : meta.optLong("regularMarketTime", 0);
			String quoteTime = quoteEpoch > 0 ? Instant.ofEpochSecond(quoteEpoch).toString() : bars.get(bars.size() - 1).date;
			return new Result(bars, currentPrice, quoteTime, errors);
		} catch (IOException | JSONException | RuntimeException error) {
			errors.add("Yahoo Finance market data unavailable: " + concise(error));
			return new Result(new ArrayList<>(), null, null, errors);
		}
	}

	private static Double arrayNumber(JSONArray values, int index) {
		return index < values.length() ? parseNumber(values.opt(index)) : null;
	}

	private static JSONObject getJson(String address) throws IOException, JSONException {
		HttpURLConnection connection = open(new URL(address));
		try {
			int status = connection.getResponseCode();
			InputStream stream = status >= 200 && status < 300 ? connection.getInputStream() : connection.getErrorStream();
			String body;
			try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
				body = reader.lines().collect(Collectors.joining("\n"));
			}
			if (status < 200 || status >= 300) {
				throw new IOException("HTTP " + status + (body.isEmpty() ? "" : " from Yahoo Finance"));
			}
			return new JSONObject(body);
		} finally {
			connection.disconnect();
		}
	}

	private static HttpURLConnection open(URL url) throws IOException {
		HttpURLConnection connection = (HttpURLConnection) url.openConnection();
		connection.setRequestMethod("GET");
		connection.setConnectTimeout(15000);
		connection.setReadTimeout(20000);
		connection.setInstanceFollowRedirects(true);
		connection.setRequestProperty("User-Agent", USER_AGENT);
		connection.setRequestProperty("Accept", "application/json, text/plain, */*");
		connection.setRequestProperty("Accept-Language", "en-US,en;q=0.9");
		connection.setRequestProperty("Referer", "https://finance.yahoo.com/");
		return connection;
	}

	private static String encode(String value) {
		return URLEncoder.encode(value, StandardCharsets.UTF_8);
	}

	private static Double parseNumber(Object value) {
		if (value == null || value == JSONObject.NULL) return null;
		try {
			String text = value.toString().replace(",", "").trim();
			double number = Double.parseDouble(text);
			return Double.isFinite(number) ? number : null;
		} catch (NumberFormatException error) {
			return null;
		}
	}

	private static String concise(Throwable error) {
		String message = error.getMessage();
		if (message == null || message.trim().isEmpty()) return error.getClass().getSimpleName();
		return message.length() > 150 ? message.substring(0, 150) : message;
	}
}
