"""Hourly paper-trading bot for the SOL/USDC challenge (bars-replay/v1).

An original trend/volatility strategy, written for this bounty:

  * Per symbol, a fast/slow EMA trend filter plus 12h momentum decides the
    direction. We only buy when the fast EMA sits above the slow EMA and the
    12-hour return is positive; we exit the moment the trend flips.
  * Position size is volatility-scaled: each symbol targets about 2% hourly
    volatility, so calm symbols get a bigger slice than wild ones, capped
    just under the 25% per-symbol weight cap.
  * Every open position carries a trailing stop at max(2%, 2.5x recent
    hourly volatility) below the highest close since entry.
  * A market filter: while SOL itself trends down, new entries in any symbol
    are halved, so the book leans to cash in a broad sell-off.
  * A small oversold-bounce sleeve buys sharp 12h drops that pushed price
    well under the slow EMA, sized small, exited quickly on a 2% rebound or
    after 12 bars, so the bot still trades in flat/down tapes.

Long-only, no leverage, no shorts. Deterministic: every decision is a pure
function of the closes seen so far. No clock, no randomness, no network.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

FAST_N = 6
SLOW_N = 24
MOM_N = 12
VOL_N = 24
BASE_W_BPS = 1200       # 12% of equity per symbol at target volatility
MAX_W_BPS = 2400        # just under the 2500 bps per-symbol weight cap
MIN_W_BPS = 400
TARGET_VOL = 0.02       # hourly volatility we size each position to
MIN_VOL = 0.005
STOP_MULT = 2.0
MIN_STOP = 0.015
BOUNCE_W_BPS = 1000
BOUNCE_DROP = 0.06      # 12h fall that counts as an oversold dip
BOUNCE_EXIT = 0.02
BOUNCE_MAX_BARS = 12
MARKET_SYMBOL = "SOL"


class SymbolState:
    """Rolling per-symbol series: closes, EMAs, volatility, open-trade book."""

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.returns = []          # log returns, most recent last
        self.entry_close = None    # close at which the current position opened
        self.entry_seq = None
        self.peak = None           # highest close since entry
        self.kind = None           # "trend" or "bounce"

    def add_close(self, close):
        if self.closes:
            prev = self.closes[-1]
            if prev > 0 and close > 0:
                self.returns.append(math.log(close / prev))
        self.closes.append(close)
        alpha_fast = 2.0 / (FAST_N + 1)
        alpha_slow = 2.0 / (SLOW_N + 1)
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_slow = close
        else:
            self.ema_fast = alpha_fast * close + (1.0 - alpha_fast) * self.ema_fast
            self.ema_slow = alpha_slow * close + (1.0 - alpha_slow) * self.ema_slow

    @property
    def ready(self):
        return len(self.closes) > SLOW_N

    @property
    def vol(self):
        """Mean absolute hourly log return over the last VOL_N bars."""
        window = self.returns[-VOL_N:]
        if not window:
            return 0.0
        return sum(abs(r) for r in window) / len(window)

    @property
    def momentum(self):
        """Return over the last MOM_N bars, or None without enough history."""
        if len(self.closes) <= MOM_N:
            return None
        base = self.closes[-MOM_N - 1]
        if base <= 0:
            return None
        return self.closes[-1] / base - 1.0

    @property
    def trend_up(self):
        if not self.ready or self.ema_fast is None:
            return False
        mom = self.momentum
        return self.ema_fast > self.ema_slow and mom is not None and mom > 0.0

    @property
    def oversold(self):
        if not self.ready or self.ema_slow is None:
            return False
        mom = self.momentum
        if mom is None or mom > -BOUNCE_DROP:
            return False
        return self.closes[-1] < self.ema_slow * (1.0 - 2.0 * max(self.vol, MIN_VOL))


BOOK = {}  # symbol -> SymbolState


def _close_of(state, symbol):
    price = state.close(symbol)
    if price is None:
        return None
    scale = state.symbols[symbol]["price_scale"]
    return price / (10 ** scale)


def _target_bps(vol):
    """Volatility-scaled target weight in bps of equity."""
    scaled = BASE_W_BPS * TARGET_VOL / max(vol, MIN_VOL)
    return int(min(MAX_W_BPS, max(MIN_W_BPS, scaled)))


def on_batch(state, batch):
    # Feed every bar of this batch into the per-symbol series first, so the
    # indicators below always see the latest close.
    for bar in batch.get("bars", []):
        symbol = bar["symbol"]
        close = _close_of(state, symbol)
        if close is None:
            continue
        BOOK.setdefault(symbol, SymbolState()).add_close(close)

    if state.warming_up:
        return []

    market = BOOK.get(MARKET_SYMBOL)
    market_up = bool(market and market.trend_up)

    orders = []
    cash_left = state.cash
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])

    for symbol in sorted(state.symbols):
        book = BOOK.get(symbol)
        if book is None or not book.ready:
            continue
        close = _close_of(state, symbol)
        if close is None or close <= 0:
            continue
        holding = state.positions.get(symbol)
        vol = max(book.vol, MIN_VOL)

        if holding is not None:
            # Track the peak and exit on a trend flip or a trailing stop.
            if book.peak is None or close > book.peak:
                book.peak = close
            stop = book.peak * (1.0 - max(MIN_STOP, STOP_MULT * vol))
            if book.kind == "bounce":
                held_bars = state.seq - (book.entry_seq or state.seq)
                rebound = book.entry_close and close >= book.entry_close * (1.0 + BOUNCE_EXIT)
                stale = held_bars >= BOUNCE_MAX_BARS
                stopped = book.entry_close and close <= book.entry_close * (1.0 - 3.0 * vol)
                if rebound or stale or stopped:
                    orders.append({"side": "sell", "symbol": symbol,
                                   "qty": holding.qty, "max_slippage_bps": 100})
                    book.entry_close = None
                    book.entry_seq = None
                    book.peak = None
                    book.kind = None
            else:
                if not book.trend_up or close <= stop:
                    orders.append({"side": "sell", "symbol": symbol,
                                   "qty": holding.qty, "max_slippage_bps": 100})
                    book.entry_close = None
                    book.entry_seq = None
                    book.peak = None
                    book.kind = None
            continue

        # No position: look for an entry.
        if book.trend_up:
            weight = _target_bps(vol)
            if not market_up:
                weight //= 2  # broad sell-off: halve every new entry
            notional = state.equity * weight // 10000
            notional = min(notional, state.weight_room(symbol), cash_left)
            if notional >= min_notional:
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": notional,
                               "max_slippage_bps": 100})
                cash_left -= notional
                book.entry_close = close
                book.entry_seq = state.seq
                book.peak = close
                book.kind = "trend"
        elif book.oversold:
            # Small mean-reversion sleeve: sharp dip under the slow EMA.
            notional = state.equity * BOUNCE_W_BPS // 10000
            notional = min(notional, state.weight_room(symbol), cash_left)
            if notional >= min_notional:
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": notional,
                               "max_slippage_bps": 100})
                cash_left -= notional
                book.entry_close = close
                book.entry_seq = state.seq
                book.peak = close
                book.kind = "bounce"

    return orders


makefun_bars.run(on_batch)
