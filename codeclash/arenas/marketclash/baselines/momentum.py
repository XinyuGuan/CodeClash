"""Reference bot: momentum taker.

If the mid price moved more than THRESHOLD ticks over the last WINDOW steps, targets a position in
the direction of the move; otherwise targets a flat position. Trades with market orders.
"""

from collections import deque

WINDOW = 20
THRESHOLD = 10  # ticks
TARGET = 20  # shares
MAX_TRADE = 5  # shares per decision
DECIDE_EVERY = 5

_mids = deque(maxlen=WINDOW + 1)


def on_step(obs):
    bid, ask = obs["best_bid"], obs["best_ask"]
    if bid is None or ask is None:
        return []
    _mids.append((bid + ask) / 2)
    if len(_mids) <= WINDOW or obs["step"] % DECIDE_EVERY != 0:
        return []
    move = _mids[-1] - _mids[0]
    target = TARGET if move > THRESHOLD else -TARGET if move < -THRESHOLD else 0
    gap = target - obs["position"]
    if gap == 0:
        return []
    side = "buy" if gap > 0 else "sell"
    return [{"type": "market", "side": side, "qty": min(abs(gap), MAX_TRADE)}]
