# Order flow in the lab

The Order Flow page (`/order-flow`) is the standalone board mounted inside the lab. The page is the same UI. The data comes from this app’s Upstox token and from `/api/order-flow`, not from the standalone server.

The live scan uses the same idea of a futures build-up, on a smaller feed and with only two hard rules. That path is at the bottom of this note.

## What the board shows

For each F&O underlying the board reads two things together:

- The nearest live option chain: strike, call or put, price, open interest, volume, and the book.
- The near-month future: price change against the change in open interest.

A move is a build-up only when both the price and the open interest clear a noise floor. Inside the floor the reading is neutral.

| Price | Open interest | Reading |
|---|---|---|
| Up | Up | Long build-up. New longs. |
| Down | Up | Short build-up. New shorts. |
| Up | Down | Short covering. Old shorts leaving. |
| Down | Down | Long unwinding. Old longs leaving. |

The floor depends on the window. On the day and on the live read it is 0.5% of price and 2% of open interest. Shorter windows use their own floors in `frontend/src/order-flow/lib/buildUp.ts`. A strike that had no open interest yesterday is treated as new: any fresh open interest counts, and the price sign alone picks long or short build-up.

The page can look at 5 minutes, 15 minutes, 1 hour, or the day. The day is measured from the previous session’s close. The shorter windows need a stored market file close enough to the start of the window. A 7-minute gap is not a 5-minute window.

## How a refresh works

On startup the collector in `backend/app/services/order_flow/collector.py` serves the last file already on disk, then builds a new one.

One build asks Upstox for every underlying’s live option expiries, keeps the nearest expiry that is still live, and downloads that put/call chain. Eight underlyings run at once. Each chain becomes one series in a market file. A contract with neither open interest nor volume is left out.

During the cash session the file is rebuilt every 4 minutes. One build is about 208 option-chain calls, and Upstox’s standard allowance is 2,000 calls per 30 minutes, so a one-minute rebuild would use the allowance in about ten minutes. Outside the session the file rebuilds once an hour. Calls share a limit of 10 per second.

In the browser the page reads the market file every minute and each future every two minutes during the session. **Stop** in the page bar halts both and the board holds what it has; **Start** resumes them; **Reload** reads the market file and every future once, now, whether stopped or not. Stopping is per visit: a page load starts running.

### One key or two

`UPSTOX_KEYS` in `.env` sets how many access tokens the whole lab uses, this board included: `1` (the default) reads `UPSTOX_ACCESS_TOKEN` only, `2` also reads `UPSTOX_ACCESS_TOKEN_1`. Every call goes through the shared pool in `backend/app/services/upstox_keys.py`: it takes the key free soonest, each key keeps its own limit (`UPSTOX_MAX_PER_SECOND`, 10 by default), and a call refused with a 429 is tried once on the other key. Because each key carries only half the calls, the session rebuild runs every 2 minutes with 16 underlyings at once. Asking for 2 with only one token set falls back to one key. The setting is read at startup, so restart the backend after changing it. `/api/order-flow/status` reports `keys` and `buildEverySeconds`.

Upstox limits each account, not each token. Two tokens from the same login share one allowance, so a second key only helps when it comes from a second account.

Each session file is written under `backend/data/order_flow/<provider>/<session>/`. `latest.json` is what `/api/order-flow/market` returns. Minute files (`HHMM.json`) are what the 15-minute and 1-hour windows read. Older session directories are deleted when a new session is stored.

The universe is `backend/app/services/order_flow/underlyings.json`. A name is included when it has a symbol and a lot size.

## Futures

`GET /api/order-flow/futures/{symbol}` returns the current session only. For a stock, the provider looks up the front-month future already stored in `futures_oi_daily`, then loads that contract’s 1-minute candles (with open interest) and the previous day’s close and open interest.

Only one futures month is stored per stock, so for stocks the board cannot add later months together, and a roll still looks like falling open interest in the front month.

An NSE index (Nifty, Bank Nifty, Fin Nifty, Midcap Select, Nifty Next 50) has no stored future. The provider reads every listed month from Upstox’s instrument dump (NSE lists three) and returns all of them. The page adds their open interest together, minute by minute, so a roll from this month into the next cancels out. Price is still the near month’s. Each month costs one daily and one intraday call.

Every candle carries high, low and volume as well as close and open interest; the tape’s volume profile reads them.

A futures answer is reused for 60 seconds during the session.

## API

| Method | Path | What it returns |
|---|---|---|
| `GET` | `/api/order-flow/status` | Provider, clock, and the last build |
| `GET` | `/api/order-flow/market` | The latest market file. 503 while the first file is still building |
| `GET` | `/api/order-flow/market/{date}/{HHMM}` | One stored minute, for the 15-minute and 1-hour windows |
| `GET` | `/api/order-flow/futures/{symbol}` | The front-month future for the current session (every listed month for an index) |
| `GET` | `/api/order-flow/tape/{symbol}` | Nifty and Bank Nifty only: delta, the book and the volume profile (below) |

The page needs `UPSTOX_ACCESS_TOKEN` (and `UPSTOX_ACCESS_TOKEN_1` when `UPSTOX_KEYS=2`). Without it the collector records a provider error and the market route stays on the last file, or returns 503 if there is none.

## The index tape (Nifty and Bank Nifty)

Nifty and Bank Nifty get three more readings, taken from order-flow charting: delta, the book and the volume profile. They show in the index’s detail, under **Tape**, and the profile’s three levels are drawn on its chart. They are descriptive. No check, strength, rank or trigger reads them. Each trigger on either index keeps a copy (`context.tape`), so a backtest can show whether they separate winners from losers before any of them gates a trigger.

| Reading | What it is | Source |
|---|---|---|
| Delta 15m | Buy-initiated minus sell-initiated volume of the near-month future over the last 15 sealed minutes, and that as a share of the volume | Live scan feed |
| Cum. delta | Delta added from the first minute the feed saw this session, drawn as a line | Live scan feed |
| Divergence | Over the last 30 minutes the price moved at least 0.05% one way while delta leaned at least 10% of the volume the other: a rise on net selling, or a fall on net buying | Live scan feed |
| Book | Total quantity bid against total offered on the near month, `(bid − offer) ÷ (bid + offer)` | Live scan feed |
| Value area | The near month’s volume profile: point of control (heaviest price bin), and the value area grown from it, the heavier neighbour first, to 70% of the volume. Bins are 5 points on Nifty, 10 on Bank Nifty | Futures candles |

The feed has no aggressor flag. A print at or through the ask counts as bought, at or through the bid as sold, and anything between follows the tick rule. Delta is therefore an estimate, and it misses whatever traded while the socket was down.

### Where the ticks come from

The live scan’s websocket subscribes every listed month of both index futures (6 keys, held back from the cash names’ budget) in full mode. They tick and seal minute bars like any future (`live_scan/state.py`), but are in no pair, so no live-scan board, count or session row sees them. The near month keeps the whole session’s bars.

So delta and the book exist only while the live scan runs. With it stopped, the tape says **No feed** and only the value area shows. If it stops mid-session, the tape says **Feed stopped** and holds its last minute.

The page reads the tape every 30 seconds with the rest of its refresh (Stop and Reload apply). Each read also saves the sealed minutes, at most once a minute, to `backend/data/order_flow_signals/<date>/tape/<SYMBOL>.json` as `[epoch_ms, open, high, low, close, volume, delta, oi]`, merged by minute. A restarted live scan therefore does not lose the earlier minutes, and cumulative delta keeps running from them. As with the trigger log, nothing is saved while the page is closed.

## What the live scan does with the same reading

The live scan does not call `/api/order-flow`. It classifies the front-month future already on its own websocket, in `backend/app/services/live_scan/ranker.py`.

The comparison is the future’s last price against its previous close, and its open interest against the previous open interest. The floors are the daily ones: 0.5% price and 2% open interest. Indexes have no future on this feed, so they get no reading.

On a session call the reading is a label, except for two cases:

- A buy stands aside when the future shows short build-up.
- A sell stands aside when the future shows long build-up.

Short covering, long unwinding, and a neutral reading are written on the reason and do not block the call. In the two days before expiry the near-month change is labelled “rollover week” and is not used as a block, because that drop is usually a roll.

When a plan is first saved, `live_call_journal.fut_quadrant` and `fut_oi_change_pct` keep that moment’s reading. Later ticks do not replace it. The Record table shows the snapshot in the Futures column.

This is thinner than the board. The scan has the front month only, it does not sum later months, and it does not read the option chain. Five live sessions were not enough to show that the extra readings should block a call, which is why they stay labels.

## The trigger log (for backtests)

The notification pane's buy, sell and stale triggers are recorded on the server, so they outlive the browser tab and can be backtested later. Recording happens while the Order Flow page is open: a trigger the page never saw is not logged.

Files, one directory per session under `backend/data/order_flow_signals/` (kept apart from the market files, which are deleted when a new session is stored; these are never deleted):

- `<date>/signals.json`: every trigger of the session, keyed by id (`SYMBOL:zone start`).
- `<date>/candles/<SYMBOL>.json`: that underlying's 1-minute futures candles, `[epoch_ms, close, open_interest]`, so a backtest can walk forward from the trigger without a provider.
- `<date>/tape/<NIFTY|BANKNIFTY>.json`: the index tape minute by minute, with delta (see above).

A trigger record holds:

| Field | Meaning |
|---|---|
| `kind` | `buy` (zone on a bullish stock) or `sell` (bearish) |
| `triggeredAt` | Market time, epoch ms, the zone completed |
| `entryLow`, `entryHigh` | The zone's price band: the entry |
| `stop` | The zone's far edge: low for a buy, high for a sell |
| `target` | First option level past the zone (`R1`/`R2` for a buy, `S1`/`S2` for a sell), or null |
| `state`, `staleAt`, `staleReason`, `outcome`, `exitPrice` | `active` or `stale`; when, why (`target`, `stop`, `side`, `zone`, `replaced`, `aged`) and at what future price it went stale. Stale never reverts |
| `decision`, `decidedAt`, `decidedPrice`, `closedBy`, `hold` | What became of a stale trigger: `closed` (by the board's `call` when it went stale, or by the `stop` or `target` of a continued one), `continued` (with `hold`: the stop and target it is then watched against), or `missed` (first read already stale, never in play). `decisionWhy` holds the reason. Only moves forward: a close is final |
| `recordedAt`, `updatedAt` | Server wall clock when first heard and last changed |
| `context` | The reading that raised it, frozen when first seen: window, floor, build-up, price and open-interest change, strength, rank, checks held, PCR, support and resistance, zone open interest added, and `seenAt` / `seenPrice` (how late the page was to the trigger). On Nifty and Bank Nifty also `tape`: feed state, delta over 15 minutes and its share of volume, share of buying minutes, cumulative delta, divergence, book imbalance, point of control and value area, where the price sat against it, and whether delta leaned the trigger's way |

Endpoints:

| Method | Path | What it does |
|---|---|---|
| `POST` | `/api/order-flow/signals` | `{date, signals: [...]}`: add or update triggers (idempotent by id) |
| `PUT` | `/api/order-flow/signals/{date}/candles/{symbol}` | `{candles: [[at, close, oi], ...]}`: a shorter series never replaces a longer one |
| `GET` | `/api/order-flow/signals/dates` | Sessions with a log, newest first |
| `GET` | `/api/order-flow/signals/{date}?candles=1` | One session's triggers, and their candles with `candles=1` |

A trigger is stale when the side turns, a newer zone replaces it, price breaks the stop or reaches the target, or 60 minutes pass. `triggeredAt` is the zone's own end time, but the page can only act on it when it sees it: for a backtest, enter at `seenAt` / `seenPrice` or later, not at the zone's end. A trigger first seen on a reload is already late by however long the page was closed.

### Close or continue

The board makes this call itself. When a trigger the page was watching goes stale, it is decided on the spot from the reading then, and the row says which and why:

- **Close** takes the exit at the price then.
- **Continue** keeps watching it. After a target, the stop trails to the entry and the next option level ahead becomes the target. After any other reason the original stop stays (none if price is already through it) and the nearest level ahead is the target. A continued trigger closes by itself when price reaches either, and the close is recorded with `closedBy` (`stop` or `target`).

It continues only while the same positions are still being added (long build-up for a buy, short build-up for a sell), at least half the checks hold, and for a target a further level lies ahead (an aged trigger needs only the first two). A stop, a turned side, a lost zone or a replaced zone always closes. A trigger the page first reads already stale was never in play and is `missed`. The reason is stored in `decisionWhy`. This is a reading of the board, not advice.

Triggers logged before this existed have no `outcome` or `decision`.

### Replaying the stored sessions

`npm run order-flow:replay` runs the board's own reading and trigger log (`buildMarketFlow`, `reconcileSignals`) minute by minute over every stored session, once for each combination of move floor, zone span and stale timer, and scores each trigger as a trade. A trade enters at the future's price the minute it is first read and exits at the board's decision price, or at the last candle if it is still open. Flags: `--sessions`, `--floors`, `--spans`, `--stale` (comma lists) and `--include-partial`. The report and the trades go to `backend/data/order_flow_replay/`.

The futures candles come from the trigger log. The minute bars in `trading.db` carry no open interest, so they cannot stand in. Each future's previous close and open interest are backed out of the logged triggers' readings. A session where fewer than 90% of stocks have them is skipped: 26 Nov, logged before readings were stored, is skipped for this reason. Spot and option levels come from the session's market files when they are still on disk (only the latest session's are). Otherwise they come from each stock's logged readings, and the option-writers check is left unmeasured. With the live settings the replay raises every trigger the board logged, plus the zones the page never saw because it was closed or between reads.

The zone span (`zoneSpanMinutes` on `buildMarketFlow`) and the stale timer and log size (`staleAfterMinutes`, `maxSignals` on `reconcileSignals`) are options only for the replay. The board runs on the defaults.

### The backtest (fills, costs, attribution, out-of-sample checks)

`npm run order-flow:export` replays the board at the live settings minute by minute in strict point-in-time mode. Before a stock's first logged reading it has no option levels, and before a session's first stored market file the minute is skipped. Each trigger's full reading is frozen at the minute it is raised, and the result goes to `backend/data/order_flow_backtest/triggers.jsonl`, with the board's breadth per minute in `breadth.json`. `npm run order-flow:backtest` then runs three scripts in `backend/scripts/`:

- `backtest_order_flow.py` trades every trigger as one lot. It fills on the close of the bar after the read and pays slippage, half the spread, and NSE futures charges (all are flags). It exits on the board's decision, at square-off (15:20), or at the session's last stored bar. Each trade goes to `backtest_trades.csv` with its R, MFE and MAE, and its entry features computed from bars closed by then.
- `analyze_backtest.py` writes `backtest_report.md`: the core metrics, winners against losers by time of day, entry feature, regime and excursion, and the failure modes ranked by what they cost.
- `validate_order_flow_enhancements.py` writes `enhancement_report.md`. It tests candidate rule changes on a chronological 70/30 split and walk-forward by session, and checks whether any edge is left before costs.

The stored bars carry close and open interest only, so order-book delta, bid-ask imbalance, volume and VWAP are not measured, except on Nifty and Bank Nifty triggers, whose `context.tape` and tape files carry delta, the book and the value area from the day the tape was added. Scoring a whole session needs the page open for all of it: the candles end where it was closed.
