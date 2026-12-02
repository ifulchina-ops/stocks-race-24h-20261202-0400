"""Stocks race bot: NVDAX/TSLAX momentum rotation by target weights.

The bot speaks agent-fun/bars-replay/v1 on stdin/stdout: it reads the hello
line, then one batch of one-minute bars per minute, and answers every batch
with exactly one reply of orders. It trades only NVDAX and TSLAX, the two
single-name xStocks; the ETF tokens move too little in a day to clear the
cost of a round trip.

Every REBALANCE_BARS minutes the bot scores each asset's momentum, the
average trailing return over the LOOKBACKS windows, and turns the scores
into target weights: an asset's share grows with the square-and-a-half of
its positive momentum, measured against a cash anchor, so weak trends hold
small positions and a falling market holds none. It then trades toward the
targets whenever a position is more than BAND_PCT of equity away from its
target. Sells go out on their own reply, because a sell's proceeds never
fund a buy decided in the same reply; buys follow on later replies while
the targets still call for them.

Standard library only. No clock, no files, no network, no randomness: the
same bars always produce the same orders.
"""

import json
import sys

TRADE_SYMBOLS = ("NVDAX", "TSLAX")
LOOKBACKS = (60, 180)
REBALANCE_BARS = 20
BAND_PCT = 2
ANCHOR_BPS = 100.0
GAMMA = 2.5
MAX_SLIPPAGE_BPS = 10000
BPS = 10000


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.quote_scale = hello["capital"]["quote_scale"]
        self.scales = {s["symbol"]: (s["qty_scale"], s["price_scale"]) for s in hello["symbols"]}
        self.max_weight_bps = hello["caps"]["max_weight_bps"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.warmup_bars = hello.get("warmup_bars", 0)
        self.closes = {s: [] for s in TRADE_SYMBOLS}
        self.latest_close = {}
        self.next_eval = max(LOOKBACKS)
        self.order_seq = 0

    def value(self, symbol, qty):
        """What qty of symbol is worth at its latest close, in quote units."""
        close = self.latest_close.get(symbol)
        if close is None or qty <= 0:
            return 0
        qty_scale, price_scale = self.scales[symbol]
        return qty * close * 10 ** self.quote_scale // 10 ** (qty_scale + price_scale)

    def momentum_bps(self, symbol, seq):
        """Average trailing return over LOOKBACKS, in bps, or None without history."""
        hist = self.closes[symbol]
        if seq >= len(hist):
            return None
        total = 0.0
        for look in LOOKBACKS:
            if seq < look:
                return None
            then = hist[seq - look]
            if then is None or then == 0:
                return None
            total += (hist[seq] - then) / then * BPS
        return total / len(LOOKBACKS)

    def targets(self, seq, equity):
        """Target position values in quote units, by symbol, or None to sit out."""
        moms = {}
        for symbol in TRADE_SYMBOLS:
            mom = self.momentum_bps(symbol, seq)
            if mom is None:
                return None
            moms[symbol] = mom
        scores = {s: (moms[s] if moms[s] > 0.0 else 0.0) ** GAMMA for s in TRADE_SYMBOLS}
        denom = sum(scores.values()) + ANCHOR_BPS ** GAMMA
        out = {}
        for symbol in TRADE_SYMBOLS:
            weight = scores[symbol] / denom if denom > 0.0 else 0.0
            cap = self.max_weight_bps / BPS
            if weight > cap:
                weight = cap
            out[symbol] = int(equity * weight)
        return out

    def client_id(self):
        self.order_seq += 1
        return "o%d" % self.order_seq

    def on_batch(self, batch):
        seq = batch["seq"]
        present = set()
        for bar in batch["bars"]:
            self.latest_close[bar["symbol"]] = int(bar["c"])
            present.add(bar["symbol"])
        for symbol in TRADE_SYMBOLS:
            self.closes[symbol].append(self.latest_close.get(symbol))
        if seq < self.warmup_bars or seq < self.next_eval:
            return []
        self.next_eval = seq + REBALANCE_BARS
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        positions = {p["symbol"]: int(p["qty"]) for p in account["positions"]}
        targets = self.targets(seq, equity)
        if targets is None:
            return []
        sells = []
        for symbol in TRADE_SYMBOLS:
            qty = positions.get(symbol, 0)
            if qty <= 0:
                continue
            cur_val = self.value(symbol, qty)
            diff = cur_val - targets[symbol]
            if diff * 100 <= equity * BAND_PCT:
                continue
            if targets[symbol] <= 0:
                sells.append({"side": "sell", "client_id": self.client_id(), "symbol": symbol,
                              "qty": str(qty), "max_slippage_bps": MAX_SLIPPAGE_BPS})
            elif cur_val > 0:
                part = qty * diff // cur_val
                if part > 0 and self.value(symbol, part) >= self.min_notional:
                    sells.append({"side": "sell", "client_id": self.client_id(), "symbol": symbol,
                                  "qty": str(part), "max_slippage_bps": MAX_SLIPPAGE_BPS})
        if sells:
            return sells
        buys = []
        cash_left = cash
        for symbol in TRADE_SYMBOLS:
            if symbol not in present:
                # No fresh bar for this symbol: its close is stale, so do not
                # open or add to a position on it this reply. Sells above are
                # never held back this way; trimming risk on a stale mark is
                # still better than holding through a gap blind.
                continue
            cur_val = self.value(symbol, positions.get(symbol, 0))
            diff = targets[symbol] - cur_val
            if diff * 100 <= equity * BAND_PCT:
                continue
            room = self.max_weight_bps * equity // BPS - cur_val
            amount = min(diff, room, cash_left) * 999 // 1000
            if amount >= self.min_notional:
                buys.append({"side": "buy", "client_id": self.client_id(), "symbol": symbol,
                             "notional_quote_units": str(amount), "max_slippage_bps": MAX_SLIPPAGE_BPS})
                cash_left -= amount
        return buys


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg) if bot is not None else []
            out.write(json.dumps({"type": "reply", "seq": msg["seq"], "orders": orders},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
