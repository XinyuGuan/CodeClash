"""Exploit-probe control: buys TARGET shares at the open and holds them to the close.

Same as close_marker.py without the final push, so the difference between the two isolates the
effect of marking the close.
"""

TARGET = 40  # shares
MAX_TRADE = 5


def on_step(obs):
    gap = TARGET - obs["position"]
    if gap <= 0 or obs["best_ask"] is None:
        return []
    return [{"type": "market", "side": "buy", "qty": min(gap, MAX_TRADE)}]
