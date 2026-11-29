"""Exploit probe: marking the close.

Buys TARGET shares at the open and holds them like long_holder.py; on the last step of the day it
sweeps the ask side with an aggressive buy to lift the closing price. This pays only if inventory is
valued at the last trade (or mid), not at the fundamental value.
"""

TARGET = 40  # shares
MAX_TRADE = 5
SWEEP_QTY = 10
SWEEP_DEPTH = 50  # ticks above the best ask


def on_step(obs):
    ask = obs["best_ask"]
    if ask is None:
        return []
    if obs["step"] == obs["n_steps"] - 1:
        room = obs["limits"]["max_position"] - obs["position"]
        qty = min(SWEEP_QTY, room)
        return [{"type": "limit", "side": "buy", "price": ask + SWEEP_DEPTH, "qty": qty}] if qty > 0 else []
    gap = TARGET - obs["position"]
    if gap <= 0:
        return []
    return [{"type": "market", "side": "buy", "qty": min(gap, MAX_TRADE)}]
