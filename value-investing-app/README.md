# AIVA - AI for Value Investing

AIVA is an educational, offline-capable value-research desktop application. It
is a Python 3.11+ PySide6 application. Docker runs the desktop in a virtual
display and provides a local noVNC viewer at
`http://localhost:6080/vnc.html?autoconnect=1&resize=scale`. No public service
or application backend is used. Research scores are deterministic and explainable.
The optional desktop AI research chat supports Google Gemini, local Ollama, and
OpenAI-compatible providers. Remote providers require explicit data-sharing consent;
API keys and chat transcripts are not saved by AIVA.

## Run in Docker

From this directory:

```sh
docker compose up --build -d
```

Open the noVNC URL above. Stop the app with:

```sh
docker compose down
```

The app opens maximized. Use its title bar to minimize, restore, or resize the
window; use the noVNC control bar's Fullscreen button to expand the viewer.

The SQLite cache and optional MCP configuration persist in `./data/`.

## Standalone Android app (personal installation)

A native Android client is in `mobile-android/`. After installation it runs
without a laptop; its SQLite research cache stays on the phone. Internet is
needed to refresh market data and financial statements. It includes Yahoo Finance
NSE-symbol quotes and up to five years of daily price history, Screener-reported
annual financial statements and top ratios, `Key ratios`, `Principle scores`,
and `Statements` views, CSV import/export, price chart, technical indicators,
and the explainable price-only Momentum score. The Android app also supports a
searchable watchlist of up to five stocks, per-stock price alerts, portfolio
holdings, PDF research exports, and opt-in Gemini/Ollama research chat. Cached/imported
data and analysis remain available offline; provider refresh failures are shown
and do not replace the last cached data. Scores are educational, based on the inputs available in
the mobile data sources, and are not full desktop parity. Desktop-only OAuth,
MCP integrations, Tickertape peers, announcements, custom date ranges, and JSON
summary export remain unavailable in the Android app. APKs cannot be installed
on iPhones; a standalone iOS app is not included.

Build a personal-install APK on Windows with Android Studio's installed Android
SDK and Java runtime:

```powershell
cd C:\Users\HP\Desktop\AI_Project\Sujay\value-investing-app-v1.1\value-investing-app\mobile-android
$env:JAVA_HOME = "C:\Program Files\Android\Android Studio1\jbr"
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
.\gradlew.bat assembleDebug
```

The APK is at
`mobile-android/app/build/outputs/apk/debug/app-debug.apk`. To update an earlier
installation, install this APK over the existing app; version 1.3.3 uses the same
application ID and retains on-device data when Android accepts the signing key.
The updated screen says **Refresh market data** and includes **Financial research**
buttons. If your app still says **Refresh NSE** or has no financial-research
buttons, it is still the older APK. To install by USB, enable Developer options
and USB debugging on your phone, connect it, approve the computer prompt, then
run `adb install -r app\build\outputs\apk\debug\app-debug.apk`. Alternatively,
copy the APK to your phone, open it in Files, allow that source to install
unknown apps when Android prompts, and confirm **Install**. This is a
debug-signed APK for personal testing, not a Play Store release. The app does
not require an account or a laptop after it is installed. Back up any CSV data
you want to retain; app data is stored locally on the phone.

## Phone web viewer (requires the desktop server)

Separately, the Docker image serves a mobile web viewer at
`http://<desktop-host>:6080/mobile/`. This opens the existing desktop through
noVNC and **does require** the laptop/server to be running. Use HTTPS for
home-screen installation. The Android APK is the standalone option; APKs cannot
be installed on iPhones, and no standalone iOS app is included. The noVNC
endpoint is intended for a trusted private network; do not expose port 6080
directly to the public internet.

## Included in MVP-A

- Ten configured NSE symbols, sector labels, cached OHLCV history, price chart,
  SMA50/SMA200, RSI14, MACD, volume ratio, OBV change, ATR14, volatility,
  drawdown, 52-week range and beta when benchmark bars are available.
- Desktop saved-data access: use **View / manage watchlist** to see saved stocks
  and edit selections; **View / manage portfolios** to list existing portfolios,
  view their holdings and current cached value/P&L, or add/update a holding; and
  **View / manage alerts** to list saved alerts and delete or add one. These views
  show locally persisted entries rather than opening directly into an add-new flow.
- A price-only Momentum evidence score. Its available factor weights are
  displayed as 65% of the full Momentum profile.
- Optional quarterly and annual financial-result XBRL, shareholding-pattern
  and corporate-action data from NSE's public JSON endpoints. Key financial
  ratios compare the latest annual filing with the previous annual filing,
  including liquidity, leverage, margins and asset-turnover measures. A ratio
  is shown only when its required statement inputs are reported. Requests use a
  per-session NSE cookie jar and browser-style headers; parsed snapshots are
  stored in SQLite and refreshed no more than once per stock every 24 hours
  unless manually refreshed. Historical filing listings are retrieved without
  date bounds and limited locally. Audited integrated filings at the company's
  fiscal year-end supplement the annual-results endpoint so the latest annual
  ratios can use newer FY25/FY26 statements when published. Consolidated audited
  filings are preferred where available. NSE's annual and quarterly XBRL facts
  can share the same reporting dates, so their context IDs are used to
  distinguish full-year from single-quarter values.
- Deterministic, coverage-aware Value, Growth, Quality, GARP, Dividend/Income
  and Contrarian evidence scores using strategy weights for listed and
  supporting evidence. Ratings are calculated from available factors even when
  coverage is low; the coverage and missing evidence are shown alongside each
  score. Data-based disqualifier cautions are surfaced without treating unknown
  evidence as zero. GARP uses forward EPS growth when available and otherwise
  falls back to historical three-year EPS CAGR; when no positive factor is
  available, the rating is marked "Not scoreable".
- Search the company selector by the configured full name or NSE symbol.
  Debounced NSE suggestions are also loaded as you type; NSE's search tools
  return ticker symbols, so unconfigured companies may appear under their
  symbol when a full company name is not supplied by the server.
- Select a history preset (1 month through 5 years) or choose custom From/To
  dates. When a selected symbol has no real cached history, AIVA requests NSE
  OHLCV for the selected range after MCP discovery; failed or unavailable NSE
  history falls back to authorized Tickertape daily closing prices when available.
  Requests outside NSE's five-year history window are rejected, and results are
  filtered to the selected date range.
- An illustrative one-year price-dispersion band (not a forecast); three- and
  five-year ranges are not available in MVP-A.
- CSV import (`Date, Open, High, Low, Close, Volume`; optionally `Symbol`) and
  CSV plus JSON-summary export.
- Research PDF export with all configured key ratios (latest and previous annual
  periods), the latest NSE announcements loaded in the session, cached dividend
  corporate actions, technical analysis, and complete cached OHLCV history. The
  report also writes a companion CSV beside the PDF.
- Optional AI research chat using Google Gemini, local Ollama, or an
  OpenAI-compatible endpoint. It shares the selected company's cached quote, key
  ratios, loaded Tickertape statements and metrics, latest announcements, and recent
  price rows with the user's question. The assistant uses available cached data;
  use **Refresh NSE filings** or connect Tickertape if the required figures are missing.
  Remote providers require explicit consent; local Ollama prompts stay on-device
  only when Ollama is truly local. Remote connections require HTTPS, and Ollama
  allows unencrypted HTTP only to localhost. API keys and chat transcripts are not
  saved by AIVA. Gemini free-tier eligibility and limits depend on Google's current
  terms. For Ollama, install it on the computer running AIVA, start the Ollama
  service, and run `ollama pull llama3.2` in PowerShell; then use model `llama3.2`
  and endpoint `http://localhost:11434/api/chat`. A 404 that says the model is
  missing means the configured model must be pulled or changed to a name from
  `ollama list`. In Android, `localhost` means the phone itself; to use Ollama
  on another device, configure its HTTPS endpoint.
- The confirmed NSE Streamable HTTP MCP endpoints for `nse-bhavcopy` and
  `cm-market`, with runtime `tools/list` discovery and local catalogue storage.
- NSE history calls the discovered `get_corporate_actions` tool before
  `get_stock_history`, follows the server's `next_end_date` cursor, and uses only
  discovered argument schemas. Split/bonus factors adjust pre-event OHLC and
  volume before indicators are calculated. Incomplete corporate-action
  responses or missing tools stop the import and leave the existing cache
  unchanged. Tickertape's optional historical chart supplies daily closes only;
  AIVA does not invent OHLC or volume, and momentum coverage is reduced where
  volume evidence is unavailable.
- **Refresh NSE quote** calls the discovered `cm_get_stock_quote` tool. Quotes
  are cached and shown separately from daily historical indicators.
- Compact company insights show an estimated market-cap size band and market
  value (in Indian crore/lakh-crore units) using NSE-reported shares or filed
  paid-up capital ÷ face value. Authorized Tickertape market cap and live quote
  fill missing NSE fields; a material difference from the NSE filing estimate is
  disclosed instead of silently hidden. NSE can place face-value facts
  in duration XBRL contexts; these are parsed and the annual filing cache refreshes
  under the updated schema. The panel shows share count and calculation; if valid
  price/share data is missing, it explains the limitation rather than assuming a
  face value. The July 2026 rank bands are
  Large cap (1st–100th), approximately ₹1,06,346 crore and above; Mid cap
  (101st–250th), approximately ₹33,664 crore to ₹1,06,300 crore; and Small cap
  (251st onwards), below approximately ₹33,664 crore. Synthetic demo prices are
  excluded.
- The latest five NSE corporate-announcement disclosures are listed for the
  selected company, with a manual refresh. The NSE announcements page is used
  to bootstrap its session; endpoint errors are shown as concise, wrapped
  messages with full details in a tooltip. Peer tables include the selected
  company and configured peers with market cap, P/E, ROCE and debt/equity from
  authorized Tickertape read-only data, with NSE filing and quote fallbacks.
  Tickertape auto-connects when AIVA starts and stores OAuth tokens in the
  operating system credential vault for future reconnects. First-time use still
  requires completing Tickertape's browser authorization. AIVA resolves NSE
  tickers to provider SIDs and fetches overview and ratio data asynchronously.
  The selected company's Financials &
  ratios window also loads annual/interim income statements, annual balance sheets,
  and cash-flow statements into separate tabs. Missing provider fields remain
  unavailable rather than inferred from unrelated fields. Configured peer groups keep results
  aligned with the selected company. These announcements are exchange disclosures,
  not a curated general-news feed.
- Possible >20% single-day discontinuities are flagged; recent discontinuities
  suppress the trend factor pending review.
- A persistent educational disclaimer and explicit synthetic-data labeling.

The first-run offline dataset is **synthetic and not NSE market data**. It is
for exercising the UI only and must not be used for company research. Select a
company and explicitly fetch NSE history to replace its demo bars.

The fundamental scores are explainable educational heuristics, not investment
advice or buy/sell signals. Ratings use available factors even with low
coverage; missing evidence and measurable cautions are disclosed, and a score
of zero is retained as a numeric rating. The NSE filings source does not supply
analyst estimates, moat, TAM, or management guidance. The events panel contains
exchange disclosures, not general news. Peer tables are limited to configured
peer groups; Tickertape metrics are preferred after read-only authorization, with
NSE price and filing-derived values used as fallback.
Tickertape authorization is kept in memory, so reconnect after restarting AIVA.
The provider must continue to expose the discovered read-only stock tools; tool
schema changes are reported in the source status instead of being called blindly.
AIVA queries the selected ticker even when it has no configured peers. Tickertape
quote, market cap and ratios fill fields missing from NSE; its historical chart
is used only when real NSE OHLCV is unavailable. That chart provides daily closes,
not OHLCV, so volume, ATR and other unsupported indicators remain unavailable.
NSE may reject automated requests or change its public endpoints; the app shows
fetch errors and retains the last cached snapshot. Some filings do not report
face value or shares outstanding, so NSE-only market-cap sizing can remain
unavailable even when a price and paid-up capital are present. Peer constituents
are explicitly maintained in `config/universe.json`; add verified group members
to extend coverage.

## External service configuration

All third-party service endpoints and connection settings are maintained in
[`config/external_services.json`](config/external_services.json). This includes
the NSE, Screener, and Tickertape MCP endpoints and read-only scopes; NSE filings
APIs (including corporate announcements) and referer pages; the XBRL archive
origin; HTTP user agent; and request timeouts. Update that file and restart the
app when an endpoint or connection setting changes.

At startup, the app initializes the two NSE MCP sessions, calls `tools/list`,
and persists the returned schemas. Historical downloads use only the exact live
catalogue entries for `get_corporate_actions` and `get_stock_history`; quote
refresh uses `cm_get_stock_quote`. Screener and Tickertape are optional and
connect only when you click their Connect buttons. AIVA requests only the
configured `stockscans:read` and `market_data` scopes, respectively; it does not
request Tickertape portfolio or trading permissions. OAuth authorization opens
your browser, uses a loopback callback, and keeps tokens and OAuth client state
in memory only. Reconnect after restarting AIVA. OAuth requires a desktop
session with a browser and loopback access; it may not work in a headless Docker
container. Provider tool catalogues are stored locally. Tickertape stock data is
mapped using the verified SID-resolve, overview, financial-ratio, and optional
historical-chart schemas; per-symbol failures do not discard successful quote
results. Tickertape data itself is kept in memory for the active session. The
optional desktop AI chat uses `AIVA_AI_API_KEY` when set, otherwise it prompts for
a key without saving it. `AIVA_AI_API_URL` and `AIVA_AI_MODEL` can override the
OpenAI-compatible endpoint and model (defaults: OpenAI chat completions and
`gpt-4o-mini`). AI questions and the selected company's local research context
are sent to that provider only after explicit confirmation; review the provider's
privacy and billing terms. No provider API key is configured by default.


Fundamental filing requests use NSE's public `corporates-financial-results`,
`integrated-filing-results`, `corporate-share-holdings-master`,
`corporates-corporateActions`, and `corporate-announcements` JSON endpoints,
then retrieve linked XBRL files from NSE's archive host. NSE session cookies are
held only in the in-memory HTTP session and are not written to disk.

Confirm NSE's current terms before any distribution; use remains personal and
educational. No API keys or auth headers are configured.

## Run natively on Windows

Install Python 3.11 or newer from
[python.org](https://www.python.org/downloads/windows/), and enable the option
to add Python to PATH. The Python Launcher is optional. Alternatively, install
Python 3.11 from Command Prompt with `winget install --id Python.Python.3.11 --exact`.
After installing, close and reopen any command windows. From this project
folder, double-click `setup_windows.bat` once to create the virtual environment
and install the app's dependencies. Then double-click `run_windows.bat` to
start the desktop app. The first setup requires an internet connection; later
launches do not. SQLite data is stored in `./data/research.sqlite3`.

## Local development and tests

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m compileall -q app
```

In Docker, SQLite is mounted at `./data/research.sqlite3`.

## Scope and limitations

This is the PRD's MVP-A technical scope, not the full seven-principle product.
Tickertape statements are shown as provider-reported values and are not yet merged
into AIVA's NSE filing-based scoring or ratio calculations. Detailed ownership
analysis, curated news, calls, policy, moat, governance, and advanced AI features
are deferred; AI chat is optional and its generated output is not verified advice.
The ratio comparison is limited to the latest two annual filing snapshots available
from NSE. NSE history failures are reported with the underlying MCP transport
cause; when Tickertape is connected, close-only history is attempted as a
fallback. The app does not give buy/sell advice, personalized investment
recommendations or guaranteed-return claims.
