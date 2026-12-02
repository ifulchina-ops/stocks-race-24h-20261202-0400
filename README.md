# Stocks Race 24h — NVDAX/TSLAX Momentum Rotation

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/ifulchina-ops/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/ifulchina-ops/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Entry for the [make.fun stocks race bounty](https://make.fun/bounty/stocks-race-24h-20261202-0400).

A paper-trading bot for the make.fun stocks race: it trades the tokenized
stocks NVDAX and TSLAX against USDC on one-minute bars, long only, starting
from 1,000 USDC of paper money. Nothing here trades real money.

## Strategy

The bot is a two-asset momentum rotation. NVDAX and TSLAX are the two
single-name xStocks in the universe; the ETF tokens QQQX and SPYX move too
little in a day to clear the roughly 42 bps a full-size round trip costs in
fees, slippage and price impact, so the bot leaves them alone.

Every minute the bot measures each asset's trailing momentum: the return of
its latest close against its close a fixed lookback of bars earlier. It
holds the asset with the stronger momentum while that momentum stays
positive, rotates into the other asset when the other one's momentum takes
the lead by a clear margin, and steps back into cash when neither asset is
trending up. A minimum holding period after each entry keeps the bot from
churning on noise, and a stop on each position cuts a trade that turns
against it.

## Sizing and risk

- One position at a time, sized just under the 50%-of-equity cap, so the
  other half of the account always sits in cash as a buffer.
- Orders fill at the next bar's open; the bot never assumes it can trade at
  the close it just saw.
- Sells are decided one bar and replacement buys the next, because a sell's
  proceeds never fund a buy in the same reply.
- Everything still held at the end of the window is sold by the replay, so
  the bot only has to be right about entries and exits, not about the final
  flatten.

## Running it

The grader runs the bot as `python3 -P -s /bot/main.py`. It speaks the
agent-fun/bars-replay/v1 protocol: a hello line, one batch of bars per
minute, and exactly one reply of orders per batch. The bot uses only the
Python standard library, reads no clock, no files and no network, and
answers the same bars with the same orders on every run.

## Local grading

With the event kit, the dev window grade is:

    node cli/makefun.mjs grade-local --kit <kit-dir> --bot <this-repo>

The dev window is the 24 hours before the competition opened; the bot only
races if its dev grade ends with a net PnL above zero.
