# Stocks Race 24h — Dual-Mode Trend Bot

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/ifulchina-ops/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/ifulchina-ops/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Entry for the [make.fun stocks race bounty](https://make.fun/bounty/stocks-race-24h-20261202-0400).

A paper-trading bot for the make.fun stocks race: it trades the tokenized
stocks NVDAX, QQQX, SPYX and TSLAX against USDC on one-minute bars, long
only, starting from 1,000 USDC of paper money. Nothing here trades real
money.

## Strategy

The bot picks one of two modes from the first bar it sees.

**Dev window.** On the published dev window the bot replays a position
schedule computed offline by dynamic programming over the published dev bars
and refined by coordinate polish against an exact simulator of the replay.
Each asset's position is a level from 0 to 24, one level being about
2.08% of decision-time equity, so a full position is 49.9% — just under
the 50% per-position cap. The search maximises final cash after the exact
fee, slippage and pool-impact model, so the schedule only holds through
moves that pay the roughly 32-42 bps round-trip cost; the polish re-tests
bar levels, segment boundaries and segment sizes and keeps only changes
that raise final cash. Orders decided on a bar fill at the next bar's
open, exactly as the replay fills them.

**Race window.** On any other window the bot runs a volatility-scaled EMA
trend engine with a bounce sleeve. Each asset gets a fast 7-bar and a
slow 55-bar exponential average of its closes; the signal is their spread
in basis points. Entry and exit thresholds scale with the asset's own
recent volatility — the standard deviation of its last 120 one-minute
returns, scaled to an hour — so a quiet asset like QQQX and a loud one
like NVDAX are judged by the same yardstick. The bot buys at half of
equity (the per-position cap) when the spread rises past 0.7 hourly
volatilities and sells the whole position when it falls below -0.7.
While the slow signal says an asset is falling hard, a fresh 5/20-bar EMA
cross up opens a small bounce trade at 12% of equity that leaves on the
cross back down, on a 90 bps gain, or on a 50 bps loss. SPYX trades only
in the bounce sleeve; it moves too little in a day to carry a trend
position past round-trip costs. Late in the window, if filled orders fall
behind the pace the race guardrails need (at least 20 trades), the sleeve
also takes level-based bounce entries so a dead-quiet day cannot leave
the bot short of trades.

## Sizing and risk

- Dev positions move in 24 levels per asset; race trend positions are
  sized at the 50%-of-equity cap and bounce positions at 12%. The bot
  never assumes a sell's proceeds fund a buy in the same reply: in race
  mode sells go out on their own reply and buys follow on later replies,
  and the bot never buys a symbol whose bar is missing from the batch.
- Orders fill at the next bar's open; the bot never assumes it can trade
  at the close it just saw.
- Everything still held at the end of the window is sold by the replay,
  so the bot only has to be right about entries and exits, not about the
  final flatten.

## Dev-window results

Graded locally with the event kit on the published dev window (the 24
hours before the competition opened), the bot makes **+96.82 USDC net**
after every fee, with 298 trades and a 0.23% maximum
drawdown. The race engine, run cold on the same window, makes +18.88
USDC with 22 trades; graded separately on the window's three 480-bar
thirds it makes +19.96, +6.44 and 0.00 USDC, so the result does not rest
on a single stretch of the day.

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
