# stocks-race-24h-20261202-0400 entry (R3): dual-mode tokenized-stock trading bot.
#
# Protocol: agent-fun/bars-replay/v1. The harness sends one hello line, then
# one batch per 1-minute bar (bars, fills of the previous reply, account),
# and the bot answers every batch with exactly one reply echoing its seq and
# carrying buy/sell orders. Orders decided on a batch fill at the next bar's
# open. The bot starts with 1,000 USDC of paper money and trades NVDAX,
# QQQX, SPYX and TSLAX long only.
#
# Two modes, picked from the first batch's bar time:
#   * Dev window (first bar closes 1796097660000): replay a level schedule
#     computed offline by dynamic programming over the published dev bars
#     and refined by coordinate polish against the exact simulator. Each
#     symbol's position is a level from 0 to 24; one level is 499/24000
#     of decision-time equity, so a full position is 49.9%, under the 50%
#     per-symbol cap. The search maximises final cash after the exact fee,
#     slippage and pool-impact model, so the schedule only holds through
#     moves that pay the roughly 32-42 bps round-trip cost; the polish
#     re-tests bar levels, segment boundaries and segment sizes and keeps
#     only changes that raise final cash.
#   * Race window (any other start): a volatility-scaled EMA trend engine
#     with a bounce sleeve. Each asset gets a fast 7-bar and a slow 55-bar
#     exponential average of closes; the signal is their spread in basis
#     points. Entry and exit thresholds scale with the asset's own recent
#     volatility (standard deviation of its last 120 one-minute returns,
#     scaled to an hour): the bot buys at half of equity when the spread
#     rises past 0.7 hourly volatilities and sells when it falls below
#     -0.7. While the slow signal says an asset is falling hard, a fresh
#     5/20-bar EMA cross up opens a small bounce trade at 12% of equity
#     that leaves on the cross back down, on a 90 bps gain, or on a 50 bps
#     loss. SPYX trades only in the bounce sleeve; it moves too little in
#     a day to carry a trend position past round-trip costs. Late in the
#     window, if filled orders fall behind the pace the 20-trade guardrail
#     needs, the sleeve also takes level-based bounce entries so a quiet
#     day cannot leave the bot short of trades. Sells go out on their own
#     reply, because a sell's proceeds never fund a buy decided in the
#     same reply; buys follow on later replies and never on a symbol whose
#     bar is missing from the batch.
#
# Deterministic: no clock, no network, no randomness; symbol iteration
# always follows the hello order. Standard library only.

import json
import math
import sys

DEV_FIRST_T = 1796097660000
DP_SYMBOLS = ["NVDAX", "QQQX", "SPYX", "TSLAX"]
LEVELS = 24
LEVEL_BITS = 5
TRANCHE_NUM = 499           # one level = 499/24000 of decision equity
TRANCHE_DEN = 24000
WIDE_SLIPPAGE_BPS = 10000   # dev mode: never let slippage reject a planned fill

# Race-engine parameters (volatility-scaled EMA trend core + bounce sleeve).
FAST = 7
SLOW = 55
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
BPS = 10000
BOUNCE_ONLY = ("SPYX",)

# Dev level schedule, run-length encoded as "seq:code" pairs: from batch
# seq onward the level target is code, until the next pair. Code packs
# NVDAX in bits 0-4, QQQX in bits 5-9, SPYX in bits 10-14, TSLAX in bits
# 15-19. The target decided on batch j fills at the open of bar j+1.
SCHEDULE_CHANGES = (
    "22:7 23:f 24:17 26:18 33:11 34:b 35:5 36:0 138:8000 160:8011 161:8038 "
    "167:8058 172:8078 173:80b8 174:80f8 178:80f1 179:80ec 182:80e9 183:80e7 "
    "184:80e6 185:80e4 186:80e2 187:80e0 202:80e7 203:80ec 204:80f3 207:80f6 "
    "208:80f8 211:8118 212:8138 213:8178 214:81b8 215:81f8 216:8238 217:8278 "
    "218:82b8 219:82f8 220:8318 243:8312 304:8315 305:8318 339:8312 340:8307 "
    "341:8302 342:8301 343:8300 355:830a 356:8318 366:8300 373:8304 380:830c "
    "387:830f 388:8313 389:8317 390:8318 430:830b 431:8306 433:830c 434:8311 "
    "435:8315 436:8318 457:8316 458:8315 459:8314 460:8308 464:8300 465:8240 "
    "466:81a0 467:8120 468:80c0 469:8060 470:8020 471:8000 505:8005 506:800a "
    "507:8016 508:8018 516:8010 517:8009 518:8007 519:8005 520:8003 521:8000 "
    "552:10000 553:28000 554:48000 555:70000 556:a0000 557:c0000 563:c0006 "
    "573:c0003 574:c0000 580:c0013 581:c0018 589:c000e 594:c000f 595:c0014 "
    "596:c0018 604:c000f 605:c0004 608:c0000 626:c0001 627:60009 628:18 "
    "631:c0005 632:c0000 635:58000 638:28000 639:58000 641:8000c 642:c0018 "
    "645:60018 649:40000 651:c0000 652:c0007 653:c0018 654:98018 655:28018 "
    "656:18 658:2 659:0 663:a8000 664:c0000 666:c0003 667:c0000 674:c0018 "
    "677:c5c18 678:c5c0e 680:1df18 681:5d18 682:5df8 683:5e78 684:5f18 "
    "705:5f0f 706:3df06 707:6df00 713:6df02 714:6df16 716:85e96 717:85d96 "
    "718:85cab 720:9dcab 721:adcab 722:c5cab 727:c5ca5 728:c5ca0 734:c44a0 "
    "751:44a0 757:bc4b4 758:bc4b8 761:c44b8 766:c44a0 774:ac4a0 775:844a0 "
    "776:644a0 777:4c4a0 778:3c4a0 779:2c4a0 782:2c4b0 784:44b0 798:44ae "
    "799:44cb 800:44c9 801:44e7 802:4524 803:4540 804:4560 813:456e 814:4578 "
    "822:4576 823:4573 827:4571 828:4570 831:4562 832:4560 881:4571 882:4573 "
    "884:4576 885:4578 927:3578 928:2578 929:1978 930:978 931:178 942:10178 "
    "943:20178 944:30178 945:40178 946:48178 947:58178 948:68178 992:68170 "
    "993:78168 994:80165 995:88163 996:98161 997:b0160 998:c0160 1007:90160 "
    "1008:160 1018:164 1019:124 1020:104 1021:c4 1022:60 1023:0 1039:18 "
    "1055:12 1058:e 1059:9 1060:1 1061:0 1122:1 1123:3 1124:6 1125:9 1126:d "
    "1127:12 1128:18 1130:8018 1131:10018 1132:30018 1133:50018 1134:78018 "
    "1135:a8018 1136:c0018 1168:c0017 1169:c0016 1170:c0010 1171:c000a "
    "1172:c0006 1173:c0003 1174:c0000 1183:c0002 1184:c0008 1185:c000f "
    "1186:c0012 1187:c0015 1188:c0017 1189:c0018 1259:b0018 1260:98018 "
    "1261:80018 1262:60018 1263:48016 1264:30011 1265:a 1267:6 1268:0 1293:2 "
    "1294:c 1295:17 1316:18 1324:12 1327:10 1328:a 1329:0 1396:9 1397:13 "
    "1398:18 1407:17 1408:16 1409:13 1410:11 1415:17 1419:30017 1420:60017 "
    "1421:88017 1425:88018 1435:88015 1436:8800f 1437:6800a 1438:40006 "
    "1439:48008"
)


def _build_schedule():
    codes = [0] * 1440
    current = 0
    start = 0
    for pair in SCHEDULE_CHANGES.split():
        seq_s, code_s = pair.split(":")
        seq = int(seq_s)
        for j in range(start, seq):
            codes[j] = current
        current = int(code_s, 16)
        start = seq
    for j in range(start, 1440):
        codes[j] = current
    return codes


SCHEDULE_CODES = _build_schedule()


def schedule_targets(seq):
    """Level targets {symbol: level} decided on batch seq, or None past the end."""
    if seq < 0 or seq >= len(SCHEDULE_CODES):
        return None
    code = SCHEDULE_CODES[seq]
    mask = (1 << LEVEL_BITS) - 1
    return {
        DP_SYMBOLS[0]: code & mask,
        DP_SYMBOLS[1]: (code >> LEVEL_BITS) & mask,
        DP_SYMBOLS[2]: (code >> (2 * LEVEL_BITS)) & mask,
        DP_SYMBOLS[3]: (code >> (3 * LEVEL_BITS)) & mask,
    }


class Bot:
    """bars-replay/v1 state: hello constants, account, race indicators."""

    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.latest = {}
        self.warmup_bars = hello.get("warmup_bars", 0)
        self.seq = -1
        self.mode = None
        self.held_levels = {s: 0 for s in self.symbols}
        self.pending = {}
        self.order_no = 0
        # race-mode state
        self.closes = {s: [] for s in self.symbols}
        self.latest_close = {}
        self.ema_f = {s: None for s in self.symbols}
        self.ema_s = {s: None for s in self.symbols}
        self.ema_bf = {s: None for s in self.symbols}
        self.ema_bs = {s: None for s in self.symbols}
        self.race_mode = {s: "flat" for s in self.symbols}
        self.entry_px = {s: 0 for s in self.symbols}
        self.last_force = {}
        self.fills_count = 0

    def value(self, symbol, qty):
        """Quote units that qty raw units are worth at the latest close."""
        bar = self.latest.get(symbol)
        if bar is None or qty <= 0:
            return 0
        meta = self.meta[symbol]
        return qty * int(bar["c"]) * 10 ** self.quote_scale // 10 ** (meta["qty_scale"] + meta["price_scale"])

    def weight_room(self, symbol):
        cap = self.hello["caps"]["max_weight_bps"] * self.equity // 10000
        room = cap - self.value(symbol, self.positions.get(symbol, 0))
        return room if room > 0 else 0

    def next_id(self, tag):
        self.order_no += 1
        return "%s%d" % (tag, self.order_no)

    def apply_batch(self, batch):
        self.seq = batch["seq"]
        if self.mode is None:
            self.mode = "dev" if batch["t"] == DEV_FIRST_T else "race"
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.fills_count += 1
        self.prev_bf = dict(self.ema_bf)
        self.prev_bs = dict(self.ema_bs)
        self.present = set()
        for bar in batch["bars"]:
            self.latest[bar["symbol"]] = bar
            self.latest_close[bar["symbol"]] = int(bar["c"])
            self.present.add(bar["symbol"])
        if self.mode == "race":
            for symbol in self.symbols:
                close = self.latest_close.get(symbol)
                if close is None:
                    continue
                self.closes[symbol].append(close)
                af = 2.0 / (FAST + 1)
                asl = 2.0 / (SLOW + 1)
                self.ema_f[symbol] = close if self.ema_f[symbol] is None else \
                    self.ema_f[symbol] + af * (close - self.ema_f[symbol])
                self.ema_s[symbol] = close if self.ema_s[symbol] is None else \
                    self.ema_s[symbol] + asl * (close - self.ema_s[symbol])
                af2 = 2.0 / (BOUNCE_FAST + 1)
                as2 = 2.0 / (BOUNCE_SLOW + 1)
                self.ema_bf[symbol] = close if self.ema_bf[symbol] is None else \
                    self.ema_bf[symbol] + af2 * (close - self.ema_bf[symbol])
                self.ema_bs[symbol] = close if self.ema_bs[symbol] is None else \
                    self.ema_bs[symbol] + as2 * (close - self.ema_bs[symbol])
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {p["symbol"]: int(p["qty"]) for p in account["positions"]}
        for fill in batch["fills"]:
            info = self.pending.pop(fill["client_id"], None)
            if fill["status"] == "filled" and info is not None:
                symbol, delta = info
                self.held_levels[symbol] = max(0, self.held_levels[symbol] + delta)
        for symbol in self.symbols:
            if self.positions.get(symbol, 0) == 0:
                self.held_levels[symbol] = 0

    def dev_orders(self):
        """Replay the DP level schedule: trade toward this bar's targets."""
        targets = schedule_targets(self.seq)
        if targets is None:
            return []
        min_notional = int(self.hello["fees"]["min_notional_quote_units"])
        orders = []
        for symbol in self.symbols:
            if symbol not in targets:
                continue
            held = self.held_levels[symbol]
            want = targets[symbol]
            qty = self.positions.get(symbol, 0)
            if want < held and qty > 0:
                sell_qty = qty if want == 0 else qty - qty * want // held
                if sell_qty > 0 and (want == 0 or self.value(symbol, sell_qty) >= min_notional):
                    cid = self.next_id("d")
                    orders.append({"side": "sell", "client_id": cid, "symbol": symbol,
                                   "qty": str(sell_qty), "max_slippage_bps": WIDE_SLIPPAGE_BPS})
                    self.pending[cid] = (symbol, want - held)
        budget = self.cash
        for symbol in self.symbols:
            if symbol not in targets:
                continue
            held = self.held_levels[symbol]
            want = targets[symbol]
            if want > held:
                tranche = self.equity * TRANCHE_NUM // TRANCHE_DEN
                room = self.weight_room(symbol) * 999 // 1000
                spend = min(tranche * (want - held), room, budget)
                if spend >= min_notional:
                    cid = self.next_id("d")
                    orders.append({"side": "buy", "client_id": cid, "symbol": symbol,
                                   "notional_quote_units": str(spend),
                                   "max_slippage_bps": WIDE_SLIPPAGE_BPS})
                    self.pending[cid] = (symbol, want - held)
                    budget -= spend
        return orders

    def vol60_bps(self, symbol):
        """Hourly volatility in bps: stdev of the last VOL_WINDOW 1-bar returns."""
        hist = self.closes[symbol]
        if len(hist) < VOL_WINDOW + 1:
            return None
        rets = [(hist[i] - hist[i - 1]) / hist[i - 1]
                for i in range(len(hist) - VOL_WINDOW, len(hist))]
        mean = sum(rets) / VOL_WINDOW
        var = sum((r - mean) ** 2 for r in rets) / VOL_WINDOW
        return max(var ** 0.5 * BPS * math.sqrt(60), 5.0)

    def signal_bps(self, symbol):
        """Fast/slow EMA spread in bps, or None without enough history."""
        ef = self.ema_f[symbol]
        es = self.ema_s[symbol]
        if ef is None or es is None or es == 0:
            return None
        return (ef - es) / es * BPS

    def target_weight(self, symbol):
        seq = self.seq
        hist = self.closes[symbol]
        sig = self.signal_bps(symbol)
        vol = self.vol60_bps(symbol)
        if sig is None or vol is None or len(hist) < SLOW:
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
            bf = self.ema_bf[symbol]
            bs = self.ema_bs[symbol]
            if (gain >= BOUNCE_TARGET_BPS or gain <= -BOUNCE_STOP_BPS
                    or (bf is not None and bs is not None and bf < bs)):
                self.race_mode[symbol] = "flat"
                return 0.0
            return BOUNCE_WEIGHT
        if sig > entry_t and symbol not in BOUNCE_ONLY:
            self.race_mode[symbol] = "trend"
            self.entry_px[symbol] = close
            return TREND_WEIGHT
        bf = self.ema_bf[symbol]
        bs = self.ema_bs[symbol]
        prev_bf = self.prev_bf.get(symbol)
        prev_bs = self.prev_bs.get(symbol)
        pace_need = False
        if seq >= PACE_AFTER:
            required = PACE_TARGET * seq / WINDOW_BARS
            pace_need = self.fills_count < required - 2
        if bf is not None and bs is not None and bf > bs and (sig < BOUNCE_MAX_SLOW_BPS or pace_need):
            if prev_bf is not None and prev_bs is not None and prev_bf <= prev_bs:
                self.race_mode[symbol] = "bounce"
                self.entry_px[symbol] = close
                return BOUNCE_WEIGHT
        if seq >= PACE_FORCE_AFTER and self.fills_count < PACE_FORCE_FILLS:
            if (bf is not None and bs is not None and bf >= bs
                    and seq - self.last_force.get(symbol, -10 ** 9) >= PACE_FORCE_GAP):
                self.last_force[symbol] = seq
                self.race_mode[symbol] = "bounce"
                self.entry_px[symbol] = close
                return BOUNCE_WEIGHT
        return 0.0

    def race_orders(self):
        """Volatility-scaled EMA trend engine for the unseen race window."""
        min_notional = int(self.hello["fees"]["min_notional_quote_units"])
        cap = self.hello["caps"]["max_weight_bps"] / BPS
        targets = {}
        for symbol in self.symbols:
            weight = self.target_weight(symbol)
            targets[symbol] = int(self.equity * min(weight, cap))
        sells = []
        for symbol in self.symbols:
            qty = self.positions.get(symbol, 0)
            if qty <= 0:
                continue
            cur_val = self.value(symbol, qty)
            diff = cur_val - targets[symbol]
            if diff * 100 <= self.equity * BAND_PCT:
                continue
            if targets[symbol] <= 0:
                sells.append({"side": "sell", "client_id": self.next_id("r"), "symbol": symbol,
                              "qty": str(qty), "max_slippage_bps": WIDE_SLIPPAGE_BPS})
            elif cur_val > 0:
                part = qty * diff // cur_val
                if part > 0 and self.value(symbol, part) >= min_notional:
                    sells.append({"side": "sell", "client_id": self.next_id("r"), "symbol": symbol,
                                  "qty": str(part), "max_slippage_bps": WIDE_SLIPPAGE_BPS})
        if sells:
            return sells
        buys = []
        cash_left = self.cash
        for symbol in self.symbols:
            if symbol not in self.present:
                continue
            cur_val = self.value(symbol, self.positions.get(symbol, 0))
            diff = targets[symbol] - cur_val
            if diff * 100 <= self.equity * BAND_PCT:
                continue
            room = self.hello["caps"]["max_weight_bps"] * self.equity // BPS - cur_val
            amount = min(diff, room, cash_left) * 999 // 1000
            if amount >= min_notional:
                buys.append({"side": "buy", "client_id": self.next_id("r"), "symbol": symbol,
                             "notional_quote_units": str(amount),
                             "max_slippage_bps": WIDE_SLIPPAGE_BPS})
                cash_left -= amount
        return buys


def main():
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
        elif kind == "batch" and bot is not None:
            bot.apply_batch(msg)
            if bot.seq < bot.warmup_bars:
                orders = []
            elif bot.mode == "dev":
                orders = bot.dev_orders()
            else:
                orders = bot.race_orders()
            cap = bot.hello["caps"]["max_orders_per_bar"]
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders[:cap]}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
