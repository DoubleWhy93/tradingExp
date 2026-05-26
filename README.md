# tradingExp

Small market-watching jobs for IBKR TWS / IB Gateway.

## Environment setup

Use Python 3.11 or newer. The project uses Python's built-in `tomllib`, so
older Python versions are not supported.

Check which Python versions are installed:

```powershell
py -0p
```

Create a dedicated Python 3.11 environment:

```powershell
cd D:\repos\tradingExp
py -3.11 -m venv .venv311
.\.venv311\Scripts\Activate.ps1
python --version
python -m pip install --upgrade pip
pip install -r requirements.txt
```

When you are done, leave the environment:

```powershell
deactivate
```

To go back later:

```powershell
cd D:\repos\tradingExp
.\.venv311\Scripts\Activate.ps1
```

If `py -0p` does not list Python 3.11, install it and open a new PowerShell:

```powershell
winget install Python.Python.3.11
```

Installing the repo itself is optional. The root scripts can run directly after
`pip install -r requirements.txt`.

IBKR setup:

- Start TWS or IB Gateway and log in.
- Enable API access in TWS / Gateway settings.
- Use paper trading port `7497` by default.
- Use live trading port `7496` only when you intentionally want live-account
  access.
- Keep the configured `client_id` unique if multiple scripts connect at once.

Run tests after installing dev dependencies:

```powershell
pytest
```

## MA7 daily watcher

The first watcher reads a symbol list, fetches daily bars from IBKR, and prints
an alert when the latest daily bar falls near the 7-day simple moving average.

```powershell
market-watch
```

For quick local runs before installing the package:

```powershell
python market_watch.py
python market_watch.py --once
```

TWS / IB Gateway must be running with API access enabled. The default config
uses paper trading port `7497`; use `7496` for live if needed.

The normal command runs continuously during configured market hours. To do a
single scan:

```powershell
market-watch --once
```

Runtime settings live in `config/market_watcher.toml`, including:

- `watcher.symbols_file`: symbol list path, default `trend_following_trade.txt`
- `schedule.interval_minutes`: scan interval, default `60`
- `schedule.market_open` / `schedule.market_close`: market-hours guard
- `schedule.timezone`: default `America/New_York`

Symbols are read from `config/trend_following_trade.txt` by default.

The alert threshold is controlled by `tolerance_pct` in
`config/market_watcher.toml`. The default `0.5` means the latest daily bar must
come within 0.5% of the MA7 line.

## 15-minute breakout watcher

This watcher scans a separate symbol list for short-term breakouts.

```powershell
breakout-watch
breakout-watch --once
```

For quick local runs before installing the package:

```powershell
python breakout_watch.py
python breakout_watch.py --once
```

Runtime settings live in `config/breakout_15m_watcher.toml`. Symbols are read
from `config/breakout_trade.txt` by default.

The V1 watcher emits a trade plan only; it does not submit orders or maintain
positions:

- symbol candidates remain a manually curated watchlist, intended for
  news/hot-topic names that are not judged to be in a complete downtrend
- entry triggers when the observed bar trades above the immediately preceding
  15-minute candle high
- initial stop is the low of that preceding candle
- maximum total allocation is `position_budget = 10000.0` by default
- initial loss is capped at `max_loss_pct_of_position = 2.0` of that budget,
  or `$200` under the default
- total shares are the smaller of
  `floor(position_budget / entry_price)` and
  `floor(max_loss_amount / (entry_price - stop_price))`
- the position is split into two planned legs: one exits at `1R` above entry,
  and one has no fixed reward target
- both legs begin with the same stop; after the `1R` target is filled, the
  runner leg stop moves to entry
- breakout bars include extended-hours data, so the preceding candle may be
  premarket or after-hours

Volume is reported as context, but the V1 default does not require volume
confirmation because the analyzed trade-hint sample did not support a
mandatory `2.0x` gate. Set `require_volume_confirmation = true` to restore
the optional filter.

When the preceding candle gives a wide stop, this sizing rule intentionally
uses less than the maximum `$10,000` allocation so the initial stop loss stays
within `$200`. A signal is rejected only if that cap cannot support both
planned trade legs. `watcher.position_budget` is also checked again immediately
before a paper order is submitted as the maximum new allocation for that
symbol.

## V1 paper trade staging

`paper_trade.py` reads the configured candidate list (`config/breakout_trade.txt`
by default), fetches recent bars from paper TWS, and previews any symbol whose
observed bar has broken above the preceding 15-minute high. It always continues
scanning while the process runs. The `[execution]` settings control its
`interval_minutes`, `scan_start`, `scan_end`, and initial scan timing through
`run_immediately`. It is dry-run only unless `--submit-paper` is supplied:

```powershell
python paper_trade.py
python paper_trade.py --symbols config\breakout_trade.txt
python paper_trade.py --submit-paper
python paper_trade.py --submit-paper --submit-symbol NVDL
```

For a detected symbol with an entry trigger at `100` and preceding-candle low
at `90`, the preview or submission is:

```text
runner: BUY STP 10 @ 100; SELL STP 10 @ 90
target: BUY STP 10 @ 100; SELL LMT 10 @ 110; SELL STP 10 @ 90
```

The execution command:

- selects breakout candidates from the configured symbol list; updating that
  list is how the user supplies current hot/news names and trend exclusions
- refuses to submit if the configured IBKR port is not paper port `7497`
- uses the `[ibkr]` API client for scans and the distinct `[execution]`
  client ID for orders, allowing submitted orders to be managed while scans
  continue
- sends DAY orders restricted to regular hours by default
- polls the target leg while continuing configured scans and modifies the
  runner stop to entry once the target fills
- retrieves current IBKR paper positions and open orders immediately before
  submission, and refuses a new order for any symbol already held or pending
- previews every detected candidate, but does not automatically submit an
  additional symbol while a submitted plan is being managed because an
  account-wide exposure/concurrent-position rule is not defined
- when several symbols first qualify in the same scan, requires
  `--submit-symbol` because automatic candidate ranking is not defined
- refuses to submit a candidate whose detected breakout bar date is not the
  current configured-market date

Because this command detects a breakout from fetched bars and only then sends
paper orders, an actual fill may occur above the planned preceding-candle-high
entry. The precomputed risk/target levels may therefore differ from realized
fill-relative risk. The process must remain running after paper submission to
perform the target-triggered runner stop modification. IBKR paper positions and
open orders prevent duplicate new entries after restart; restoring target-fill
monitoring for plans submitted by a previous process, and an account-wide
exposure limit for distinct symbols, are not yet implemented.

TODO decisions before unattended or live use:

- define whether list maintenance remains manual or is later sourced from
  automated news/hot-topic and downtrend screening
- define total concurrent-position and portfolio-risk limits when several
  candidates trigger
- decide how to manage the runner beyond its break-even stop
- decide how to handle partial fills, disconnections, and restart recovery

## Trade hint analysis

`tradeHintWechat.json` contains chat messages with some explicit posted trades.
The analysis workflow extracts those explicit messages, downloads 15-minute
IBKR bars around selected dates, and renders charts with the reported trades
marked on them.

The first configured cases are:

- `TSLL` on `2025-05-27`
- `NVDL` on `2025-05-29`
- `NVDL` on `2025-06-02`
- `TSLL` on `2025-06-03`
- `MSTX` on `2025-06-05`
- `TSLL` on `2025-06-13`

Message timestamps are treated as `America/New_York` time. Charts include
extended-hours candles so entries near the open can be compared to the
immediately prior premarket candle.

```powershell
python trade_hint_analysis.py extract
python trade_hint_analysis.py fetch
python trade_hint_analysis.py plot
```

Or perform all steps while TWS / IB Gateway is running:

```powershell
python trade_hint_analysis.py run
```

Configuration is in `config/trade_hint_analysis.toml`. Generated events, bar
CSV files, entry diagnostics, and PNG charts are written under
`output/trade_hint_analysis/`.

Only explicit action messages are mapped automatically, such as `买入了`,
`加仓了`, `卖掉一半日内仓位`, `清仓了`, and `平出了`. The analysis treats
`平出了` as a break-even exit at the applicable buying/cost price. If a flat
exit follows multiple reported entries, it records that meaning but does not
invent a numeric average cost without quantities. A no-price exit whose cost
cannot be derived is annotated at its time on the chart without placing a
misleading price marker.

The analysis preserves the distinction between a new `买入了` after a
`清仓了` and an explicit `加仓了`. It also creates `_context.png` charts with
one prior trading session shown on the left, and `sequences/*.json` files with
the literal word-based position sequence and add-price difference.

For comparison with the breakout watcher, each reported buy receives objective
diagnostics:

- whether its reported entry price is above the prior 15-minute candle high
- final volume of its containing candle versus the configured reference volume

Volume for an entry reported during a still-forming candle is retrospective:
the full candle volume was not yet known at message time.
