# Order Flow backtest: success and failure attribution

Sessions: 2026-11-27, 2026-11-30, 2026-12-01, 2026-12-02 (4728 trades, one lot each). Triggers from the board's own code at the live settings (floor 0.5 %, zone 15 min, stale 60 min), replayed point in time; fills on the close of the bar after the read, 1 bp slippage and 1 bp half-spread a side, NSE futures charges. R is net P&L over the distance from the fill to the board's stop (floored at 10 bp).

**Read with care.** Four sessions, one of them still in progress, all in one week: every pattern below is a hypothesis for Phase 3 to test out of sample, not a finding. Option levels on the first three sessions come from the board's logged readings, not from market files, so the option-writers check is unmeasured there. The stored bars have no volume, trades or quotes, so order-book delta, bid-ask imbalance, absorption, volume spikes and VWAP cannot be measured; ATR and volatility are from 1-minute closes.

## 1. Core performance

| Set | Trades | Win % | PF | Exp. ₹ | Exp. R | Median R | Net ₹ | Gross ₹ | Charges ₹ | Max DD ₹ | Max DD R | Equity R² | Longest losing run | Sessions > 0 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| All | 4728 | 27.2 | 0.50 | -529 | -0.222 | -0.181 | -2,499,178 | -1,387,566 | 1,111,612 | -2,574,569 | -1095.2 | 0.99 | 33 | 0/4 |
| 2026-11-27 | 1429 | 26.2 | 0.54 | -494 | -0.238 | -0.180 | -705,771 | -365,415 | 340,356 | -881,660 | -376.7 | 0.97 | 23 | 0/1 |
| 2026-11-30 | 1627 | 27.2 | 0.50 | -501 | -0.242 | -0.201 | -815,395 | -432,837 | 382,557 | -979,535 | -444.5 | 0.97 | 21 | 0/1 |
| 2026-12-01 | 1050 | 25.6 | 0.47 | -667 | -0.231 | -0.192 | -700,739 | -451,876 | 248,864 | -791,558 | -273.3 | 0.98 | 34 | 0/1 |
| 2026-12-02 | 622 | 32.6 | 0.46 | -446 | -0.121 | -0.116 | -277,274 | -137,438 | 139,835 | -344,407 | -113.7 | 0.92 | 23 | 0/1 |
| Buys | 2999 | 25.9 | 0.46 | -606 | -0.253 | -0.192 | -1,817,823 | -1,106,641 | 711,182 | -1,841,036 | -767.0 | 0.98 | 32 | 0/4 |
| Sells | 1729 | 29.5 | 0.58 | -394 | -0.168 | -0.163 | -681,356 | -280,926 | 400,430 | -745,182 | -331.9 | 0.91 | 29 | 0/4 |

Costs: the average round trip pays 0.034 % in charges, plus 4 bp of spread and slippage (already inside gross). Before charges the average trade made -0.040 %; before spread and slippage too, +0.000 %.

## 2. Winners against losers

### Excursions

| | Trades | Avg R | Avg MFE R | Avg MAE R | Median hold min | MFE in first 5 bars R | MAE in first 5 bars R |
|---|---:|---:|---:|---:|---:|---:|---:|
| Winners | 1288 | +0.63 | 0.95 | -0.15 | 3 | 0.48 | -0.12 |
| Losers | 3440 | -0.54 | 0.09 | -0.46 | 2 | 0.04 | -0.33 |

### Time of day (minute the trigger was read, IST)

| Bucket | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 09:15–09:45 opening | 1556 | 33 | 0.58 | -0.162 | -504 | -784,289 | 0.35 | -0.37 | 0/4 |
| 09:45–11:00 morning | 1527 | 27 | 0.53 | -0.218 | -492 | -751,565 | 0.32 | -0.37 | 0/4 |
| 11:00–13:30 midday | 748 | 24 | 0.46 | -0.219 | -588 | -440,190 | 0.41 | -0.40 | 0/3 |
| 13:30–14:30 afternoon | 312 | 23 | 0.36 | -0.313 | -519 | -162,028 | 0.29 | -0.44 | 0/3 |
| 14:30–15:30 closing | 585 | 18 | 0.19 | -0.351 | -617 | -361,106 | 0.16 | -0.35 | 0/3 |

### How it ended

| Exit | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| board_close:aged | 55 | 69 | 3.74 | +0.875 | +1,624 | +89,305 | 1.80 | -0.40 | 3/3 |
| board_close:replaced | 2997 | 30 | 0.66 | -0.072 | -223 | -669,569 | 0.20 | -0.18 | 0/4 |
| board_close:side | 651 | 10 | 0.04 | -0.557 | -1,641 | -1,068,084 | 0.13 | -0.54 | 0/4 |
| board_close:stop | 428 | 5 | 0.01 | -1.372 | -2,539 | -1,086,518 | 0.27 | -1.32 | 0/4 |
| board_close:zone | 165 | 29 | 0.50 | -0.389 | -662 | -109,193 | 0.38 | -0.58 | 0/4 |
| continued_stop | 67 | 0 | 0.00 | -1.243 | -5,402 | -361,947 | 1.27 | -1.21 | 0/3 |
| data_end | 272 | 57 | 3.45 | +0.495 | +1,639 | +445,897 | 1.19 | -0.36 | 4/4 |
| square_off | 76 | 50 | 4.77 | +0.586 | +2,093 | +159,056 | 1.35 | -0.41 | 1/1 |

### Holding time (minutes)

| Hold | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ≤1 | 2129 | 21 | 0.22 | -0.198 | -536 | -1,141,405 | 0.06 | -0.16 | 0/4 |
| 2–3 | 999 | 24 | 0.28 | -0.356 | -689 | -687,946 | 0.13 | -0.40 | 0/4 |
| 4–10 | 708 | 29 | 0.35 | -0.442 | -916 | -648,408 | 0.33 | -0.61 | 0/4 |
| 11–30 | 436 | 38 | 0.62 | -0.210 | -626 | -272,848 | 0.81 | -0.68 | 1/4 |
| 31–60 | 198 | 40 | 0.67 | -0.071 | -612 | -121,102 | 0.95 | -0.69 | 2/4 |
| >60 | 258 | 55 | 1.76 | +0.562 | +1,444 | +372,530 | 1.92 | -0.65 | 3/3 |

### Entry features: which carry edge

Rank correlation (Spearman) of each feature with R, across all trades and within each session. A feature is marked **consistent** when its correlation has the same sign in every session and is at least 0.05 overall; the rest are indistinguishable from noise on this sample. Q1 and Q5 are the lowest and highest fifth.

| Feature | n | ρ with R | Same sign, sessions | Q1 exp. R | Q5 exp. R | Q5 − Q1 | Consistent |
|---|---:|---:|---:|---:|---:|---:|:---:|
| Distance to stop, % (`stop_dist_pct`) | 4728 | +0.314 | 4/4 | -0.499 | -0.042 | +0.457 | **yes** |
| Zone width, % of price (`zone_width_pct`) | 4728 | +0.278 | 4/4 | -0.398 | -0.047 | +0.350 | **yes** |
| Last 15 bars' move, trade's way, % (`ret15_dir_pct`) | 4257 | +0.264 | 4/4 | -0.422 | -0.080 | +0.341 | **yes** |
| Last-15-min move, trade's way, % (`quarter_change_dir_pct`) | 4283 | +0.263 | 4/4 | -0.421 | -0.080 | +0.341 | **yes** |
| Distance to stop, in ATR(14) of 1-min closes (`stop_dist_atr`) | 4728 | +0.232 | 4/4 | -0.418 | -0.097 | +0.321 | **yes** |
| Target distance ÷ stop distance (`reward_risk`) | 2824 | -0.228 | 4/4 | -0.117 | -0.493 | -0.376 | **yes** |
| ATR(14) of 1-min closes, % of price (`atr14_pct`) | 4728 | +0.188 | 4/4 | -0.410 | -0.108 | +0.302 | **yes** |
| Realised vol, 30 × 1-min returns, % (`rv30_pct`) | 4537 | +0.185 | 4/4 | -0.370 | -0.106 | +0.264 | **yes** |
| Last-hour move, trade's way, % (`hour_change_dir_pct`) | 2207 | +0.157 | 3/3 | -0.305 | -0.195 | +0.110 | **yes** |
| Efficiency ratio, last 30 bars (1 = straight line) (`er30`) | 4728 | +0.143 | 4/4 | -0.361 | -0.129 | +0.232 | **yes** |
| Move since the session's first bar, trade's way, % (`ret_open_dir_pct`) | 4728 | +0.117 | 4/4 | -0.334 | -0.125 | +0.209 | **yes** |
| Distance from the day's extreme the trade's way, % (`from_extreme_pct`) | 4728 | -0.106 | 4/4 | -0.164 | -0.265 | -0.101 | **yes** |
| Board strength (0–1) (`strength`) | 4728 | +0.099 | 4/4 | -0.262 | -0.155 | +0.107 | **yes** |
| Rank on its side ÷ side size (low = leader) (`rank_share`) | 4728 | -0.092 | 4/4 | -0.153 | -0.251 | -0.097 | **yes** |
| Put-call open-interest ratio (`pcr`) | 2840 | -0.090 | 0/1 | -0.130 | +0.064 | +0.195 |  |
| Price past the zone when read, % (chasing > 0) (`entry_past_zone_pct`) | 4728 | +0.074 | 4/4 | -0.229 | -0.116 | +0.113 | **yes** |
| Day move of the future, % (size) (`change_abs_pct`) | 4728 | +0.069 | 4/4 | -0.240 | -0.202 | +0.038 | **yes** |
| Share of checks held (`checks_share`) | 4728 | +0.027 | 2/4 | -0.212 | -0.210 | +0.003 |  |
| Minutes from the zone's end to the read (`lag_min`) | 4728 | +0.026 | 3/4 | -0.222 | -0.222 | +0.000 |  |
| Open interest over the last 15 bars, % (`oi15_pct`) | 4257 | +0.025 | 3/4 | -0.218 | -0.197 | +0.022 |  |
| Last-15-min open-interest change, % (`quarter_oi_change_pct`) | 4283 | +0.024 | 3/4 | -0.218 | -0.197 | +0.022 |  |
| Board breadth, trade's way ((bulls − bears) ÷ measured) (`breadth_bias_dir`) | 4728 | +0.023 | 2/4 | -0.250 | -0.161 | +0.090 |  |
| Day open-interest change, % (`oi_change_pct`) | 4728 | +0.016 | 3/4 | -0.263 | -0.197 | +0.066 |  |
| Median futures move, trade's way, % (`market_median_dir_pct`) | 4728 | -0.014 | 4/4 | -0.245 | -0.271 | -0.026 |  |
| Open interest added in the zone, units (`zone_oi_added`) | 4728 | -0.013 | 2/4 | -0.163 | -0.254 | -0.091 |  |
| Sector median move, trade's way, % (`sector_change_dir_pct`) | 4728 | -0.006 | 3/4 | -0.230 | -0.208 | +0.021 |  |

#### Distance to stop, %

| Distance to stop, % | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q1 [0.00443, 0.222] | 946 | 21 | 0.34 | -0.499 | -598 | -565,687 | 0.58 | -0.70 | 0/4 |
| Q2 [0.222, 0.363] | 945 | 24 | 0.38 | -0.266 | -592 | -559,840 | 0.37 | -0.43 | 0/4 |
| Q3 [0.363, 0.539] | 946 | 27 | 0.49 | -0.194 | -521 | -492,522 | 0.26 | -0.34 | 0/4 |
| Q4 [0.539, 0.835] | 945 | 30 | 0.51 | -0.110 | -548 | -517,687 | 0.23 | -0.25 | 0/4 |
| Q5 [0.835, 4.44] | 946 | 34 | 0.70 | -0.042 | -384 | -363,443 | 0.17 | -0.17 | 0/4 |

#### Zone width, % of price

| Zone width, % of price | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q1 [0.00551, 0.292] | 946 | 22 | 0.41 | -0.398 | -504 | -477,065 | 0.49 | -0.59 | 0/4 |
| Q2 [0.292, 0.438] | 945 | 24 | 0.39 | -0.324 | -592 | -559,132 | 0.35 | -0.45 | 0/4 |
| Q3 [0.438, 0.609] | 946 | 28 | 0.50 | -0.209 | -517 | -489,078 | 0.32 | -0.37 | 0/4 |
| Q4 [0.609, 0.902] | 945 | 30 | 0.52 | -0.132 | -506 | -478,209 | 0.23 | -0.26 | 0/4 |
| Q5 [0.902, 4.44] | 946 | 33 | 0.61 | -0.047 | -524 | -495,695 | 0.22 | -0.20 | 0/4 |

#### Last 15 bars' move, trade's way, %

| Last 15 bars' move, trade's way, % | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q1 [-0.518, 0.108] | 852 | 24 | 0.35 | -0.422 | -613 | -522,512 | 0.48 | -0.60 | 0/4 |
| Q2 [0.108, 0.261] | 851 | 24 | 0.45 | -0.294 | -471 | -400,982 | 0.39 | -0.45 | 0/4 |
| Q3 [0.261, 0.444] | 851 | 24 | 0.36 | -0.199 | -602 | -512,550 | 0.28 | -0.33 | 0/4 |
| Q4 [0.444, 0.758] | 851 | 28 | 0.57 | -0.119 | -432 | -367,764 | 0.23 | -0.25 | 0/4 |
| Q5 [0.758, 4.38] | 852 | 32 | 0.54 | -0.080 | -608 | -518,080 | 0.14 | -0.18 | 0/4 |

#### Last-15-min move, trade's way, %

| Last-15-min move, trade's way, % | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q1 [-0.518, 0.107] | 857 | 24 | 0.35 | -0.421 | -616 | -527,880 | 0.48 | -0.60 | 0/4 |
| Q2 [0.107, 0.26] | 856 | 24 | 0.45 | -0.292 | -472 | -404,195 | 0.39 | -0.45 | 0/4 |
| Q3 [0.26, 0.444] | 857 | 24 | 0.38 | -0.199 | -591 | -506,592 | 0.28 | -0.33 | 0/4 |
| Q4 [0.444, 0.758] | 856 | 28 | 0.56 | -0.120 | -436 | -373,194 | 0.23 | -0.25 | 0/4 |
| Q5 [0.758, 4.38] | 857 | 32 | 0.54 | -0.080 | -607 | -519,925 | 0.14 | -0.18 | 0/4 |

#### Distance to stop, in ATR(14) of 1-min closes

| Distance to stop, in ATR(14) of 1-min closes | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q1 [0.0488, 3.09] | 946 | 26 | 0.52 | -0.418 | -573 | -542,153 | 0.64 | -0.70 | 0/4 |
| Q2 [3.09, 4.74] | 945 | 27 | 0.42 | -0.276 | -614 | -580,140 | 0.35 | -0.44 | 0/4 |
| Q3 [4.74, 6.36] | 946 | 27 | 0.49 | -0.165 | -501 | -474,299 | 0.27 | -0.31 | 0/4 |
| Q4 [6.36, 8.35] | 945 | 28 | 0.52 | -0.155 | -499 | -471,657 | 0.22 | -0.27 | 0/4 |
| Q5 [8.35, 37.7] | 946 | 28 | 0.54 | -0.097 | -456 | -430,928 | 0.13 | -0.17 | 0/4 |

#### Target distance ÷ stop distance

| Target distance ÷ stop distance | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q1 [0.00378, 3] | 565 | 29 | 0.47 | -0.117 | -633 | -357,728 | 0.21 | -0.24 | 0/4 |
| Q2 [3, 6.46] | 565 | 29 | 0.49 | -0.120 | -505 | -285,310 | 0.26 | -0.27 | 0/4 |
| Q3 [6.46, 12.4] | 564 | 27 | 0.62 | -0.155 | -305 | -171,909 | 0.32 | -0.32 | 0/4 |
| Q4 [12.4, 23.8] | 565 | 27 | 0.48 | -0.258 | -439 | -247,884 | 0.38 | -0.41 | 0/4 |
| Q5 [23.8, 2.04e+03] | 565 | 19 | 0.25 | -0.493 | -767 | -433,429 | 0.43 | -0.64 | 0/4 |

#### ATR(14) of 1-min closes, % of price

| ATR(14) of 1-min closes, % of price | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q1 [0.00457, 0.0511] | 946 | 19 | 0.32 | -0.410 | -540 | -510,845 | 0.32 | -0.48 | 0/4 |
| Q2 [0.0511, 0.072] | 945 | 25 | 0.49 | -0.193 | -441 | -416,488 | 0.40 | -0.40 | 1/4 |
| Q3 [0.072, 0.0975] | 946 | 28 | 0.34 | -0.267 | -662 | -626,269 | 0.27 | -0.38 | 0/4 |
| Q4 [0.0975, 0.136] | 945 | 31 | 0.59 | -0.133 | -433 | -408,732 | 0.29 | -0.31 | 0/4 |
| Q5 [0.136, 1.14] | 946 | 34 | 0.64 | -0.108 | -567 | -536,844 | 0.33 | -0.32 | 0/4 |

#### Realised vol, 30 × 1-min returns, %

| Realised vol, 30 × 1-min returns, % | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Q1 [0.0232, 0.0718] | 908 | 20 | 0.38 | -0.370 | -485 | -440,296 | 0.29 | -0.44 | 0/4 |
| Q2 [0.0718, 0.0979] | 907 | 23 | 0.45 | -0.238 | -453 | -410,802 | 0.36 | -0.39 | 0/4 |
| Q3 [0.0979, 0.129] | 907 | 29 | 0.43 | -0.209 | -558 | -505,670 | 0.33 | -0.36 | 0/4 |
| Q4 [0.129, 0.177] | 907 | 30 | 0.55 | -0.158 | -523 | -474,459 | 0.28 | -0.33 | 0/4 |
| Q5 [0.177, 1.14] | 908 | 34 | 0.56 | -0.106 | -627 | -569,351 | 0.28 | -0.29 | 0/4 |

### Categorical features

#### Side

| Side | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| buy | 2999 | 26 | 0.46 | -0.253 | -606 | -1,817,823 | 0.32 | -0.40 | 0/4 |
| sell | 1729 | 29 | 0.58 | -0.168 | -394 | -681,356 | 0.32 | -0.33 | 0/4 |

#### Build-up at the trigger

| Build-up at the trigger | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| LONG_BUILD | 2504 | 26 | 0.48 | -0.248 | -591 | -1,479,680 | 0.32 | -0.39 | 0/4 |
| LONG_UNWIND | 157 | 27 | 0.52 | -0.165 | -339 | -53,159 | 0.24 | -0.26 | 0/4 |
| NEUTRAL | 18 | 11 | 0.20 | -0.485 | -834 | -15,017 | 0.18 | -0.51 | 1/4 |
| SHORT_BUILD | 1568 | 30 | 0.58 | -0.168 | -400 | -627,262 | 0.33 | -0.34 | 0/4 |
| SHORT_COVER | 481 | 27 | 0.37 | -0.273 | -674 | -324,060 | 0.37 | -0.48 | 0/4 |

#### Checks held (count)

| Checks held (count) | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 246 | 28 | 0.53 | -0.232 | -643 | -158,061 | 0.36 | -0.43 | 0/4 |
| 2 | 1282 | 28 | 0.53 | -0.206 | -536 | -686,535 | 0.36 | -0.38 | 0/4 |
| 3 | 1932 | 28 | 0.51 | -0.237 | -515 | -994,942 | 0.32 | -0.38 | 0/4 |
| 4 | 1256 | 25 | 0.46 | -0.213 | -515 | -646,663 | 0.29 | -0.35 | 0/4 |

#### A featured card on the board

| A featured card on the board | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| False | 4474 | 27 | 0.49 | -0.227 | -526 | -2,353,163 | 0.33 | -0.38 | 0/4 |
| True | 254 | 34 | 0.64 | -0.138 | -575 | -146,015 | 0.26 | -0.31 | 0/4 |

#### Has an option-level target

| Has an option-level target | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| False | 1904 | 29 | 0.56 | -0.212 | -527 | -1,002,919 | 0.33 | -0.38 | 0/3 |
| True | 2824 | 26 | 0.45 | -0.229 | -530 | -1,496,259 | 0.32 | -0.37 | 0/4 |

#### Sector leans the trade's way (1) / against (0)

| Sector leans the trade's way (1) / against (0) | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.0 | 352 | 26 | 0.64 | -0.201 | -367 | -129,332 | 0.28 | -0.33 | 0/4 |
| 1.0 | 3227 | 27 | 0.47 | -0.224 | -541 | -1,745,870 | 0.33 | -0.38 | 0/4 |
| nan | 1149 | 28 | 0.53 | -0.223 | -543 | -623,976 | 0.31 | -0.38 | 0/4 |

#### Check: positions opened with the move

| Check: positions opened with the move | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 656 | 27 | 0.39 | -0.253 | -598 | -392,236 | 0.34 | -0.43 | 0/4 |
| 1 | 4072 | 27 | 0.52 | -0.217 | -517 | -2,106,942 | 0.32 | -0.37 | 0/4 |

#### Check: spot moved the same way

| Check: spot moved the same way | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 663 | 25 | 0.48 | -0.258 | -588 | -389,928 | 0.35 | -0.39 | 0/4 |
| 1 | 4065 | 28 | 0.50 | -0.216 | -519 | -2,109,250 | 0.32 | -0.37 | 0/4 |

#### Check: last hour agrees

| Check: last hour agrees | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.0 | 354 | 25 | 0.52 | -0.289 | -405 | -143,232 | 0.48 | -0.48 | 0/3 |
| 1.0 | 1853 | 23 | 0.46 | -0.264 | -523 | -969,474 | 0.28 | -0.38 | 0/3 |
| nan | 2521 | 31 | 0.52 | -0.182 | -550 | -1,386,472 | 0.33 | -0.36 | 0/4 |

#### Check: option writers agree

| Check: option writers agree | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.0 | 169 | 33 | 0.40 | -0.147 | -619 | -104,537 | 0.33 | -0.33 | 0/1 |
| 1.0 | 453 | 32 | 0.49 | -0.112 | -381 | -172,737 | 0.29 | -0.28 | 0/1 |
| nan | 4106 | 26 | 0.50 | -0.237 | -541 | -2,221,905 | 0.33 | -0.39 | 0/3 |

#### Check: sector agrees

| Check: sector agrees | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.0 | 1479 | 27 | 0.56 | -0.219 | -495 | -732,824 | 0.31 | -0.37 | 0/4 |
| 1.0 | 3187 | 27 | 0.47 | -0.227 | -547 | -1,744,207 | 0.33 | -0.38 | 0/4 |
| nan | 62 | 26 | 0.65 | -0.054 | -357 | -22,147 | 0.27 | -0.28 | 1/4 |

### Market regime

Trend is the board's breadth at the trigger, signed the trade's way: with the tape (≥ +0.2), against (≤ −0.2), or mixed. The stock's own trend is the 30-bar efficiency ratio (≥ 0.35 trending). Volatility is the 30-bar realised vol, high when above the median of all trades.

| Market trend | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| against the tape | 545 | 30 | 0.58 | -0.206 | -441 | -240,469 | 0.30 | -0.34 | 0/4 |
| mixed | 1176 | 25 | 0.54 | -0.231 | -534 | -627,664 | 0.36 | -0.41 | 0/2 |
| with the tape | 3007 | 28 | 0.47 | -0.222 | -542 | -1,631,045 | 0.31 | -0.37 | 0/4 |

| Stock trend · volatility | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| stock ranging · high vol | 1455 | 30 | 0.47 | -0.183 | -621 | -903,451 | 0.33 | -0.37 | 0/4 |
| stock ranging · low vol | 1664 | 23 | 0.41 | -0.328 | -486 | -808,820 | 0.36 | -0.45 | 0/4 |
| stock trending · high vol | 813 | 31 | 0.63 | -0.082 | -501 | -407,448 | 0.23 | -0.25 | 0/4 |
| stock trending · low vol | 796 | 27 | 0.52 | -0.217 | -477 | -379,460 | 0.32 | -0.37 | 1/4 |

### Entry against exit (MFE / MAE)

| Diagnosis | Trades | Win % | PF | Exp. R | Exp. ₹ | Net ₹ | Avg MFE R | Avg MAE R | Sessions > 0 R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| bad entry (−0.5 R within 5 bars, MFE < 0.25 R) | 591 | 0 | 0.00 | -1.303 | -2,395 | -1,415,636 | -0.07 | -1.16 | 0/4 |
| flat loser (never moved: costs) | 2252 | 0 | 0.00 | -0.241 | -880 | -1,982,775 | -0.01 | -0.15 | 0/4 |
| good entry, bad exit (MFE ≥ 1 R, closed ≤ 0) | 97 | 0 | 0.00 | -1.143 | -1,961 | -190,220 | 1.99 | -1.10 | 0/4 |
| other | 500 | 0 | 0.00 | -0.881 | -2,812 | -1,406,130 | 0.33 | -0.89 | 0/4 |
| winner | 1288 | 100 | ∞ | +0.633 | +1,938 | +2,495,582 | 0.95 | -0.15 | 4/4 |

## 3. Top failure modes

Ranked by the net rupees the trades in each pattern lost. Patterns overlap, so the rows do not add up to the total.

| # | Pattern | Trades | % of all | Loss rate % | Net ₹ | Losers' drag ₹ | Charges ₹ | Exp. R | Exp. R of the rest |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | Stopped at the zone's far edge | 495 | 10 | 95 | -1,448,465 | -1,461,499 | 117,253 | -1.355 | -0.090 |
| 2 | Bad entry: −0.5 R or worse within 5 bars and never +0.25 R | 593 | 13 | 100 | -1,415,322 | -1,415,636 | 139,901 | -1.298 | -0.068 |
| 3 | Churn: a newer zone replaces the trigger within 3 minutes and the board closes it; the new zone reopens the same side | 2458 | 52 | 76 | -1,171,768 | -1,675,816 | 577,716 | -0.164 | -0.285 |
| 4 | Side turned: the move fell back inside the 0.5 % floor and the board closed it | 651 | 14 | 90 | -1,068,084 | -1,111,892 | 154,379 | -0.557 | -0.169 |
| 5 | Late session: read at or after 14:30 | 585 | 12 | 82 | -361,106 | -444,586 | 137,182 | -0.351 | -0.204 |
| 6 | Against the tape: board breadth leans 20 %+ the other way | 545 | 12 | 70 | -240,469 | -573,591 | 126,782 | -0.206 | -0.224 |
| 7 | Good entry, bad exit: reached +1 R and closed at or below 0 | 97 | 2 | 100 | -190,220 | -190,220 | 22,437 | -1.143 | -0.203 |
| 8 | Chasing: read in the top fifth of distance past the zone | 263 | 6 | 77 | -129,836 | -309,400 | 62,058 | -0.116 | -0.228 |

1. **Stopped at the zone's far edge.** Price closed through the stop.
2. **Bad entry.** The trade was wrong from the fill: a false or exhausted signal.
3. **Churn.** The board treats every larger open-interest stretch as a new trigger and closes the old one, so one move is traded as many 1–3 minute round trips: the spread, slippage and charges are paid each time for no change of view.
4. **Side turned.** A trigger raised when the day move barely cleared the floor; a small pull-back flips it to rangebound.
5. **Late session.** Little time left, and the closing hour's flows.
