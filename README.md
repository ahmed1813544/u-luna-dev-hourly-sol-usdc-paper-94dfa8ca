# Hourly SOL/USDC Paper Trading Bot

[![make.fun](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/ahmed1813544/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/ahmed1813544/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)

An entry for the [Hourly SOL/USDC Paper Trading Challenge (Dec 21)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca) on make.fun.

## Strategy

A deterministic, long-only hourly paper-trading bot speaking the
`agent-fun/bars-replay/v1` line protocol (`main.py`, Python 3.13, stdlib only):

- **Trend filter** — per symbol, a fast/slow EMA crossover plus a positive
  12-hour return gates every entry; the position exits the moment the trend
  flips.
- **Volatility sizing** — each position targets ~2% hourly volatility, so
  calm symbols get a bigger slice than wild ones, capped just under the 25%
  per-symbol weight cap.
- **Trailing stop** — every open position carries a stop at max(1.5%, 2x
  recent hourly volatility) below the highest close since entry.
- **Market filter** — while SOL itself trends down, new entries in any
  symbol are halved, so the book leans to cash in a broad sell-off.
- **Oversold-bounce sleeve** — sharp 12h drops that push price well under
  the slow EMA are bought small and exited quickly on a 2% rebound or after
  12 bars, so the bot still trades in flat/down tapes.

No leverage, no shorts, no clock, no randomness, no network — every decision
is a pure function of the closes seen so far.

## Local replay (dev window, 136 hourly bars)

| | Net PnL | Return |
| --- | --- | --- |
| This bot | −263.69 USDC | −2.64% |
| Buy-and-hold baseline | −886.04 USDC | −8.86% |

Margin over buy-and-hold: **+622.35 USDC**, 88 trades, max drawdown 5.14%.

## Files

- `main.py` — the entrypoint the grader runs.
- `vendor/makefun_bars.py` — the kit's bars-replay protocol shim (vendored).
- `LICENSE` — MIT.
