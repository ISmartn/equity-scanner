# Order Flow: candidate upgrades, in and out of sample

In sample: signals before 01 Dec 09:37 IST (70 % of the baseline's trades). Out of sample: the rest (01 Dec 09:37 to the end of 2026-12-02, a session still in progress when exported). Same fills and costs as the backtest. Walk-forward: train on every earlier session, test on the next.

## In sample

| Variant | Trades | Win % | PF | Exp. ₹ | Exp. R | Net ₹ | Max DD ₹ |
|---|---:|---:|---:|---:|---:|---:|---:|
| Baseline (the board as it runs) | 3300 | 26.9 | 0.53 | -509 | -0.232 | -1,680,636 | -1,712,855 |
| E1 roll a replaced zone | 1256 | 26.6 | 0.70 | -478 | -0.274 | -600,951 | -745,597 |
| E2 stop ≥ k × ATR (k fit in sample) (k = 3.0) | 2594 | 26.9 | 0.52 | -496 | -0.177 | -1,286,656 | -1,286,619 |
| E3 no entries from 14:30 | 2789 | 28.4 | 0.57 | -494 | -0.209 | -1,378,463 | -1,432,315 |
| E4 last 15 bars the trade's way | 2694 | 26.4 | 0.49 | -519 | -0.214 | -1,397,351 | -1,399,155 |
| E5 breakeven stop at +1 R | 3300 | 26.7 | 0.51 | -517 | -0.236 | -1,706,091 | -1,737,354 |
| Survivors combined: E2 + E3 + E4 (k = 3.0) | 1974 | 28.1 | 0.55 | -490 | -0.150 | -966,281 | -993,583 |
| All five combined (k = 3.0) | 686 | 23.9 | 0.68 | -564 | -0.208 | -387,166 | -538,544 |

## Out of sample

| Variant | Trades | Win % | PF | Exp. ₹ | Exp. R | Net ₹ | Max DD ₹ |
|---|---:|---:|---:|---:|---:|---:|---:|
| Baseline (the board as it runs) | 1428 | 27.9 | 0.43 | -573 | -0.199 | -818,542 | -892,732 |
| E1 roll a replaced zone | 509 | 31.2 | 0.56 | -705 | -0.240 | -358,785 | -504,671 |
| E2 stop ≥ k × ATR (k fit in sample) (k = 3.0) | 1241 | 28.6 | 0.45 | -544 | -0.158 | -675,323 | -727,948 |
| E3 no entries from 14:30 | 1354 | 28.9 | 0.45 | -561 | -0.194 | -759,610 | -835,607 |
| E4 last 15 bars the trade's way | 1232 | 27.4 | 0.45 | -544 | -0.184 | -669,697 | -713,186 |
| E5 breakeven stop at +1 R | 1428 | 27.9 | 0.43 | -566 | -0.195 | -808,097 | -881,222 |
| Survivors combined: E2 + E3 + E4 (k = 3.0) | 1039 | 28.7 | 0.47 | -514 | -0.152 | -533,820 | -558,231 |
| All five combined (k = 3.0) | 383 | 32.6 | 0.67 | -475 | -0.156 | -181,794 | -312,880 |

## Walk-forward: expectancy in R per test session (trades)

| Variant | 2026-11-30 | 2026-12-01 | 2026-12-02 | Beats baseline | Survives |
|---|---:|---:|---:|---:|:---:|
| Baseline (the board as it runs) | -0.242 (1627) | -0.231 (1050) | -0.121 (622) | — |  |
| E1 roll a replaced zone | -0.298 (549) | -0.287 (433) | -0.117 (227) | 1/3 | no |
| E2 stop ≥ k × ATR (k fit in sample) | -0.187 (1268) k=3.0 | -0.183 (871) k=3.0 | -0.094 (534) k=3.0 | 3/3 | **yes** |
| E3 no entries from 14:30 | -0.216 (1276) | -0.226 (976) | -0.121 (622) | 2/3 | **yes** |
| E4 last 15 bars the trade's way | -0.218 (1361) | -0.236 (877) | -0.084 (470) | 2/3 | **yes** |
| E5 breakeven stop at +1 R | -0.241 (1627) | -0.226 (1050) | -0.119 (622) | 3/3 | no |
| Survivors combined: E2 + E3 + E4 | -0.143 (917) k=3.0 | -0.202 (722) k=3.0 | -0.083 (419) k=3.0 | 3/3 | **yes** |
| All five combined | -0.186 (305) k=3.0 | -0.291 (279) k=3.0 | +0.043 (147) k=3.0 | 2/3 | **yes** |

## Out of sample, per trade in % of the price: is there edge before costs?

R divides by the stop distance, so a filter that drops tight stops improves R by construction. These columns do not: the average trade's net % after everything, after spread and slippage only, and before any friction.

| Variant | Trades | Net % | After spread and slippage % | Before costs % | Median hold min |
|---|---:|---:|---:|---:|---:|
| Baseline (the board as it runs) | 1428 | -0.0772 | -0.0434 | -0.0034 | 2 |
| E1 roll a replaced zone | 509 | -0.0828 | -0.0492 | -0.0092 | 15 |
| E2 stop ≥ k × ATR (k fit in sample) | 1241 | -0.0750 | -0.0412 | -0.0012 | 2 |
| E3 no entries from 14:30 | 1354 | -0.0763 | -0.0424 | -0.0024 | 2 |
| E4 last 15 bars the trade's way | 1232 | -0.0750 | -0.0412 | -0.0012 | 2 |
| E5 breakeven stop at +1 R | 1428 | -0.0752 | -0.0414 | -0.0014 | 2 |
| Survivors combined: E2 + E3 + E4 | 1039 | -0.0735 | -0.0396 | +0.0004 | 2 |
| All five combined | 383 | -0.0561 | -0.0224 | +0.0176 | 17 |

