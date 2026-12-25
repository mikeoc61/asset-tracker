# 📈 Asset Comparison Dashboard

[![Tests](https://github.com/mikeoc61/asset-tracker/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/mikeoc61/asset-tracker/actions/workflows/tests.yml)
[![Built with Streamlit](https://img.shields.io/badge/Built%20with-Streamlit-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io/)

An interactive Streamlit dashboard for comparing the performance of stocks,
ETFs, mutual funds, market indexes, commodities, cryptocurrencies, and Treasury yields.

[Open the hosted dashboard](https://mikeoc61-asset-tracker.streamlit.app/)

## Features

- Download closing-price history from Yahoo Finance.
- Select SOXX or any of fifteen ratios directly in the asset picker (BTC/GOLD,
  BTC/QQQ, ETH/BTC, COPPER/GOLD, BTC/SPY, IWM/SPY, GOLD/SPY, QQQ/SPY,
  BTC/DXY, SOXX/QQQ, IGV/SOXX, IGV/QQQ, EFA/SPY, GOLD/SILVER,
  and FDGRX/FBAKX for Fidelity Growth/Balanced). Price mode displays the quotient of the two closes. Normalized
  mode measures its change from the first paired observation. Ratios use
  matching dates, which can have different market closing times. Metals use
  Yahoo futures quotes. Moving averages use the ratio series itself.
- Each selected ratio has its own **Invert** toggle below the picker. For example,
  invert GOLD/SILVER to chart SILVER/GOLD. Both chart modes, moving averages
  and trendlines use the displayed direction. IGV signals keep their original definitions.
- Automatically flag IGV relative strength through the latest completed U.S. session
  on or before the selected end date. IGV/SOXX requires strictly rising closing-ratio
  highs and lows across four consecutive five-session periods. IGV/QQQ requires a
  positive ratio return in each of those periods. Both flags appear for every chart selection.
- Compare prices or normalized percentage changes.
- Switch **Return Basis** between total return (the default, adjusted for splits,
  dividends and other distributions) and price return (adjusted for splits only).
  See [Price basis](#price-basis).
- Toggle a matching-color, dashed 200-day SMA for every asset in Price mode.
- In **Add ticker**, enter a Yahoo Finance symbol or a pair such as `MSFT/AAPL`.
  The first symbol is divided by the second on dates with both prices. The app
  validates both symbols and keeps the ratio in the picker for the session.
  Entering the reverse pair switches the existing ratio's **Invert** toggle.
  Built-in names such as GOLD/SILVER retain their original futures symbols.
- Asset picker names (such as Bitcoin and Dollar Index) are capped at 20 characters,
  including spaces and any truncation ellipsis. Edit `btc_macro/assets.py` to customize the name-to-ticker
  mapping. Custom assets use Yahoo Finance's readable name in both selected tags
  and picker options, falling back to their ticker if the name is unavailable.
  The lookup prefers Yahoo's short name, then its full name. Names are cached
  for 24 hours and retained for the browser session; long labels use an ellipsis.
  A failed name lookup does not prevent adding a valid ticker.
  Lookups and chart labels continue to use the full ticker symbol.
- Picker options sort alphabetically by displayed name on every redraw, including
  newly added custom tickers. Existing selections are preserved.
- Built-in choices include Fidelity Growth (FDGRX), Fidelity Bal. (FBAKX),
  Fidelity Semis (FSELX), and 10Y T-Note Yld (^TNX).
- Share or bookmark a chart by copying the page address. It stores the selected assets
  (including custom tickers and inverted ratios), time range, chart type,
  return basis, start-date alignment, overlays and pivot sensitivity. Preset ranges stay relative to the day the link is opened.
  Custom dates stay fixed. Invalid settings fall back to their defaults with a notice.
  Shared links check up to 20 unfamiliar symbols at a time. Use **Load more linked assets**
  before editing the chart to continue checking the remaining symbols. Editing the chart
  updates the address to reflect the current selection.
- Choose preset ranges from one week through five years, or custom start/end dates.
- Display mixed equity and cryptocurrency calendars on one chart.
- Show open market sessions and their scheduled closing times in local time.
- Check current prices every minute and redraw the chart when a reported price changes.
- See a notice when normalized assets start on different dates, and optionally align
  them to a common start date.
- Highlight individual series and sort the Price mode legend by latest value.
- Read ticker and return labels at line endpoints in normalized mode.
- Cache historical downloads, ticker validation, and current quotes.
- Name any selected asset that has no price history, including the missing side of
  a ratio, and offer a **Retry missing assets** button when Yahoo returned nothing for it.
  Incomplete downloads are cached for one minute instead of one hour. Failed ticker
  checks are never cached, and failed name or market lookups are retried after five minutes.

## Project structure

```text
asset_tracker.py          Streamlit entry point and chart UI
btc_macro/
  assets.py               Friendly asset names and compact picker labels
  charts.py               Interactive Altair chart construction
  dates.py                Calendar-date range calculations
  share.py                Shareable-link encoding and validation
  transforms.py           Price preparation and normalization
  yahoo.py                Yahoo Finance access and response handling
tests/
  test_app.py             Offline Streamlit date-range interaction tests
  test_dates.py           Preset and custom date-range tests
  test_share.py           Shareable-link parsing tests
  test_charts.py          Chart structure and endpoint-label tests
  test_transforms.py      Data-transformation tests
  test_yahoo.py           Yahoo response and current-price tests
.github/workflows/
  tests.yml               GitHub Actions continuous integration
requirements.in           Direct production dependencies
requirements.txt          Pinned production dependency lock
```

## Local setup

Python 3.12 is recommended to match Streamlit Cloud and GitHub Actions.

```bash
git clone https://github.com/mikeoc61/asset-tracker.git
cd asset-tracker

python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
```

Run the dashboard:

```bash
./venv/bin/python -m streamlit run asset_tracker.py \
  --server.address 127.0.0.1 \
  --server.port 8501
```

Then open [http://localhost:8501](http://localhost:8501).

The repository disables file watching by default. To reload local code edits
automatically, append `--server.fileWatcherType poll --server.runOnSave true`
to the command above. Otherwise, restart the server after editing imported modules.

## Testing

Run the unit tests:

```bash
./venv/bin/python -m unittest discover -v
```

The GitHub Actions workflow also runs the tests, compiles the Python source,
and verifies core imports on every push to `main` and on every pull request.
Workflow results are available under the repository's
[Actions tab](https://github.com/mikeoc61/asset-tracker/actions/workflows/tests.yml).

## Streamlit Cloud deployment

Streamlit Cloud deploys `asset_tracker.py` from the `main` branch. Most pushes
appear automatically after GitHub updates the repository.

If a deployment reports an import mismatch after files in `btc_macro/` change,
perform a full restart from **Manage app → ⋮ → Reboot app**. A full reboot makes
Streamlit Cloud clone the repository again and rebuild its Python environment;
clearing the application cache alone does not necessarily restart the process.

## Data notes

### Price basis

**Return Basis** sets which Yahoo Finance prices the chart uses. It applies to both
chart types.

| Setting | yfinance request | Past prices are adjusted for | Labels |
| --- | --- | --- | --- |
| Total return (default) | `auto_adjust=True` | Splits, dividends and other distributions | Adjusted close |
| Price return | `auto_adjust=False` | Splits only | Closing price |

- Adjusted closes are not the prices quoted at the time. Each distribution lowers
  all earlier prices, including those in a historical range that ended before it.
  Neither setting shows pre-split quotes.
- Normalized mode shows the change with distributions reinvested under total
  return, and the change in price alone under price return.
- Ratios divide two closes on the same basis. If one asset pays more than the other,
  the total-return ratio differs from the ratio of quoted prices, and its trend can too.
- Moving averages, the distance table, local trendlines, swing lows and Fibonacci
  levels use the selected basis. A total-return SMA of a dividend payer is lower
  than the usual SMA of closing prices, so its distance from the SMA is higher.
  Use price return to compare levels with sources that quote unadjusted prices.
- Previous and regular closes in the extended-hours tooltips also follow the setting.
  They differ only when a distribution took effect after that close.
- IGV signals always use adjusted closes, so the setting never changes them.
- Assets without distributions, such as crypto, futures and `^TNX`, are the same on both.

### Other notes

- `^TNX` represents the 10-year Treasury yield in percent, not a bond price.
  In Price mode, the chart identifies yield units when it is selected.
  Its normalized change is a relative change in yield, not a bond investment return.
- FSELX is Fidelity's Select Semiconductors portfolio, displayed as Fidelity Semis.
- The 200-day SMA uses 200 observed daily closes per asset (trading sessions for
  equities, calendar days for crypto), calculated before filling calendar gaps.
  Enable **Show 200-day SMA** in **Price (USD)** mode; it is disabled in
  normalized mode. Hover highlights an asset's price and SMA together.
- **Show 200-week SMA**, directly below the daily toggle, uses the last observed
  close per asset from each of 200 completed Monday–Sunday weeks. Dotted lines
  distinguish the weekly SMA from the dashed daily SMA.
- **Show local top and bottom trendlines** is available for one ticker or ratio in Price
  mode over at least three months, including custom and YTD ranges.
  **Pivot sensitivity** sets the number of completed sessions on each side
  (1–30). Defaults are 3 for 3 months, 5 for 6 months, 7 for 1 year, 15 for
  3 years and 20 for 5 years. Custom and YTD ranges use the closest preset
  by duration. A high must exceed all neighboring highs in that window.
  A low must fall below all neighboring lows. For ratios, both tests
  use daily closing ratios from dates when both assets have a close. Red lines connect
  consecutive highs and green lines connect consecutive lows. Only the latest
  line of each color has a dashed extension. It follows the same slope for one
  calendar month from the last pivot. Hover for the confirmation date, which
  falls one sensitivity window after the pivot.
- **Show weekly swing lows** is available for one ticker in Price mode.
  It uses the lowest daily low in each completed Monday–Sunday week. A swing low
  must be strictly below the lows of the two preceding and two following weeks.
  Up to three recent levels are shown, each starting at confirmation or at the
  start of the chart if confirmed earlier.
- **Show Fibonacci retracements** adds the 38.2%, 50%, and 61.8% levels to
  single-ticker Price mode charts. It measures the move between the latest
  confirmed weekly pivot and the preceding opposite pivot. Both use the same
  two-week confirmation rule. Hover over a level to see the anchor dates and prices.
  **Show external retracements** independently adds the dotted 1.272 and 1.618
  levels beyond the original swing, using the same anchors.
- The sortable **Distance from moving averages** table in Price mode
  compares the latest plotted value with both SMAs, even with the overlays off.
  Positive percentages indicate prices above the SMA. Blank cells indicate
  insufficient history or a zero average.
- Price mode downloads five extra years before the selected range for
  the SMA calculations. An asset needs 200 closes at the selected frequency
  before its SMA appears.
  Today's unfinished daily bar and current quotes are excluded; the latest
  completed average is carried forward to today and across market holidays.
- Normalized percentage change is the default chart view.
- By default, each asset is normalized from its first valid value in the selected range.
  When those first dates differ, a notice above the chart lists them, because the
  returns then cover different periods. It is a warning when the dates are more than
  seven days apart, and a caption for shorter gaps such as weekends and holidays.
- **Align to common start date** in **Normalized % Change** mode starts every asset at
  0% on the first date when all of them have a price, and hides earlier history.
  Prices carried across weekends and holidays count, but ratios need a paired quote
  on that date. Extended-hours markers use the same aligned baseline. If no date has
  a price for every asset, the chart keeps the default baselines and says so.
  If history is missing, a lone current quote keeps its own baseline and does
  not change the start date for assets with history. The chart flags these exceptions.
  The toggle is off by default and disabled in **Price (USD)** mode.
- Crypto trades continuously, while other assets follow their market calendars.
- Requested ranges preserve weekend and holiday starts; unless aligned, each asset
  begins at its first available observation. MTD (Month to Date) starts on the first of the
  current month; YTD starts on January 1. Both end today.
- For custom ranges, select **Custom** under **Time Range**, choose the start and
  end dates, and click **Apply dates**. Both dates are included; future dates and
  reversed ranges are not allowed. A single-day range displays points. Applied
  custom dates are remembered while switching presets within the same session.
- Historical ranges ending before today use daily closing prices. For ranges
  ending today, the dashboard checks Yahoo Finance for new 1-minute prices
  every minute and checks same-day daily prices for tickers without a minute
  bar about every five minutes. An automatic redraw occurs when a reported
  price changes or the range rolls over into a new day. Exchange delays still apply.
- The market-status indicator uses regular-session calendars where available
  and refreshes independently of the chart. It identifies crypto as open 24/7
  and mutual funds as priced once per business day. The schedule can be
  unavailable for some symbols.
- Dates and session times use the browser's timezone when available, with the
  server's timezone as a fallback.
- Market data is provided for informational and visualization purposes.

### Alpaca pre-market, after-hours, and overnight prices

The header shows U.S. equity sessions only while they are open, including
pre-market, regular, after-hours, and overnight trading. The after-hours schedule follows NYSE Arca's late session.
To enable delayed Alpaca prices on a private Streamlit
Community Cloud deployment, set app sharing to **Only specific people can
view this app**, then add the Alpaca key pair under **Settings → Secrets**:

```toml
[alpaca]
key = "your Alpaca API key ID"
secret = "your Alpaca API secret key"
```

For ranges ending today, diamonds on the chart show the latest reported
after-hours minute-bar close from Alpaca SIP. Hover for the price, local
timestamp, and dollar and percentage change from the Yahoo Finance regular close
when available. The chart checks for updates every minute, with a 15-minute
data delay.

The dashboard checks Alpaca's 15-minute-delayed SIP for selected U.S. stocks
and ETFs overnight and during pre-market trading. Circles mark overnight
prices. Triangles mark pre-market prices from 4 a.m. Eastern to the scheduled
regular open on NYSE trading days. With the delay, the chart switches from
overnight to pre-market at 4:15 a.m. Eastern. After the regular open, each
triangle disappears as soon as that ticker has a regular-session price.
Remaining triangles expire 15 minutes after the open, normally at 9:45 a.m.
Hover over a marker or its normalized endpoint label
to see the source, price, local timestamp, and age. Pre-market tooltips show
the percentage move from the previous NYSE trading day's regular close when
available, even if that day falls outside the selected range.
The main line keeps the regular close, and all extended-hours markers use
the same starting price as the line in Normalized % Change mode. Historical
prices and indicator calculations use Yahoo Finance data. Without both keys,
the chart uses Yahoo Finance.
If Alpaca is unavailable during an extended-hours session, the chart keeps any
bars already received for that session with their original timestamps.
Tickers without a bar continue to use Yahoo Finance while the app retries
Alpaca on the next scheduled price check.

#### Local feed test

For a local test, set `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` in your
environment using an Alpaca key pair with SIP data access. Run the pilot with
the Eastern calendar date on which the overnight session opens:

```sh
./venv/bin/python alpaca_overnight_pilot.py 2026-12-06
```

The pilot queries one-minute consolidated SIP bars for QQQ, SPY, AAPL, and
ARTY, from 9 p.m. to 4 a.m. ET. It reports coverage and the age of the latest
bar relative to the request cutoff. The request uses a 15-minute cutoff by
default. Use `--real-time` with a subscription that includes real-time SIP.

## License

MIT License.
