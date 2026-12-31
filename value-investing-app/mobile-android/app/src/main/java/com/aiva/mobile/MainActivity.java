package com.aiva.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.database.sqlite.SQLiteException;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.pdf.PdfDocument;
import android.widget.EditText;
import android.text.InputFilter;
import android.text.InputType;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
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
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.net.URLEncoder;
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
	private static final int REQUEST_PDF = 3;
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

		LinearLayout accountActions = new LinearLayout(this);
		accountActions.setOrientation(LinearLayout.HORIZONTAL);
		accountActions.setPadding(0, dp(7), 0, 0);
		Button watchlistButton = button("Watchlist (5)", false);
		Button alertButton = button("Stock alert", false);
		Button portfolioButton = button("Portfolio", false);
		Button pdfButton = button("Export PDF", false);
		accountActions.addView(watchlistButton, weightedButton());
		accountActions.addView(alertButton, weightedButton());
		accountActions.addView(portfolioButton, weightedButton());
		accountActions.addView(pdfButton, weightedButton());
		page.addView(accountActions);
		watchlistButton.setOnClickListener(view -> manageWatchlist());
		alertButton.setOnClickListener(view -> manageStockAlert());
		portfolioButton.setOnClickListener(view -> managePortfolio());
		pdfButton.setOnClickListener(view -> choosePdfExport());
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
		Button aiChatButton = button("AI research chat", false);
		LinearLayout.LayoutParams aiChatParams = new LinearLayout.LayoutParams(-1, dp(46));
		aiChatParams.topMargin = dp(7);
		page.addView(aiChatButton, aiChatParams);
		aiChatButton.setOnClickListener(view -> chooseAiProvider());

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
		TextView limitationText = text("This standalone app supports market quotes and history, financial statements and ratios, educational score views, CSV import/export, charts, a searchable five-stock watchlist, per-stock price alerts, portfolios, PDF exports and optional Gemini/Ollama research chat. Mobile scores use available provider data and are not full desktop parity. Tickertape OAuth/peers, announcements, MCP tools, custom date ranges and JSON summary export remain desktop-only.", 12, MUTED, false);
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
		evaluateStockAlerts();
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

	private void chooseAiProvider() {
		String[] providers = {"Google Gemini · free tier may be available", "Ollama · local model"};
		new AlertDialog.Builder(this).setTitle("AI research provider")
				.setItems(providers, (dialog, which) -> {
					if (which == 0) configureGeminiChat();
					else configureOllamaChat();
				}).show();
	}

	private void configureGeminiChat() {
		LinearLayout content = new LinearLayout(this);
		content.setOrientation(LinearLayout.VERTICAL);
		content.setPadding(dp(18), dp(12), dp(18), dp(8));
		EditText apiKey = new EditText(this);
		apiKey.setHint("Gemini API key (not saved)");
		apiKey.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
		EditText model = new EditText(this);
		model.setHint("Model"); model.setText("gemini-2.0-flash");
		content.addView(apiKey); content.addView(model);
		new AlertDialog.Builder(this).setTitle("Connect to Gemini")
				.setMessage("Gemini is a remote provider. Free-tier availability and usage limits depend on Google's current terms.")
				.setView(content)
				.setPositiveButton("Continue", (dialog, which) -> {
					String key = apiKey.getText().toString().trim();
					String modelName = model.getText().toString().trim();
					if (key.isEmpty() || modelName.isEmpty()) {
						showStatus("Gemini API key and model are required."); return;
					}
				new AlertDialog.Builder(this).setTitle("Research data sharing")
						.setMessage("Your question and selected company's cached ratios, statements, quote and recent price rows will be sent to Google Gemini. The provider may process/store the request. Continue?")
						.setPositiveButton("Send to Gemini", (consent, accepted) -> openAiChat("gemini", key, "https://generativelanguage.googleapis.com/v1beta", modelName))
						.setNegativeButton("Cancel", null).show();
				}).setNegativeButton("Cancel", null).show();
	}

	private void configureOllamaChat() {
		LinearLayout content = new LinearLayout(this);
		content.setOrientation(LinearLayout.VERTICAL);
		content.setPadding(dp(18), dp(12), dp(18), dp(8));
		EditText endpoint = new EditText(this);
		endpoint.setHint("Ollama URL (use HTTPS if remote)"); endpoint.setText("http://localhost:11434/api/chat");
		EditText model = new EditText(this);
		model.setHint("Installed model name"); model.setText("llama3.2");
		content.addView(endpoint); content.addView(model);
		new AlertDialog.Builder(this).setTitle("Connect to Ollama")
				.setMessage("Ollama must be running with the selected model installed. If you see model not found, run `ollama pull llama3.2` on the Ollama host. Android blocks unencrypted HTTP except localhost; use HTTPS for remote endpoints.")
				.setView(content)
				.setPositiveButton("Continue", (dialog, which) -> {
					String url = endpoint.getText().toString().trim();
					String modelName = model.getText().toString().trim();
					if (url.isEmpty() || modelName.isEmpty()) { showStatus("Ollama endpoint and model are required."); return; }
					if (!isAllowedOllamaEndpoint(url)) {
						showStatus("Use HTTPS for remote Ollama endpoints; unencrypted HTTP is allowed only for localhost.");
						return;
					}
					new AlertDialog.Builder(this).setTitle("Confirm Ollama endpoint")
						.setMessage("AIVA will send selected-company research to " + url + ". Confirm this is your own trusted Ollama service; AIVA cannot verify where a custom server forwards data.")
						.setPositiveButton("Continue", (consent, accepted) -> openAiChat("ollama", "", url, modelName))
						.setNegativeButton("Cancel", null).show();
				}).setNegativeButton("Cancel", null).show();
	}

	private void openAiChat(String provider, String apiKey, String endpoint, String model) {
		LinearLayout content = new LinearLayout(this);
		content.setOrientation(LinearLayout.VERTICAL);
		content.setPadding(dp(16), dp(8), dp(16), dp(8));
		TextView transcript = text("Research chat · " + company.symbol + "\nAI responses may be incorrect; verify figures against sources.\n", 12, FOREGROUND, false);
		ScrollView transcriptScroll = new ScrollView(this); transcriptScroll.addView(transcript);
		content.addView(transcriptScroll, new LinearLayout.LayoutParams(-1, dp(340)));
		EditText question = new EditText(this); question.setHint("Ask about this company's cached research");
		content.addView(question);
		AlertDialog chatDialog = new AlertDialog.Builder(this).setTitle("AI research chat")
				.setView(content).setNegativeButton("Close", null).create();
		chatDialog.setButton(AlertDialog.BUTTON_POSITIVE, "Send", (dialog, which) -> { });
		ArrayList<JSONObject> conversation = new ArrayList<>();
		chatDialog.setOnShowListener(event -> chatDialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(view -> {
			String prompt = question.getText().toString().trim();
			if (prompt.isEmpty()) return;
			question.setText("");
			transcript.append("\nYou: " + prompt + "\nThinking…\n");
			String context = buildAiResearchContext();
			Button send = chatDialog.getButton(AlertDialog.BUTTON_POSITIVE);
			send.setEnabled(false);
			new Thread(() -> {
				try {
					String answer = requestAiAnswer(provider, apiKey, endpoint, model, context, prompt, conversation);
					runOnUiThread(() -> {
						transcript.append("AI: " + answer + "\n");
						send.setEnabled(true);
					});
				} catch (IOException | JSONException error) {
					runOnUiThread(() -> {
						transcript.append("AI request failed: " + error.getMessage() + "\n");
						send.setEnabled(true);
					});
				}
			}, "aiva-ai-chat").start();
		}));
		chatDialog.show();
		chatDialog.getButton(AlertDialog.BUTTON_POSITIVE).setTextColor(CYAN);
	}

	private String buildAiResearchContext() {
		StringBuilder context = new StringBuilder();
		context.append("Company: ").append(company.symbol).append(" — ").append(company.name).append("\n");
		context.append("Latest saved quote: ").append(formatPrice(store.getQuote(company.symbol))).append("\n");
		if (fundamentals != null) {
			context.append("Source: Screener company statements refreshed ").append(fundamentals.fetchedAt).append("\n");
			for (FundamentalAnalysis.Ratio ratio : FundamentalAnalysis.ratios(fundamentals, store.getQuote(company.symbol)))
				context.append(ratio.name).append(": ").append(ratio.value).append(" — ").append(ratio.definition).append("\n");
		} else context.append("Financial statements are not cached.\n");
		context.append("Recent daily OHLCV rows (CSV): Date,Open,High,Low,Close,Volume\n");
		int start = Math.max(0, bars.size() - 10);
		for (int i = start; i < bars.size(); i++) {
			PriceBar bar = bars.get(i);
			context.append(String.format(Locale.US, "%s,%.4f,%.4f,%.4f,%.4f,%.2f\n", bar.date, bar.open, bar.high, bar.low, bar.close, bar.volume));
		}
		return context.toString();
	}

	private boolean isAllowedOllamaEndpoint(String endpoint) {
		try {
			URI uri = URI.create(endpoint);
			String scheme = uri.getScheme();
			String host = uri.getHost();
			return uri.getUserInfo() == null && host != null && (
					"https".equalsIgnoreCase(scheme)
						|| ("http".equalsIgnoreCase(scheme) && (
							"localhost".equalsIgnoreCase(host)
							|| "127.0.0.1".equals(host)
							|| "::1".equals(host)
							|| "[::1]".equals(host)
						))
			);
		} catch (IllegalArgumentException error) {
			return false;
		}
	}

	private String requestAiAnswer(String provider, String apiKey, String endpoint, String model, String context, String question, List<JSONObject> conversation) throws IOException, JSONException {
		if ("ollama".equals(provider) && !isAllowedOllamaEndpoint(endpoint))
			throw new IOException("Ollama requires HTTPS unless it is running on localhost.");
		HttpURLConnection connection = null;
		try {
			String requestUrl = endpoint;
			JSONObject request = new JSONObject();
			String system = "You are an educational stock research assistant. Use only supplied research context, disclose missing data, and do not give personalized investment advice or buy/sell instructions.\n\nResearch context:\n" + context;
			if ("gemini".equals(provider)) {
				requestUrl += "/models/" + URLEncoder.encode(model, "UTF-8") + ":generateContent";
				request.put("system_instruction", new JSONObject().put("parts", new JSONArray().put(new JSONObject().put("text", system))));
				JSONArray contents = new JSONArray();
				for (JSONObject message : conversation) {
					String role = "assistant".equals(message.getString("role")) ? "model" : "user";
					contents.put(new JSONObject().put("role", role).put("parts", new JSONArray().put(new JSONObject().put("text", message.getString("content")))));
				}
				contents.put(new JSONObject().put("role", "user").put("parts", new JSONArray().put(new JSONObject().put("text", question))));
				request.put("contents", contents);
			} else {
				JSONArray messages = new JSONArray();
				messages.put(new JSONObject().put("role", "system").put("content", system));
				for (JSONObject message : conversation) messages.put(message);
				messages.put(new JSONObject().put("role", "user").put("content", question));
				request.put("model", model).put("stream", false).put("messages", messages);
			}
			connection = (HttpURLConnection) new URL(requestUrl).openConnection();
			connection.setRequestMethod("POST"); connection.setConnectTimeout(10000); connection.setReadTimeout(90000);
			connection.setDoOutput(true); connection.setRequestProperty("Content-Type", "application/json");
			if ("gemini".equals(provider)) connection.setRequestProperty("x-goog-api-key", apiKey);
			try (OutputStream output = connection.getOutputStream()) { output.write(request.toString().getBytes(StandardCharsets.UTF_8)); }
			int status = connection.getResponseCode();
			InputStream responseStream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
			if (responseStream == null) throw new IOException("AI provider returned HTTP " + status + " without response content.");
			StringBuilder body = new StringBuilder();
			try (BufferedReader reader = new BufferedReader(new InputStreamReader(responseStream, StandardCharsets.UTF_8))) { String line; while ((line = reader.readLine()) != null) body.append(line); }
			if (status == 403 && "gemini".equals(provider))
				throw new IOException("Gemini denied this request (HTTP 403). Check that the API key is active, Gemini API access is enabled for its Google project, and the key's API restrictions allow it.");
			if (status == 404 && "ollama".equals(provider)) {
				String ollamaError = "";
				try { ollamaError = new JSONObject(body.toString()).optString("error", ""); }
				catch (JSONException ignored) { }
				if (ollamaError.toLowerCase(Locale.ROOT).contains("model"))
					throw new IOException("Ollama model not found. On the device running Ollama, run `ollama pull " + model + "`, then retry using the exact installed model name from `ollama list`. " + ollamaError);
				throw new IOException("Ollama returned HTTP 404. Confirm it is running and the URL ends in /api/chat; if so, install the selected model with `ollama pull " + model + "`. " + ollamaError);
			}
			if (status >= 400) throw new IOException("AI provider returned HTTP " + status + ". Check the provider key, model, access, and quota.");
			JSONObject result = new JSONObject(body.toString());
			String answer;
			if ("gemini".equals(provider)) answer = result.getJSONArray("candidates").getJSONObject(0).getJSONObject("content").getJSONArray("parts").getJSONObject(0).getString("text");
			else answer = result.getJSONObject("message").getString("content");
			conversation.add(new JSONObject().put("role", "user").put("content", question));
			conversation.add(new JSONObject().put("role", "assistant").put("content", answer));
			return answer;
		} finally { if (connection != null) connection.disconnect(); }
	}

	private void setNumericInput(EditText input) {
		input.setInputType(InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);
		input.setKeyListener(android.text.method.DigitsKeyListener.getInstance("0123456789."));
		input.setFilters(new InputFilter[]{(source, start, end, dest, dstart, dend) -> {
			String candidate = dest.toString().substring(0, dstart) + source.subSequence(start, end) + dest.toString().substring(dend);
			return candidate.matches("[0-9]*(\\.[0-9]*)?") ? null : "";
		}});
	}

	private void manageWatchlist() {
		List<String> current = store.loadWatchlist();
		java.util.Set<String> selected = new java.util.LinkedHashSet<>(current);
		LinearLayout content = new LinearLayout(this);
		content.setOrientation(LinearLayout.VERTICAL);
		content.setPadding(dp(12), dp(8), dp(12), dp(8));
		EditText search = new EditText(this);
		search.setSingleLine(true);
		search.setHint("Type company name or NSE symbol");
		content.addView(search);
		ScrollView listScroll = new ScrollView(this);
		LinearLayout rows = new LinearLayout(this);
		rows.setOrientation(LinearLayout.VERTICAL);
		java.util.Map<Company, CheckBox> boxes = new java.util.LinkedHashMap<>();
		for (Company stock : Company.UNIVERSE) {
			CheckBox box = new CheckBox(this);
			box.setText(stock.name + " · " + stock.symbol);
			box.setTextColor(FOREGROUND);
			box.setButtonTintList(android.content.res.ColorStateList.valueOf(CYAN));
			box.setChecked(selected.contains(stock.symbol));
			box.setOnCheckedChangeListener((button, checked) -> {
				if (checked) {
					if (selected.size() >= 5) {
						button.setChecked(false);
						Toast.makeText(this, "A watchlist can contain at most 5 stocks.", Toast.LENGTH_SHORT).show();
						return;
					}
					selected.add(stock.symbol);
				} else selected.remove(stock.symbol);
			});
			boxes.put(stock, box);
			rows.addView(box);
		}
		listScroll.addView(rows);
		content.addView(listScroll, new LinearLayout.LayoutParams(-1, dp(360)));
		search.addTextChangedListener(new android.text.TextWatcher() {
			@Override public void beforeTextChanged(CharSequence value, int start, int count, int after) { }
			@Override public void onTextChanged(CharSequence value, int start, int before, int count) {
				String query = value.toString().trim().toLowerCase(Locale.ROOT);
				for (Map.Entry<Company, CheckBox> entry : boxes.entrySet()) {
					Company stock = entry.getKey();
					entry.getValue().setVisibility((stock.name.toLowerCase(Locale.ROOT).contains(query)
							|| stock.symbol.toLowerCase(Locale.ROOT).contains(query)) ? View.VISIBLE : View.GONE);
				}
			}
			@Override public void afterTextChanged(android.text.Editable value) { }
		});
		new AlertDialog.Builder(this).setTitle("Stocks watchlist · maximum 5")
				.setView(content)
				.setPositiveButton("Save", (dialog, which) -> {
					store.setWatchlist(new ArrayList<>(selected));
					showStatus("Watchlist saved: " + (selected.isEmpty() ? "none" : String.join(", ", selected)));
				})
				.setNegativeButton("Cancel", null).show();
	}

	private void manageStockAlert() {
		LinearLayout content = new LinearLayout(this);
		content.setOrientation(LinearLayout.VERTICAL);
		content.setPadding(dp(18), dp(12), dp(18), dp(12));
		Spinner stockPicker = new Spinner(this);
		ArrayAdapter<Company> stockAdapter = new ArrayAdapter<Company>(this, android.R.layout.simple_spinner_dropdown_item, Company.UNIVERSE);
		stockPicker.setAdapter(stockAdapter);
		int stockPosition = 0;
		for (int i = 0; i < Company.UNIVERSE.length; i++) if (Company.UNIVERSE[i].symbol.equals(company.symbol)) stockPosition = i;
		stockPicker.setSelection(stockPosition);
		Spinner direction = new Spinner(this);
		direction.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, new String[]{"Above", "Below"}));
		EditText threshold = new EditText(this);
		threshold.setHint("Target price in INR (numbers only)");
		setNumericInput(threshold);
		content.addView(text("Choose stock:", 14, FOREGROUND, true));
		content.addView(stockPicker);
		content.addView(direction);
		content.addView(threshold);
		new AlertDialog.Builder(this).setTitle("Stock-level alert")
				.setView(content)
				.setPositiveButton("Create", (dialog, which) -> {
					try {
						double target = Double.parseDouble(threshold.getText().toString().trim());
						if (target <= 0) throw new NumberFormatException();
						String rule = direction.getSelectedItem().toString().toLowerCase(Locale.ROOT);
						Company targetCompany = (Company) stockPicker.getSelectedItem();
						store.saveAlert(targetCompany.symbol, rule, target);
						showStatus(targetCompany.symbol + " alert created: notify when price is " + rule + " ₹" + String.format(Locale.US, "%,.2f", target));
					} catch (NumberFormatException error) {
						Toast.makeText(this, "Enter a valid positive target price.", Toast.LENGTH_SHORT).show();
					}
				})
				.setNegativeButton("Cancel", null).show();
	}

	private void evaluateStockAlerts() {
		double price = store.getQuote(company.symbol);
		if (!Double.isFinite(price) && !bars.isEmpty()) price = bars.get(bars.size() - 1).close;
		if (!Double.isFinite(price)) return;
		for (ResearchStore.StockAlert alert : store.loadAlerts(company.symbol)) {
			boolean triggered = "above".equals(alert.direction) ? price >= alert.threshold : price <= alert.threshold;
			if (triggered && alert.lastTriggeredAt == null) {
				showStatus(alert.symbol + " alert: ₹" + String.format(Locale.US, "%,.2f", price)
						+ " is " + alert.direction + " target ₹" + String.format(Locale.US, "%,.2f", alert.threshold));
				store.triggerAlert(alert.id);
			}
		}
	}

	private void managePortfolio() {
		List<String> portfolioNames = store.loadPortfolioNames();
		ArrayList<String> choices = new ArrayList<>(portfolioNames);
		choices.add("Create new portfolio");
		String[] items = choices.toArray(new String[0]);
		new AlertDialog.Builder(this).setTitle("Portfolio tracking")
				.setItems(items, (dialog, which) -> {
					String name = items[which];
					if ("Create new portfolio".equals(name)) {
						EditText nameInput = new EditText(this);
						nameInput.setHint("Portfolio name");
						new AlertDialog.Builder(this).setTitle("New portfolio").setView(nameInput)
								.setPositiveButton("Create", (nameDialog, nameWhich) -> {
									String portfolioName = nameInput.getText().toString().trim();
									if (!portfolioName.isEmpty()) addHoldingToPortfolio(portfolioName);
								}).setNegativeButton("Cancel", null).show();
					} else {
						addHoldingToPortfolio(name);
					}
				}).show();
	}

	private void addHoldingToPortfolio(String portfolioName) {
		long portfolioId = store.createPortfolio(portfolioName);
		String[] symbols = new String[Company.UNIVERSE.length];
		for (int i = 0; i < Company.UNIVERSE.length; i++) symbols[i] = Company.UNIVERSE[i].symbol;
		new AlertDialog.Builder(this).setTitle("Add holding · " + portfolioName)
				.setItems(symbols, (symbolDialog, which) -> {
					String symbol = symbols[which];
					LinearLayout content = new LinearLayout(this);
					content.setOrientation(LinearLayout.VERTICAL);
					content.setPadding(dp(18), dp(12), dp(18), dp(12));
					EditText quantity = new EditText(this); quantity.setHint("Quantity (numbers only)"); setNumericInput(quantity);
					EditText averageCost = new EditText(this); averageCost.setHint("Average purchase price (numbers only)"); setNumericInput(averageCost);
					content.addView(quantity); content.addView(averageCost);
					new AlertDialog.Builder(this).setTitle(symbol).setView(content)
							.setPositiveButton("Save", (holdingDialog, holdingWhich) -> {
								try {
									double qty = Double.parseDouble(quantity.getText().toString().trim());
									double cost = Double.parseDouble(averageCost.getText().toString().trim());
									if (qty <= 0 || cost < 0) throw new NumberFormatException();
									store.saveHolding(portfolioId, symbol, qty, cost);
									showPortfolioSummary(portfolioName, portfolioId);
								} catch (NumberFormatException error) {
									Toast.makeText(this, "Quantity must be positive and cost cannot be negative.", Toast.LENGTH_SHORT).show();
								}
							}).setNegativeButton("Cancel", null).show();
				}).show();
	}

	private void showPortfolioSummary(String portfolioName, long portfolioId) {
		StringBuilder summary = new StringBuilder();
		double totalCost = 0;
		double totalValue = 0;
		for (ResearchStore.Holding holding : store.loadHoldings(portfolioId)) {
			double price = store.getQuote(holding.symbol);
			if (!Double.isFinite(price)) {
				List<PriceBar> savedBars = store.loadBars(holding.symbol);
				price = savedBars.isEmpty() ? Double.NaN : savedBars.get(savedBars.size() - 1).close;
			}
			double cost = holding.quantity * holding.averageCost;
			double value = Double.isFinite(price) ? holding.quantity * price : Double.NaN;
			totalCost += cost;
			if (Double.isFinite(value)) totalValue += value;
			summary.append(holding.symbol).append(": ").append(String.format(Locale.US, "%.4f", holding.quantity)).append(" units · cost ₹")
					.append(String.format(Locale.US, "%,.2f", cost)).append(" · market ")
					.append(Double.isFinite(value) ? "₹" + String.format(Locale.US, "%,.2f", value) : "unavailable").append("\n");
		}
		if (totalValue > 0) summary.append("\nPortfolio P/L: ₹").append(String.format(Locale.US, "%,.2f", totalValue - totalCost));
		new AlertDialog.Builder(this).setTitle("Portfolio · " + portfolioName)
				.setMessage(summary.length() == 0 ? "No holdings saved yet." : summary.toString())
				.setPositiveButton("Close", null).show();
	}

	private void choosePdfExport() {
		Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
		intent.addCategory(Intent.CATEGORY_OPENABLE);
		intent.setType("application/pdf");
		intent.putExtra(Intent.EXTRA_TITLE, company.symbol + "-aiva-research.pdf");
		startActivityForResult(intent, REQUEST_PDF);
	}

	private void writePdf(Uri uri) {
		PdfDocument pdf = new PdfDocument();
		Paint paint = new Paint();
		paint.setAntiAlias(true);
		paint.setTextSize(12);
		PdfDocument.PageInfo pageInfo = new PdfDocument.PageInfo.Builder(595, 842, 1).create();
		PdfDocument.Page page = pdf.startPage(pageInfo);
		android.graphics.Canvas canvas = page.getCanvas();
		int y = 45;
		paint.setTextSize(18); canvas.drawText("AIVA Research Report", 40, y, paint); y += 30;
		paint.setTextSize(13); canvas.drawText(company.symbol + " · " + company.name, 40, y, paint); y += 24;
		paint.setTextSize(11);
		double quote = store.getQuote(company.symbol);
		canvas.drawText("Latest saved quote: " + (Double.isFinite(quote) ? "₹" + String.format(Locale.US, "%,.2f", quote) : "Unavailable"), 40, y, paint); y += 18;
		canvas.drawText("Sector: " + company.sector, 40, y, paint); y += 24;
		canvas.drawText("Watchlist: " + String.join(", ", store.loadWatchlist()), 40, y, paint); y += 24;
		canvas.drawText("Technical indicators", 40, y, paint); y += 18;
		for (String key : new String[]{"sma50","sma200","rsi14","macd","atr14","volatility60","range52","drawdown","volumeRatio","asOf"}) {
			TextView value = metricValues.get(key);
			if (value != null) {
				canvas.drawText(key + ": " + value.getText().toString(), 40, y, paint);
				y += 17;
			}
		}
		y += 8;
		canvas.drawText("Fundamentals: " + (fundamentals == null ? "Not downloaded" : "Saved annual statements available"), 40, y, paint); y += 24;
		canvas.drawText("Portfolios", 40, y, paint); y += 18;
		for (String portfolioName : store.loadPortfolioNames()) {
			long portfolioId = store.getPortfolioId(portfolioName);
			String holdings = "No holdings";
			List<ResearchStore.Holding> portfolioHoldings = store.loadHoldings(portfolioId);
			if (!portfolioHoldings.isEmpty()) {
				ArrayList<String> parts = new ArrayList<>();
				for (ResearchStore.Holding holding : portfolioHoldings) parts.add(holding.symbol + " " + String.format(Locale.US, "%.4f", holding.quantity));
				holdings = String.join(", ", parts);
			}
			canvas.drawText(portfolioName + ": " + holdings, 40, y, paint); y += 17;
		}
		y += 12;
		canvas.drawText("Educational research only. Not investment advice.", 40, y, paint);
		pdf.finishPage(page);
		try (OutputStream stream = getContentResolver().openOutputStream(uri)) {
			if (stream == null) throw new IOException("The PDF destination could not be opened.");
			pdf.writeTo(stream);
			showStatus("Research PDF exported for " + company.symbol + ".");
		} catch (IOException | RuntimeException error) {
			showStatus("PDF export failed: " + error.getMessage());
		} finally {
			pdf.close();
		}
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
		else if (requestCode == REQUEST_PDF) writePdf(uri);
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
