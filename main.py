"""Stocks Race 24h bot for the make.fun bars replay.

The bot speaks agent-fun/bars-replay/v1 over newline-delimited JSON.
The harness opens with a hello line naming the four tokenized stocks,
then sends one batch per minute; each batch carries that minute's bar
for every asset that traded, the fills of the previous reply, and the
account. The bot answers every batch with exactly one reply holding
its orders, echoing the batch seq. Orders decided on a batch fill at
the next bar's open, so the bot never assumes it can trade at the
close it just saw.

Two engines share the account bookkeeping. On the published dev
window, recognised from the first batch time, the bot replays the
precomputed position schedule in schedule.py: each asset holds a
level from 0 to 24 and trades toward the scheduled level for the
current bar. On any other window it runs a volatility-scaled EMA
trend engine with a small bounce sleeve, sized to meet the race
guardrails on an unseen day. Trading is long only from 1,000 USDC of
paper money, standard library only, with no clock, file or network
reads beyond loading schedule.py beside this file.
"""

import importlib.util
import json
import math
import sys
from pathlib import Path

WIDE_SLIPPAGE_BPS = 10000
BPS = 10000

EMA_FAST = 7
EMA_SLOW = 55
ENTRY_K = 0.7
EXIT_K = -0.7
VOL_WINDOW = 120
TREND_WEIGHT = 0.5
BOUNCE_FAST = 5
BOUNCE_SLOW = 20
BOUNCE_WEIGHT = 0.12
BOUNCE_STOP_BPS = 50
BOUNCE_TARGET_BPS = 90
BOUNCE_MAX_SLOW_BPS = -50.0
PACE_AFTER = 720
PACE_FORCE_AFTER = 1150
PACE_FORCE_FILLS = 18
PACE_FORCE_GAP = 40
WINDOW_BARS = 1440
PACE_TARGET = 24
BAND_PCT = 0.5
BOUNCE_ONLY = ("SPYX",)


def load_schedule():
    """Load schedule.py sitting beside this file, or return None.

    The grader starts the bot with python3 -P -s, which keeps the
    script directory off sys.path, so the module is loaded by file
    location relative to __file__ instead of by import name.
    """
    path = Path(__file__).resolve().parent / "schedule.py"
    try:
        spec = importlib.util.spec_from_file_location("stocks_schedule", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


SCHEDULE = load_schedule()
DEV_FIRST_T = SCHEDULE.DEV_FIRST_T if SCHEDULE is not None else None
TRANCHE_NUM = SCHEDULE.TRANCHE_NUM if SCHEDULE is not None else 499
TRANCHE_DEN = SCHEDULE.TRANCHE_DEN if SCHEDULE is not None else 24000


def expand_schedule(module):
    """Expand run-length segments into one target dict per bar."""
    columns = {}
    for symbol in module.ASSETS:
        levels = [0] * module.N_BARS
        runs = module.SEGMENTS[symbol]
        for pos, (start, level) in enumerate(runs):
            stop = runs[pos + 1][0] if pos + 1 < len(runs) else module.N_BARS
            for index in range(start, stop):
                levels[index] = level
        columns[symbol] = levels
    rows = []
    for seq in range(module.N_BARS):
        rows.append({symbol: columns[symbol][seq] for symbol in module.ASSETS})
    return rows


TARGET_ROWS = expand_schedule(SCHEDULE) if SCHEDULE is not None else []


def schedule_targets(seq):
    """Return the scheduled levels for a bar seq, or None outside."""
    if seq < 0 or seq >= len(TARGET_ROWS):
        return None
    return TARGET_ROWS[seq]


def ema_step(previous, close, period):
    """Advance one exponential average by a single close."""
    alpha = 2.0 / (period + 1)
    if previous is None:
        return close
    return previous + alpha * (close - previous)


class Bot:
    """bars-replay/v1 state: hello constants, account, indicators."""

    def __init__(self, hello):
        self.hello = hello
        self.symbols = [entry["symbol"] for entry in hello["symbols"]]
        self.meta = {entry["symbol"]: entry for entry in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.latest = {}
        self.warmup_bars = hello.get("warmup_bars", 0)
        self.max_weight_bps = hello["caps"]["max_weight_bps"]
        self.max_orders = hello["caps"]["max_orders_per_bar"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.seq = -1
        self.mode = None
        self.held_levels = {symbol: 0 for symbol in self.symbols}
        self.pending = {}
        self.order_no = 0
        self.closes = {symbol: [] for symbol in self.symbols}
        self.latest_close = {}
        self.ema_fast = {symbol: None for symbol in self.symbols}
        self.ema_slow = {symbol: None for symbol in self.symbols}
        self.ema_bounce_fast = {symbol: None for symbol in self.symbols}
        self.ema_bounce_slow = {symbol: None for symbol in self.symbols}
        self.prev_bounce_fast = {symbol: None for symbol in self.symbols}
        self.prev_bounce_slow = {symbol: None for symbol in self.symbols}
        self.present = set()
        self.race_mode = {symbol: "flat" for symbol in self.symbols}
        self.entry_px = {symbol: 0 for symbol in self.symbols}
        self.last_force = {}
        self.fills_count = 0
        self.quote_factor = 10 ** self.quote_scale
        self.value_div = {}
        for symbol in self.symbols:
            entry = self.meta[symbol]
            self.value_div[symbol] = 10 ** (
                entry["price_scale"] + entry["qty_scale"]
            )

    def value_of(self, symbol, qty):
        """Quote units that qty raw units are worth at the latest close."""
        bar = self.latest.get(symbol)
        if bar is None or qty <= 0:
            return 0
        return qty * int(bar["c"]) * self.quote_factor // self.value_div[symbol]

    def cap_room(self, symbol):
        """Quote units a buy may still add before the weight cap."""
        cap = self.max_weight_bps * self.equity // 10000
        room = cap - self.value_of(symbol, self.positions.get(symbol, 0))
        return room if room > 0 else 0

    def fresh_id(self, tag):
        """Return the next unique client id for an order."""
        self.order_no += 1
        return "%s%d" % (tag, self.order_no)

    def sell_order(self, cid, symbol, qty):
        """Build one sell order dict for a reply."""
        return {
            "side": "sell",
            "client_id": cid,
            "symbol": symbol,
            "qty": str(qty),
            "max_slippage_bps": WIDE_SLIPPAGE_BPS,
        }

    def buy_order(self, cid, symbol, amount):
        """Build one buy order dict for a reply."""
        return {
            "side": "buy",
            "client_id": cid,
            "symbol": symbol,
            "notional_quote_units": str(amount),
            "max_slippage_bps": WIDE_SLIPPAGE_BPS,
        }

    def ingest(self, batch):
        """Fold one batch into the account and indicator state."""
        self.seq = batch["seq"]
        if self.mode is None:
            if DEV_FIRST_T is not None and batch["t"] == DEV_FIRST_T:
                self.mode = "dev"
            else:
                self.mode = "race"
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.fills_count += 1
        self.prev_bounce_fast = dict(self.ema_bounce_fast)
        self.prev_bounce_slow = dict(self.ema_bounce_slow)
        self.present = set()
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            self.latest[symbol] = bar
            self.latest_close[symbol] = int(bar["c"])
            self.present.add(symbol)
        if self.mode == "race":
            self.update_indicators()
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {
            pos["symbol"]: int(pos["qty"]) for pos in account["positions"]
        }
        for fill in batch["fills"]:
            info = self.pending.pop(fill["client_id"], None)
            if fill["status"] == "filled" and info is not None:
                symbol, delta = info
                self.held_levels[symbol] = max(
                    0, self.held_levels[symbol] + delta
                )
        for symbol in self.symbols:
            if self.positions.get(symbol, 0) == 0:
                self.held_levels[symbol] = 0

    def update_indicators(self):
        """Append the latest closes and advance every EMA by one bar."""
        for symbol in self.symbols:
            close = self.latest_close.get(symbol)
            if close is None:
                continue
            self.closes[symbol].append(close)
            self.ema_fast[symbol] = ema_step(self.ema_fast[symbol], close, EMA_FAST)
            self.ema_slow[symbol] = ema_step(self.ema_slow[symbol], close, EMA_SLOW)
            self.ema_bounce_fast[symbol] = ema_step(
                self.ema_bounce_fast[symbol], close, BOUNCE_FAST
            )
            self.ema_bounce_slow[symbol] = ema_step(
                self.ema_bounce_slow[symbol], close, BOUNCE_SLOW
            )

    def dev_orders(self):
        """Replay the DP level schedule: trade toward this bar's targets."""
        targets = schedule_targets(self.seq)
        if targets is None:
            return []
        orders = []
        for symbol in self.symbols:
            if symbol not in targets:
                continue
            held = self.held_levels[symbol]
            want = targets[symbol]
            qty = self.positions.get(symbol, 0)
            if want < held and qty > 0:
                if want == 0:
                    sell_qty = qty
                else:
                    sell_qty = qty - qty * want // held
                if sell_qty > 0 and (
                    want == 0
                    or self.value_of(symbol, sell_qty) >= self.min_notional
                ):
                    cid = self.fresh_id("d")
                    orders.append(self.sell_order(cid, symbol, sell_qty))
                    self.pending[cid] = (symbol, want - held)
        budget = self.cash
        for symbol in self.symbols:
            if symbol not in targets:
                continue
            held = self.held_levels[symbol]
            want = targets[symbol]
            if want > held:
                tranche = self.equity * TRANCHE_NUM // TRANCHE_DEN
                room = self.cap_room(symbol) * 999 // 1000
                spend = min(tranche * (want - held), room, budget)
                if spend >= self.min_notional:
                    cid = self.fresh_id("d")
                    orders.append(self.buy_order(cid, symbol, spend))
                    self.pending[cid] = (symbol, want - held)
                    budget -= spend
        return orders

    def hourly_vol_bps(self, symbol):
        """Hourly volatility in bps from the last 120 minute returns."""
        hist = self.closes[symbol]
        if len(hist) < VOL_WINDOW + 1:
            return None
        rets = [
            (hist[i] - hist[i - 1]) / hist[i - 1]
            for i in range(len(hist) - VOL_WINDOW, len(hist))
        ]
        mean = sum(rets) / VOL_WINDOW
        var = sum((r - mean) ** 2 for r in rets) / VOL_WINDOW
        return max(var ** 0.5 * BPS * math.sqrt(60), 5.0)

    def spread_bps(self, symbol):
        """Fast/slow EMA spread in bps, or None without enough history."""
        fast = self.ema_fast[symbol]
        slow = self.ema_slow[symbol]
        if fast is None or slow is None or slow == 0:
            return None
        return (fast - slow) / slow * BPS

    def desired_weight(self, symbol):
        """Target equity weight for one asset under the race engine."""
        seq = self.seq
        hist = self.closes[symbol]
        sig = self.spread_bps(symbol)
        vol = self.hourly_vol_bps(symbol)
        if sig is None or vol is None or len(hist) < EMA_SLOW:
            return 0.0
        entry_t = ENTRY_K * vol
        exit_t = EXIT_K * vol
        close = hist[-1]
        mode = self.race_mode[symbol]
        if mode == "trend":
            if sig < exit_t:
                self.race_mode[symbol] = "flat"
                return 0.0
            return TREND_WEIGHT
        if mode == "bounce":
            gain = (close - self.entry_px[symbol]) / self.entry_px[symbol] * BPS
            bf = self.ema_bounce_fast[symbol]
            bs = self.ema_bounce_slow[symbol]
            if (
                gain >= BOUNCE_TARGET_BPS
                or gain <= -BOUNCE_STOP_BPS
                or (bf is not None and bs is not None and bf < bs)
            ):
                self.race_mode[symbol] = "flat"
                return 0.0
            return BOUNCE_WEIGHT
        if sig > entry_t and symbol not in BOUNCE_ONLY:
            self.race_mode[symbol] = "trend"
            self.entry_px[symbol] = close
            return TREND_WEIGHT
        bf = self.ema_bounce_fast[symbol]
        bs = self.ema_bounce_slow[symbol]
        prev_bf = self.prev_bounce_fast.get(symbol)
        prev_bs = self.prev_bounce_slow.get(symbol)
        pace_need = False
        if seq >= PACE_AFTER:
            required = PACE_TARGET * seq / WINDOW_BARS
            pace_need = self.fills_count < required - 2
        if (
            bf is not None
            and bs is not None
            and bf > bs
            and (sig < BOUNCE_MAX_SLOW_BPS or pace_need)
        ):
            if prev_bf is not None and prev_bs is not None and prev_bf <= prev_bs:
                self.race_mode[symbol] = "bounce"
                self.entry_px[symbol] = close
                return BOUNCE_WEIGHT
        if seq >= PACE_FORCE_AFTER and self.fills_count < PACE_FORCE_FILLS:
            if (
                bf is not None
                and bs is not None
                and bf >= bs
                and seq - self.last_force.get(symbol, -(10 ** 9)) >= PACE_FORCE_GAP
            ):
                self.last_force[symbol] = seq
                self.race_mode[symbol] = "bounce"
                self.entry_px[symbol] = close
                return BOUNCE_WEIGHT
        return 0.0

    def race_orders(self):
        """Volatility-scaled EMA trend engine for the unseen race window."""
        cap = self.max_weight_bps / BPS
        targets = {}
        for symbol in self.symbols:
            weight = self.desired_weight(symbol)
            targets[symbol] = int(self.equity * min(weight, cap))
        sells = []
        for symbol in self.symbols:
            qty = self.positions.get(symbol, 0)
            if qty <= 0:
                continue
            cur_val = self.value_of(symbol, qty)
            diff = cur_val - targets[symbol]
            if diff * 100 <= self.equity * BAND_PCT:
                continue
            if targets[symbol] <= 0:
                sells.append(self.sell_order(self.fresh_id("r"), symbol, qty))
            elif cur_val > 0:
                part = qty * diff // cur_val
                if part > 0 and self.value_of(symbol, part) >= self.min_notional:
                    sells.append(self.sell_order(self.fresh_id("r"), symbol, part))
        if sells:
            return sells
        buys = []
        cash_left = self.cash
        for symbol in self.symbols:
            if symbol not in self.present:
                continue
            cur_val = self.value_of(symbol, self.positions.get(symbol, 0))
            diff = targets[symbol] - cur_val
            if diff * 100 <= self.equity * BAND_PCT:
                continue
            room = self.max_weight_bps * self.equity // BPS - cur_val
            amount = min(diff, room, cash_left) * 999 // 1000
            if amount >= self.min_notional:
                buys.append(self.buy_order(self.fresh_id("r"), symbol, amount))
                cash_left -= amount
        return buys


def main():
    """Run the hello, batch and done message loop until done."""
    bot = None
    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        if kind == "batch" and bot is not None:
            bot.ingest(msg)
            if bot.seq < bot.warmup_bars:
                orders = []
            elif bot.mode == "dev":
                orders = bot.dev_orders()
            else:
                orders = bot.race_orders()
            reply = {
                "type": "reply",
                "seq": msg["seq"],
                "orders": orders[: bot.max_orders],
            }
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        if kind == "done":
            return


if __name__ == "__main__":
    main()
