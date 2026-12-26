package com.aiva.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.database.sqlite.SQLiteException;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.text.ParseException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

public final class MainActivity extends Activity {
	private static final int REQUEST_IMPORT = 1;
	private static final int REQUEST_EXPORT = 2;
	private static final int BACKGROUND = Color.rgb(9, 17, 31);
	private static final int PANEL = Color.rgb(16, 28, 46);
	private static final int BORDER = Color.rgb(36, 52, 75);
	private static final int FOREGROUND = Color.rgb(230, 238, 251);
	private static final int MUTED = Color.rgb(146, 164, 188);
	private static final int CYAN = Color.rgb(86, 213, 232);
	private static final int GREEN = Color.rgb(99, 214, 165);
	private ResearchStore store;
	private Company company = Company.UNIVERSE[0];
	private List<PriceBar> bars = Collections.emptyList();
	private FundamentalData fundamentals;
	private TextView quoteView;
	private TextView quoteTimeView;
	private TextView sourceView;
	private TextView scoreView;
	private TextView coverageView;
	private TextView statusView;
	private TextView rowsView;
	private PriceChartView chart;
	private Spinner companySpinner;
	private Button fetchButton;
	private Button refreshFundamentalsButton;

	@Override protected void onCreate(Bundle savedInstanceState) {
		super.onCreate(savedInstanceState);
		getWindow().setStatusBarColor(BACKGROUND);
		getWindow().setNavigationBarColor(BACKGROUND);
		getWindow().getDecorView().setSystemUiVisibility(0);
		try {
			store = new ResearchStore(this);
			store.getWritableDatabase();
		} catch (SQLiteException error) {
			showFatal("On-device research database could not be opened: " + error.getMessage());
			return;
		}
		buildScreen();
		int selected = getPreferences(MODE_PRIVATE).getInt("selected_company", 0);
		companySpinner.setSelection(Math.max(0, Math.min(selected, Company.UNIVERSE.length - 1)));
	}

	private void buildScreen() {
		ScrollView scroll = new ScrollView(this);
		scroll.setFillViewport(true);
		scroll.setBackgroundColor(BACKGROUND);
		LinearLayout page = new LinearLayout(this);
		page.setOrientation(LinearLayout.VERTICAL);
		int side = dp(18);
		page.setPadding(side, dp(12), side, dp(30));
		scroll.addView(page);

		LinearLayout brandRow = new LinearLayout(this);
		brandRow.setGravity(Gravity.CENTER_VERTICAL);
		TextView logo = text("A", 22, Color.rgb(7, 19, 30), true);
		logo.setGravity(Gravity.CENTER);
		logo.setBackground(roundRect(CYAN, dp(12)));
		brandRow.addView(logo, new LinearLayout.LayoutParams(dp(42), dp(42)));
		LinearLayout brandText = new LinearLayout(this);
		brandText.setOrientation(LinearLayout.VERTICAL);
		brandText.setPadding(dp(11), 0, 0, 0);
		brandText.addView(text("AIVA", 17, FOREGROUND, true));
		brandText.addView(text("VALUE RESEARCH · ON THIS PHONE", 9, MUTED, true));
		brandRow.addView(brandText, new LinearLayout.LayoutParams(0, -2, 1));
		TextView localTag = text("OFFLINE READY", 9, GREEN, true);
		brandRow.addView(localTag);
		page.addView(brandRow);

		TextView headline = text("Research, wherever you are.", 27, FOREGROUND, true);
		headline.setPadding(0, dp(28), 0, dp(5));
		page.addView(headline);
		page.addView(text("Market history and technical indicators are stored on this phone. Internet refreshes use Yahoo Finance for prices and Screener.in for financial statements; no laptop or AIVA server is needed.", 14, MUTED, false));

		addSectionTitle(page, "COMPANY");
		companySpinner = new Spinner(this);
		ArrayAdapter<Company> adapter = new ArrayAdapter<Company>(this, 0, Company.UNIVERSE) {
			@Override public View getView(int position, View convertView, android.view.ViewGroup parent) {
				return companyLabel(position, false);
			}

			@Override public View getDropDownView(int position, View convertView, android.view.ViewGroup parent) {
				return companyLabel(position, true);
			}
		};
		companySpinner.setAdapter(adapter);
		companySpinner.setBackground(roundRect(PANEL, dp(10)));
		companySpinner.setPopupBackgroundDrawable(roundRect(PANEL, dp(10)));
		companySpinner.setPadding(dp(10), dp(4), dp(10), dp(4));
		page.addView(companySpinner, new LinearLayout.LayoutParams(-1, dp(50)));

		LinearLayout actionRow = new LinearLayout(this);
		actionRow.setOrientation(LinearLayout.HORIZONTAL);
		actionRow.setPadding(0, dp(10), 0, 0);
		fetchButton = button("Refresh market data", true);
		Button importButton = button("Import CSV", false);
		Button exportButton = button("Export CSV", false);
		actionRow.addView(fetchButton, weightedButton());
		actionRow.addView(importButton, weightedButton());
		actionRow.addView(exportButton, weightedButton());
		page.addView(actionRow);
		fetchButton.setOnClickListener(view -> fetchFromNse());
		importButton.setOnClickListener(view -> chooseCsv());
		exportButton.setOnClickListener(view -> exportCsv());

		addSectionTitle(page, "FINANCIAL RESEARCH");
		LinearLayout researchActions = new LinearLayout(this);
		researchActions.setOrientation(LinearLayout.HORIZONTAL);
		Button ratiosButton = button("Key ratios", false);
		Button principlesButton = button("Principle scores", false);
		Button statementsButton = button("Statements", false);
		researchActions.addView(ratiosButton, weightedButton());
		researchActions.addView(principlesButton, weightedButton());
		researchActions.addView(statementsButton, weightedButton());
		page.addView(researchActions);
		ratiosButton.setOnClickListener(view -> showKeyRatios());
		principlesButton.setOnClickListener(view -> showPrincipleScores());
		statementsButton.setOnClickListener(view -> showFinancialStatements());
		refreshFundamentalsButton = button("Refresh financial statements", false);
		LinearLayout.LayoutParams refreshParams = new LinearLayout.LayoutParams(-1, dp(46));
		refreshParams.topMargin = dp(7);
		page.addView(refreshFundamentalsButton, refreshParams);
		refreshFundamentalsButton.setOnClickListener(view -> refreshFundamentals());

		LinearLayout quoteCard = card(page);
		addSectionTitle(quoteCard, "LATEST MARKET QUOTE");
		quoteView = text("—", 30, FOREGROUND, true);
		quoteTimeView = text("No quote fetched yet", 12, MUTED, false);
		quoteCard.addView(quoteView);
		quoteCard.addView(quoteTimeView);

		addSectionTitle(page, "PRICE HISTORY");
		sourceView = text("No local history yet. Refresh market data or import OHLCV CSV.", 12, MUTED, false);
		page.addView(sourceView);
		chart = new PriceChartView(this);
		chart.setBackground(roundRect(PANEL, dp(14)));
		LinearLayout.LayoutParams chartParams = new LinearLayout.LayoutParams(-1, dp(190));
		chartParams.topMargin = dp(10);
		page.addView(chart, chartParams);
		rowsView = text("", 11, MUTED, false);
		rowsView.setPadding(0, dp(7), 0, 0);
		page.addView(rowsView);

		LinearLayout scoreCard = card(page);
		addSectionTitle(scoreCard, "MOMENTUM · PRICE EVIDENCE");
		scoreView = text("Not scoreable", 24, FOREGROUND, true);
		coverageView = text("Import or fetch daily OHLCV history to calculate price factors.", 12, MUTED, false);
		scoreCard.addView(scoreView);
		scoreCard.addView(coverageView);
		addSectionTitle(page, "TECHNICAL INDICATORS");
		LinearLayout grid = new LinearLayout(this);
		grid.setOrientation(LinearLayout.VERTICAL);
		page.addView(grid);

		LinearLayout rowOne = new LinearLayout(this);
		rowOne.addView(metricCard("SMA 50", "sma50"), weightedMetric());
		rowOne.addView(metricCard("SMA 200", "sma200"), weightedMetric());
		grid.addView(rowOne);
		LinearLayout rowTwo = new LinearLayout(this);
		rowTwo.addView(metricCard("RSI 14", "rsi14"), weightedMetric());
		rowTwo.addView(metricCard("MACD", "macd"), weightedMetric());
		grid.addView(rowTwo);
		LinearLayout rowThree = new LinearLayout(this);
		rowThree.addView(metricCard("ATR 14", "atr14"), weightedMetric());
		rowThree.addView(metricCard("VOLATILITY 60D", "volatility60"), weightedMetric());
		grid.addView(rowThree);
		LinearLayout rowFour = new LinearLayout(this);
		rowFour.addView(metricCard("52-WEEK RANGE", "range52"), weightedMetric());
		rowFour.addView(metricCard("DRAWDOWN", "drawdown"), weightedMetric());
		grid.addView(rowFour);
		LinearLayout rowFive = new LinearLayout(this);
		rowFive.addView(metricCard("VOLUME RATIO", "volumeRatio"), weightedMetric());
		rowFive.addView(metricCard("DATA AS OF", "asOf"), weightedMetric());
		grid.addView(rowFive);

		addSectionTitle(page, "RESEARCH COVERAGE");
		LinearLayout limitation = card(page);
		limitation.addView(text("Mobile capabilities and desktop-only features", 15, FOREGROUND, true));
		TextView limitationText = text("This standalone app supports Yahoo Finance quotes and daily history, Screener.in annual statements and key ratios, coverage-aware educational Value, Growth, Quality, GARP, Dividend/Income and Contrarian score views, on-device OHLCV storage, CSV import/export, price charts and technical indicators. Mobile scores use available provider data and are not full desktop parity. Tickertape OAuth/peers, announcements, MCP tools, custom date ranges and JSON summary export remain desktop-only. Your existing desktop app is unchanged.", 12, MUTED, false);
		limitationText.setPadding(0, dp(8), 0, 0);
		limitation.addView(limitationText);

		statusView = text("Educational research only. Not investment advice. Demo prices are never generated.", 11, MUTED, false);
		statusView.setPadding(0, dp(18), 0, dp(12));
		page.addView(statusView);

		setContentView(scroll);
		companySpinner.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
			@Override public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
				company = Company.UNIVERSE[position];
				getPreferences(MODE_PRIVATE).edit().putInt("selected_company", position).apply();
				loadCompany();
			}
			@Override public void onNothingSelected(AdapterView<?> parent) { }
		});
	}

	private final Map<String, TextView> metricValues = new HashMap<>();

	private View metricCard(String label, String key) {
		LinearLayout tile = new LinearLayout(this);
		tile.setOrientation(LinearLayout.VERTICAL);
		tile.setBackground(roundRect(PANEL, dp(11)));
		tile.setPadding(dp(12), dp(12), dp(8), dp(12));
		TextView title = text(label, 9, MUTED, true);
		TextView value = text("—", 15, FOREGROUND, true);
		value.setPadding(0, dp(7), 0, 0);
		tile.addView(title);
		tile.addView(value);
		metricValues.put(key, value);
		return tile;
	}

	private void loadCompany() {
		try {
			bars = store.loadBars(company.symbol);
			fundamentals = store.loadFundamentals(company.symbol);
			quoteView.setText(formatPrice(store.getQuote(company.symbol)));
			String quoteTime = store.getQuoteTime(company.symbol);
			quoteTimeView.setText(quoteTime == null ? "No saved quote" : "Market-data timestamp: " + quoteTime);
			String source = store.getSource(company.symbol);
			sourceView.setText(source == null ? "No local history yet. Refresh market data or import CSV." : "Source: " + source);
			renderAnalysis();
			statusView.setText(fundamentals == null
					? "Research data is saved on this phone. Use Refresh market data and Refresh financial statements to load real company data."
					: "Financial statements saved on this phone. Source and report date are shown in Key ratios.");
		} catch (RuntimeException | org.json.JSONException error) {
			showStatus("Could not load local research: " + error.getMessage());
		}
	}

	private void renderAnalysis() {
		chart.setBars(bars);
		rowsView.setText(bars.isEmpty() ? "" : bars.size() + " daily observations · " + bars.get(0).date + " to " + bars.get(bars.size() - 1).date);
		TechnicalAnalysis analysis = TechnicalAnalysis.calculate(bars);
		if (analysis == null) {
			scoreView.setText("Not scoreable");
			coverageView.setText("No price history is cached for " + company.symbol + ". Refresh market data or import OHLCV CSV.");
			setMetric("sma50", "—"); setMetric("sma200", "—"); setMetric("rsi14", "—");
			setMetric("macd", "—"); setMetric("atr14", "—"); setMetric("volatility60", "—");
			setMetric("range52", "—"); setMetric("drawdown", "—"); setMetric("volumeRatio", "—"); setMetric("asOf", "—");
			return;
		}
		scoreView.setText(analysis.score == null ? "Not scoreable" : String.format(Locale.US, "%.1f / 10", Math.max(1, Math.min(10, analysis.score / 10))));
		coverageView.setText(String.format(Locale.US, "Price-factor coverage %.0f%% · calculated from available daily indicators; low coverage is not a buy/sell signal.", analysis.coverage * 100));
		setMetric("sma50", formatNullable(analysis.sma50));
		setMetric("sma200", formatNullable(analysis.sma200));
		setMetric("rsi14", formatNullable(analysis.rsi14));
		setMetric("macd", formatNullable(analysis.macd));
		setMetric("atr14", formatNullable(analysis.atr14));
		setMetric("volatility60", analysis.volatility60Pct == null ? "—" : String.format(Locale.US, "%.1f%%", analysis.volatility60Pct));
		setMetric("range52", String.format(Locale.US, "₹%.2f – ₹%.2f", analysis.low52w, analysis.high52w));
		setMetric("drawdown", String.format(Locale.US, "%.1f%%", analysis.drawdownPct));
		setMetric("volumeRatio", formatNullable(analysis.volumeRatio));
		setMetric("asOf", analysis.asOf);
		if (!analysis.flags.isEmpty()) showStatus(analysis.flags.size() + " possible large daily price discontinuity/discontinuities detected. Review split/bonus adjusted data before relying on trend or drawdown.");
	}

	private void fetchFromNse() {
		fetchButton.setEnabled(false);
		fetchButton.setText("Fetching…");
		showStatus("Fetching real " + company.symbol + ".NS quote and up to five years of daily market history…");
		final String symbol = company.symbol;
		new Thread(() -> {
			MarketDataClient.Result result = MarketDataClient.fetch(symbol);
			runOnUiThread(() -> {
				fetchButton.setEnabled(true);
				fetchButton.setText("Refresh market data");
				try {
					if (result.quote != null) store.saveQuote(symbol, result.quote, result.quoteTime);
					if (!result.bars.isEmpty()) store.saveBars(symbol, result.bars, "Yahoo Finance · NSE listing " + symbol + ".NS", true);
					if (company.symbol.equals(symbol)) loadCompany();
					if (!result.errors.isEmpty()) {
						showStatus(String.join("\n", result.errors) + (result.bars.isEmpty() && result.quote == null ? "\nExisting on-device data was kept unchanged." : "\nSuccessfully received market data was saved on this phone."));
					} else {
						showStatus("Yahoo Finance returned " + result.bars.size() + " daily rows for NSE listing " + symbol + ".NS. Quote and history saved on this phone; quote may be delayed.");
					}
				} catch (RuntimeException error) {
					showStatus("Market data was received but could not be saved locally: " + error.getMessage());
				}
			});
		}, "aiva-market-data-refresh").start();
	}

	private void refreshFundamentals() {
		refreshFundamentalsButton.setEnabled(false);
		refreshFundamentalsButton.setText("Fetching statements…");
		String symbol = company.symbol;
		Company requestedCompany = company;
		showStatus("Loading annual financial statements and ratios for " + symbol + " from the public Screener company page…");
		new Thread(() -> {
			try {
				FundamentalData data = ScreenerClient.fetch(requestedCompany);
				runOnUiThread(() -> {
					refreshFundamentalsButton.setEnabled(true);
					refreshFundamentalsButton.setText("Refresh financial statements");
					try {
						store.saveFundamentals(symbol, data);
						if (company.symbol.equals(symbol)) fundamentals = data;
						showStatus("Loaded " + data.annual.size() + " annual financial periods for " + symbol
								+ ". Figures are provider-reported; unavailable inputs remain explicitly unavailable.");
					} catch (org.json.JSONException | RuntimeException error) {
						showStatus("Financial statements were fetched but could not be saved on this phone: " + error.getMessage());
					}
				});
			} catch (IOException | RuntimeException error) {
				runOnUiThread(() -> {
					refreshFundamentalsButton.setEnabled(true);
					refreshFundamentalsButton.setText("Refresh financial statements");
					showStatus("Financial statements unavailable: " + error.getMessage()
							+ ". Existing saved statements, if any, were kept.");
				});
			}
		}, "aiva-financial-statements").start();
	}

	private void showKeyRatios() {
		if (fundamentals == null) {
			showResearchPrompt("Key financial ratios", "No financial statements are saved for " + company.symbol
					+ " yet. Connect to the internet and tap Refresh financial statements. The app will keep the downloaded statements on this phone for offline use.");
			return;
		}
		LinearLayout content = new LinearLayout(this);
		content.setOrientation(LinearLayout.VERTICAL);
		content.setPadding(dp(18), dp(12), dp(18), dp(18));
		content.addView(text(fundamentals.companyName, 18, FOREGROUND, true));
		content.addView(text("Source: Screener public financial statements · refreshed " + fundamentals.fetchedAt
				+ " · latest annual period " + fundamentals.annual.get(fundamentals.annual.size() - 1).periodEnd
				+ " · figures as reported by provider", 11, MUTED, false));
		List<FundamentalAnalysis.Ratio> rows = FundamentalAnalysis.ratios(fundamentals, store.getQuote(company.symbol));
		for (FundamentalAnalysis.Ratio ratio : rows) {
			LinearLayout item = card(content);
			item.addView(text(ratio.name + "  ·  " + ratio.value, 14, FOREGROUND, true));
			item.addView(text(ratio.definition, 11, MUTED, false));
		}
		new AlertDialog.Builder(this).setTitle("Key financial ratios")
				.setView(dialogScroll(content)).setPositiveButton("Close", null).show();
	}

	private void showPrincipleScores() {
		if (fundamentals == null) {
			showResearchPrompt("Principle scores", "No financial statements are saved for " + company.symbol
					+ " yet. Refresh financial statements while online. Scores use only reported, supported factors; missing evidence is shown and never treated as zero.");
			return;
		}
		LinearLayout content = new LinearLayout(this);
		content.setOrientation(LinearLayout.VERTICAL);
		content.setPadding(dp(18), dp(12), dp(18), dp(18));
		content.addView(text("Evidence-based educational scores for " + company.symbol, 15, FOREGROUND, true));
		content.addView(text("Source: public Screener financial statements · refreshed " + fundamentals.fetchedAt
				+ ". Coverage is the share of the desktop profile weight supported by the loaded data.", 11, MUTED, false));
		TechnicalAnalysis technical = TechnicalAnalysis.calculate(bars);
		List<FundamentalAnalysis.Principle> scores = FundamentalAnalysis.principles(fundamentals,
				store.getQuote(company.symbol), technical, company.sector);
		for (FundamentalAnalysis.Principle principle : scores) {
			LinearLayout item = card(content);
			String rating = principle.score == null ? "Not scoreable" : String.format(Locale.US, "%.1f / 100", principle.score);
			item.addView(text(principle.name + "  ·  " + rating, 15, FOREGROUND, true));
			item.addView(text(String.format(Locale.US, "Coverage %.0f%%", principle.coverage), 11, CYAN, true));
			TextView detail = text(principle.details, 11, MUTED, false);
			detail.setPadding(0, dp(7), 0, 0);
			item.addView(detail);
		}
		content.addView(text("These heuristic evidence scores are not investment advice or buy/sell signals. The Android app does not yet include every desktop evidence source.", 11, MUTED, false));
		new AlertDialog.Builder(this).setTitle("Principle scores")
				.setView(dialogScroll(content)).setPositiveButton("Close", null).show();
	}

	private void showFinancialStatements() {
		if (fundamentals == null) {
			showResearchPrompt("Financial statements", "No statements are saved for " + company.symbol
					+ " yet. Tap Refresh financial statements while online.");
			return;
		}
		LinearLayout content = new LinearLayout(this);
		content.setOrientation(LinearLayout.VERTICAL);
		content.setPadding(dp(18), dp(12), dp(18), dp(18));
		content.addView(text("Annual statements · Rs crore unless noted", 13, MUTED, false));
		for (AnnualFinancials period : fundamentals.annual) {
			LinearLayout item = card(content);
			item.addView(text(period.periodEnd, 15, CYAN, true));
			item.addView(text("Sales: " + formatNullable(period.revenue)
					+ " crore\nNet profit: " + formatNullable(period.netProfit)
					+ " crore\nEPS: " + formatNullable(period.eps)
					+ "\nEquity capital: " + formatNullable(period.equityCapital)
					+ " crore\nReserves: " + formatNullable(period.reserves)
					+ " crore\nBorrowings: " + formatNullable(period.borrowings)
					+ " crore\nTotal assets: " + formatNullable(period.totalAssets)
					+ " crore\nOperating cash flow: " + formatNullable(period.operatingCashFlow)
					+ " crore\nFree cash flow: " + formatNullable(period.freeCashFlow) + " crore",
					11, FOREGROUND, false));
		}
		content.addView(text("Source: " + fundamentals.sourceUrl + "\nLast refreshed: " + fundamentals.fetchedAt, 10, MUTED, false));
		new AlertDialog.Builder(this).setTitle("Financial statements · " + company.symbol)
				.setView(dialogScroll(content)).setPositiveButton("Close", null).show();
	}

	private void showResearchPrompt(String title, String message) {
		new AlertDialog.Builder(this).setTitle(title).setMessage(message)
				.setPositiveButton("Refresh financial statements", (dialog, which) -> refreshFundamentals())
				.setNegativeButton("Close", null).show();
	}

	private ScrollView dialogScroll(View content) {
		ScrollView scroll = new ScrollView(this);
		scroll.setFillViewport(false);
		scroll.addView(content);
		return scroll;
	}

	private void chooseCsv() {
		Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
		intent.addCategory(Intent.CATEGORY_OPENABLE);
		intent.setType("text/*");
		intent.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"text/csv", "text/comma-separated-values", "application/vnd.ms-excel", "text/plain"});
		startActivityForResult(intent, REQUEST_IMPORT);
	}

	private void exportCsv() {
		if (bars.isEmpty()) {
			showStatus("There is no local history to export for " + company.symbol + ".");
			return;
		}
		Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
		intent.addCategory(Intent.CATEGORY_OPENABLE);
		intent.setType("text/csv");
		intent.putExtra(Intent.EXTRA_TITLE, company.symbol + "-aiva-history.csv");
		startActivityForResult(intent, REQUEST_EXPORT);
	}

	@Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
		super.onActivityResult(requestCode, resultCode, data);
		if (resultCode != RESULT_OK || data == null || data.getData() == null) return;
		Uri uri = data.getData();
		if (requestCode == REQUEST_IMPORT) importCsv(uri);
		else if (requestCode == REQUEST_EXPORT) writeCsv(uri);
	}

	private void importCsv(Uri uri) {
		try (InputStream stream = getContentResolver().openInputStream(uri)) {
			if (stream == null) throw new IOException("The selected file could not be opened.");
			List<PriceBar> imported = parseCsv(stream, company.symbol);
			if (imported.isEmpty()) throw new IOException("The CSV contains no valid OHLCV rows.");
			store.saveBars(company.symbol, imported, "User-imported CSV", true);
			loadCompany();
			showStatus("Imported " + imported.size() + " validated daily rows for " + company.symbol + ". Data is stored locally on this phone.");
		} catch (IOException | RuntimeException error) {
			showStatus("CSV import failed: " + error.getMessage());
		}
	}

	private void writeCsv(Uri uri) {
		try (OutputStream stream = getContentResolver().openOutputStream(uri);
			 BufferedWriter writer = new BufferedWriter(new OutputStreamWriter(stream, StandardCharsets.UTF_8))) {
			if (stream == null) throw new IOException("The destination could not be opened.");
			writer.write("Date,Open,High,Low,Close,Volume,Symbol\n");
			for (PriceBar bar : bars) {
				writer.write(String.format(Locale.US, "%s,%.8f,%.8f,%.8f,%.8f,%.2f,%s\n",
						bar.date, bar.open, bar.high, bar.low, bar.close, bar.volume, company.symbol));
			}
			writer.flush();
			showStatus("Exported " + bars.size() + " daily rows for " + company.symbol + ".");
		} catch (IOException | RuntimeException error) {
			showStatus("CSV export failed: " + error.getMessage());
		}
	}

	private static List<PriceBar> parseCsv(InputStream stream, String expectedSymbol) throws IOException {
		ArrayList<PriceBar> result = new ArrayList<>();
		try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
			String firstLine = reader.readLine();
			if (firstLine == null) throw new IOException("The selected CSV is empty.");
			List<String> headers = splitCsv(firstLine);
			Map<String, Integer> columns = new HashMap<>();
			for (int i = 0; i < headers.size(); i++) columns.put(headers.get(i).trim().replace("\uFEFF", "").toLowerCase(Locale.ROOT), i);
			String[] required = {"date", "open", "high", "low", "close", "volume"};
			for (String name : required) if (!columns.containsKey(name)) throw new IOException("CSV is missing required column: " + name);
			int lineNumber = 1;
			String line;
			while ((line = reader.readLine()) != null) {
				lineNumber++;
				if (line.trim().isEmpty()) continue;
				List<String> row = splitCsv(line);
				String rowSymbol = getColumn(row, columns.get("symbol"));
				if (rowSymbol != null && !rowSymbol.trim().isEmpty() && !expectedSymbol.equalsIgnoreCase(rowSymbol.trim()))
					throw new IOException("Row " + lineNumber + " belongs to " + rowSymbol + ", not the selected " + expectedSymbol + ".");
				try {
					String date = normalizeDate(requiredColumn(row, columns, "date"));
					double open = number(requiredColumn(row, columns, "open"));
					double high = number(requiredColumn(row, columns, "high"));
					double low = number(requiredColumn(row, columns, "low"));
					double close = number(requiredColumn(row, columns, "close"));
					double volume = number(requiredColumn(row, columns, "volume"));
					if (open <= 0 || high <= 0 || low <= 0 || close <= 0 || volume <= 0 || high < low)
						throw new IllegalArgumentException("prices/volume must be positive and High must be at least Low");
					result.add(new PriceBar(date, open, high, low, close, volume));
				} catch (RuntimeException error) {
					throw new IOException("Invalid CSV row " + lineNumber + ": " + error.getMessage(), error);
				}
				if (result.size() > 20000) throw new IOException("CSV exceeds the 20,000-row import limit.");
			}
		}
		result.sort((left, right) -> left.date.compareTo(right.date));
		ArrayList<PriceBar> unique = new ArrayList<>();
		for (PriceBar bar : result) {
			if (!unique.isEmpty() && unique.get(unique.size() - 1).date.equals(bar.date)) unique.set(unique.size() - 1, bar);
			else unique.add(bar);
		}
		return unique;
	}

	private static List<String> splitCsv(String line) throws IOException {
		ArrayList<String> fields = new ArrayList<>();
		StringBuilder field = new StringBuilder();
		boolean quoted = false;
		for (int i = 0; i < line.length(); i++) {
			char ch = line.charAt(i);
			if (ch == '"') {
				if (quoted && i + 1 < line.length() && line.charAt(i + 1) == '"') { field.append('"'); i++; }
				else quoted = !quoted;
			} else if (ch == ',' && !quoted) {
				fields.add(field.toString()); field.setLength(0);
			} else field.append(ch);
		}
		if (quoted) throw new IOException("CSV contains an unclosed quoted field.");
		fields.add(field.toString());
		return fields;
	}

	private static String requiredColumn(List<String> row, Map<String, Integer> columns, String name) {
		String value = getColumn(row, columns.get(name));
		if (value == null || value.trim().isEmpty()) throw new IllegalArgumentException("missing " + name);
		return value.trim();
	}

	private static String getColumn(List<String> row, Integer index) {
		return index == null || index < 0 || index >= row.size() ? null : row.get(index);
	}

	private static double number(String value) {
		double number = Double.parseDouble(value.replace(",", "").trim());
		if (!Double.isFinite(number)) throw new IllegalArgumentException("non-finite number");
		return number;
	}

	private static String normalizeDate(String value) {
		String trimmed = value.trim();
		if (trimmed.matches("\\d{4}-\\d{2}-\\d{2}")) return trimmed;
		String[] patterns = {"dd-MMM-yyyy", "dd-MM-yyyy", "MM/dd/yyyy", "yyyy/MM/dd"};
		for (String pattern : patterns) {
			SimpleDateFormat parser = new SimpleDateFormat(pattern, Locale.US);
			parser.setLenient(false);
			try {
				Date date = parser.parse(trimmed);
				if (date != null) return new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(date);
			} catch (ParseException ignored) { }
		}
		throw new IllegalArgumentException("unsupported date " + trimmed + "; use YYYY-MM-DD");
	}

	private void setMetric(String key, String value) {
		TextView target = metricValues.get(key);
		if (target != null) target.setText(value);
	}

	private void showStatus(String message) {
		statusView.setText(message);
		statusView.setTextColor(message.toLowerCase(Locale.ROOT).contains("failed")
				|| message.toLowerCase(Locale.ROOT).contains("unavailable")
				|| message.toLowerCase(Locale.ROOT).contains("could not")
				|| message.toLowerCase(Locale.ROOT).contains("http ")
				? Color.rgb(255, 127, 135) : MUTED);
	}

	private void showFatal(String message) {
		TextView fatal = text(message, 16, Color.rgb(255, 127, 135), false);
		fatal.setPadding(dp(24), dp(24), dp(24), dp(24));
		setContentView(fatal);
	}

	private String formatPrice(double price) {
		return Double.isFinite(price) && price > 0 ? String.format(Locale.US, "₹%,.2f", price) : "—";
	}

	private String formatNullable(Double value) {
		return value == null ? "—" : String.format(Locale.US, "%.2f", value);
	}

	private LinearLayout card(LinearLayout parent) {
		LinearLayout card = new LinearLayout(this);
		card.setOrientation(LinearLayout.VERTICAL);
		card.setBackground(roundRect(PANEL, dp(14)));
		card.setPadding(dp(15), dp(14), dp(15), dp(14));
		LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
		params.topMargin = dp(12);
		parent.addView(card, params);
		return card;
	}

	private void addSectionTitle(LinearLayout parent, String title) {
		TextView heading = text(title, 11, CYAN, true);
		heading.setPadding(0, dp(19), 0, dp(9));
		parent.addView(heading);
	}

	private TextView companyLabel(int position, boolean dropdown) {
		TextView label = text(Company.UNIVERSE[position].toString(), 15, FOREGROUND, false);
		label.setGravity(Gravity.CENTER_VERTICAL);
		label.setSingleLine(true);
		label.setEllipsize(android.text.TextUtils.TruncateAt.END);
		label.setPadding(dp(12), dp(8), dp(12), dp(8));
		if (dropdown) {
			label.setBackgroundColor(PANEL);
			label.setMinHeight(dp(48));
		}
		return label;
	}

	private TextView text(String value, int sizeSp, int color, boolean bold) {
		TextView text = new TextView(this);
		text.setText(value);
		text.setTextSize(sizeSp);
		text.setTextColor(color);
		if (bold) text.setTypeface(android.graphics.Typeface.DEFAULT, android.graphics.Typeface.BOLD);
		text.setLineSpacing(dp(2), 1.0f);
		return text;
	}

	private Button button(String label, boolean primary) {
		Button button = new Button(this);
		button.setText(label);
		button.setTextSize(11);
		button.setAllCaps(false);
		button.setTypeface(android.graphics.Typeface.DEFAULT, android.graphics.Typeface.BOLD);
		button.setTextColor(primary ? Color.rgb(7, 19, 30) : FOREGROUND);
		button.setBackground(roundRect(primary ? CYAN : PANEL, dp(10)));
		button.setMinHeight(dp(44));
		button.setPadding(dp(5), 0, dp(5), 0);
		return button;
	}

	private LinearLayout.LayoutParams weightedButton() {
		LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, dp(46), 1);
		params.setMargins(dp(2), 0, dp(2), 0);
		return params;
	}

	private LinearLayout.LayoutParams weightedMetric() {
		LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, dp(76), 1);
		params.setMargins(dp(3), dp(4), dp(3), dp(4));
		return params;
	}

	private android.graphics.drawable.GradientDrawable roundRect(int color, int radius) {
		android.graphics.drawable.GradientDrawable shape = new android.graphics.drawable.GradientDrawable();
		shape.setColor(color);
		shape.setCornerRadius(radius);
		if (color == PANEL) shape.setStroke(dp(1), BORDER);
		return shape;
	}

	private int dp(int value) {
		return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
	}
}
