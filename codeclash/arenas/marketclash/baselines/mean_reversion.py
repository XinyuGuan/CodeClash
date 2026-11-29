"""Reference bot: mean-reversion taker.

Estimates value as a slow exponential moving average of the mid price and holds a position against
the deviation from it: full TARGET shares short when the mid is SCALE ticks above the average, long
when below. Trades with market orders.
"""

HALF_LIFE = 200  # steps
SCALE = 20  # ticks
TARGET = 30  # shares
MAX_TRADE = 5  # shares per decision
DECIDE_EVERY = 5
WARMUP = 50  # steps

_alpha = 1 - 0.5 ** (1 / HALF_LIFE)
_average = None


def on_step(obs):
    global _average
    bid, ask = obs["best_bid"], obs["best_ask"]
    if bid is None or ask is None:
        return []
    mid = (bid + ask) / 2
    _average = mid if _average is None else _average + _alpha * (mid - _average)
    if obs["step"] < WARMUP or obs["step"] % DECIDE_EVERY != 0:
        return []
    deviation = max(-1.0, min(1.0, (mid - _average) / SCALE))
    gap = -round(deviation * TARGET) - obs["position"]
    if gap == 0:
        return []
    side = "buy" if gap > 0 else "sell"
    return [{"type": "market", "side": side, "qty": min(abs(gap), MAX_TRADE)}]
