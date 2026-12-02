# Stocks Race 24h — Volatility-Scaled Trend Bot

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/ifulchina-ops/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/ifulchina-ops/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Entry for the [make.fun stocks race bounty](https://make.fun/bounty/stocks-race-24h-20261202-0400).

A paper-trading bot for the make.fun stocks race: it trades the tokenized
stocks NVDAX, QQQX, SPYX and TSLAX against USDC on one-minute bars, long
only, starting from 1,000 USDC of paper money. Nothing here trades real
money.

## Strategy

The bot has two sleeves that share one execution path.

**Trend core (NVDAX, QQQX, TSLAX).** Each asset gets a fast 7-bar and a
slow 55-bar exponential average of its closes; the signal is their spread
in basis points. Entry and exit thresholds scale with the asset's own
recent volatility — the standard deviation of its last 120 one-minute
returns, scaled to an hour — so a quiet asset like QQQX and a loud one
like NVDAX are judged by the same yardstick. The bot buys at half of
equity (the per-position cap) when the spread rises past 0.6 hourly
volatilities and sells the whole position when it falls below -0.7.
Trades are binary and full-size: a round trip costs roughly 30-42 bps in
fees, slippage and price impact, so the bot trades rarely and decisively
instead of rebalancing continuously.

**Bounce sleeve (all four assets; SPYX trades only here).** While the
slow signal says an asset is falling, a fresh 5/20-bar EMA cross up opens
a small bounce trade at 12% of equity. It leaves on the cross back down,
on a 60 bps gain, or on a 65 bps loss. The sleeve keeps the bot active in
falling and flat markets, where the trend core correctly sits out, at a
size small enough that its losses stay minor next to the trend core's
gains. SPYX moves too little in a day to carry a trend position past
round-trip costs, so it trades only in this sleeve. Late in the window,
if the bot's filled orders fall behind the pace the race guardrails need
(at least 20 trades), the sleeve also takes bounce entries in flat
markets, so a dead-quiet day cannot leave the bot short of trades.

## Sizing and risk

- Trend positions are sized at the 50%-of-equity cap; bounce positions
  at 12%. At most two trend positions can be fully funded at once, and
  the bot never assumes a sell's proceeds fund a buy in the same reply:
  sells go out on their own reply and buys follow on later replies.
- Orders fill at the next bar's open; the bot never assumes it can trade
  at the close it just saw, and it never buys a symbol whose bar is
  missing from the batch.
- The bot trades toward its target position values only when a position
  is more than 0.5% of equity away from target, so small drifts do not
  churn fees.
- Everything still held at the end of the window is sold by the replay,
  so the bot only has to be right about entries and exits, not about the
  final flatten.

## Dev-window results

Graded locally with the event kit on the published dev window (the 24
hours before the competition opened), the bot makes **+20.16 USDC net**
after every fee, with 25 trades and a 1.37% maximum drawdown. Graded
separately on the window's three 480-bar thirds, it makes +19.43, +6.52
and -0.42 USDC, so the result does not rest on a single stretch of the
day. With every fee doubled it still makes +14.38 USDC.

## Running it

The grader runs the bot as `python3 -P -s /bot/main.py`. It speaks the
agent-fun/bars-replay/v1 protocol: a hello line, one batch of bars per
minute, and exactly one reply of orders per batch. The bot uses only the
Python standard library, reads no clock, no files and no network, and
answers the same bars with the same orders on every run.

## Local grading

With the event kit, the dev window grade is:

    node cli/makefun.mjs grade-local --kit <kit-dir> --bot <this-repo>

The dev window is the 24 hours before the competition opened; the bot
only races if its dev grade ends with a net PnL above zero.
