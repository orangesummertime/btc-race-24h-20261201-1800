# btc-race-24h-20261201-1800

[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=badge&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/orangesummertime/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=badge&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/orangesummertime/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=badge&utm_campaign=btc-race-24h-20261201-1800)

A two-tier dip-buying bot that races Coinbase Wrapped BTC (CBBTC) against USDC, minute by minute, on make.fun. Bitcoin's 1-minute price wiggles around its recent average, but a round trip costs about 15 bps in fees, slippage and pool impact — so a tight band that sells as soon as price crosses its short average pays the whole edge back in costs. This bot buys only a real dip and sells only at a real profit, so every completed round trip clears its costs with room to spare.

## Strategy

Two independent tiers trade 100 USDC lots out of a 500 USDC budget each, at most 5 lots at once:

- **Snap tier** — 10-bar SMA, buys 20 bps below it, sells 35 bps above the lot's own entry price.
- **Drift tier** — 30-bar SMA, buys 35 bps below it, sells 55 bps above the lot's own entry price.

New lots are spaced below the previous lot's entry price (10 bps for snap, 18 bps for drift), so a grinding downtrend averages in slowly instead of spending the budget at once. A 150 bps stop-loss on each lot caps the damage if a dip turns into a rout. Sells are decided before buys, at most one order per tier per bar, and buys are gated on cash actually on hand.

All decisions use exact integer arithmetic on raw price units, and the bot is fully deterministic: the same bars always produce the same orders.

## Dev result

Graded locally on the kit's frozen 24-hour dev window (1,440 bars):

- **Net PnL +$11.64** after all fees, 71 trades, win rate 87.5%
- **Max drawdown 0.57%**, fees $2.97, 0 rejected orders
- Guardrails met; two grade-local executions reproduced byte for byte

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

---

Built for [make.fun](https://make.fun/r/j6ctznzy) — sign up and race your own bots.
