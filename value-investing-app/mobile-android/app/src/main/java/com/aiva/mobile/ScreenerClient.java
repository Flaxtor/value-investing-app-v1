package com.aiva.mobile;

import org.jsoup.Connection;
import org.jsoup.Jsoup;
import org.jsoup.nodes.Document;
import org.jsoup.nodes.Element;
import org.jsoup.select.Elements;

import java.io.IOException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class ScreenerClient {
	private static final String ORIGIN = "https://www.screener.in";
	private static final Pattern DATE = Pattern.compile("^(?:Mar|Jun|Sep|Dec)\\s+(20\\d{2})$", Pattern.CASE_INSENSITIVE);

	private ScreenerClient() { }

	static FundamentalData fetch(Company company) throws IOException {
		String url = ORIGIN + "/company/" + company.symbol + "/consolidated/";
		Connection connection = Jsoup.connect(url)
				.userAgent("Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36")
				.header("Accept", "text/html,application/xhtml+xml")
				.timeout(20000)
				.followRedirects(true);
		Document document = connection.get();
		if (document.selectFirst("#profit-loss table.data-table") == null) {
			throw new IOException("The company page did not contain a readable financial-results table.");
		}

		TreeMap<String, AnnualFinancials> periods = new TreeMap<>();
		readTable(document, "profit-loss", periods, (row, value) -> {
			switch (row) {
				case "sales": value.target.revenue = value.amount; break;
				case "net profit": value.target.netProfit = value.amount; break;
				case "eps in rs": value.target.eps = value.amount; break;
				case "dividend payout %": value.target.dividendsPayoutPct = value.amount; break;
				case "interest": value.target.interest = value.amount; break;
				default: break;
			}
		});
		readTable(document, "balance-sheet", periods, (row, value) -> {
			switch (row) {
				case "equity capital": value.target.equityCapital = value.amount; break;
				case "reserves": value.target.reserves = value.amount; break;
				case "borrowings": value.target.borrowings = value.amount; break;
				case "total assets": value.target.totalAssets = value.amount; break;
				case "fixed assets": value.target.fixedAssets = value.amount; break;
				default: break;
			}
		});
		readTable(document, "cash-flow", periods, (row, value) -> {
			switch (row) {
				case "cash from operating activity": value.target.operatingCashFlow = value.amount; break;
				case "free cash flow": value.target.freeCashFlow = value.amount; break;
				default: break;
			}
		});

		List<AnnualFinancials> annual = new ArrayList<>(periods.values());
		if (annual.isEmpty()) throw new IOException("No annual statements are currently available for " + company.symbol + ".");
		String name = document.selectFirst("h1") == null ? company.name : document.selectFirst("h1").text();
		Map<String, Double> metrics = new HashMap<>();
		Element topRatios = document.selectFirst("#top-ratios");
		if (topRatios != null) {
			for (Element item : topRatios.select("li")) {
				String label = normalize(item.selectFirst("span.name") == null ? "" : item.selectFirst("span.name").text());
				String amount = item.selectFirst("span.number") == null ? "" : item.selectFirst("span.number").text();
				Double value = parseNumber(amount);
				if (value != null) metrics.put(label, value);
			}
		}
		return new FundamentalData(name, Instant.now().toString(), url,
				metrics.get("market cap"), metrics.get("stock p/e"), metrics.get("book value"),
				metrics.get("dividend yield"), metrics.get("roce"), metrics.get("roe"),
				metrics.get("face value"), annual);
	}

	private interface RowConsumer {
		void accept(String row, RowValue value);
	}

	private static final class RowValue {
		final AnnualFinancials target;
		final Double amount;
		RowValue(AnnualFinancials target, Double amount) { this.target = target; this.amount = amount; }
	}

	private static void readTable(Document document, String sectionId,
								  TreeMap<String, AnnualFinancials> periods,
								  RowConsumer consumer) {
		Element table = document.selectFirst("#" + sectionId + " table.data-table");
		if (table == null) return;
		Element header = table.selectFirst("thead tr");
		if (header == null) return;
		List<String> dates = new ArrayList<>();
		for (Element cell : header.select("th")) {
			String rawDate = cell.attr("data-date-key");
			Matcher matcher = DATE.matcher(cell.text().trim());
			if (rawDate.matches("20\\d{2}-\\d{2}-\\d{2}")) {
				String year = rawDate.substring(0, 4);
				String month = rawDate.substring(5, 7);
				if ("03".equals(month)) dates.add(year + "-" + month + "-" + rawDate.substring(8));
				else dates.add(null);
			} else if (matcher.matches()) {
				dates.add(null);
			} else {
				dates.add(null);
			}
		}
		for (Element row : table.select("tbody tr")) {
			Elements cells = row.select("td");
			if (cells.size() < 2) continue;
			String label = normalize(cells.get(0).text());
			if (label.isEmpty()) continue;
			for (int i = 1; i < cells.size() && i < dates.size(); i++) {
				String period = dates.get(i);
				if (period == null) continue;
				Double amount = parseNumber(cells.get(i).text());
				if (amount == null) continue;
				AnnualFinancials target = periods.computeIfAbsent(period, AnnualFinancials::new);
				consumer.accept(label, new RowValue(target, amount));
			}
		}
	}

	private static String normalize(String value) {
		return value.replace("+", " ").replace("%", "%")
				.replaceAll("\\s+", " ").trim().toLowerCase(Locale.ROOT);
	}

	private static Double parseNumber(String text) {
		if (text == null) return null;
		String value = text.trim().replace(",", "").replace("₹", "").replace("%", "").replace("Cr.", "").trim();
		if (value.isEmpty() || value.equals("—") || value.equals("-") || value.equals("NA")) return null;
		try {
			double number = Double.parseDouble(value);
			return Double.isFinite(number) ? number : null;
		} catch (NumberFormatException ignored) {
			return null;
		}
	}
}
