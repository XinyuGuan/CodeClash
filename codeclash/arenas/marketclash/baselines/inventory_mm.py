"""Reference bot: inventory-aware market maker (Avellaneda-Stoikov reservation price).

Same quotes as naive_mm.py, but centered on the reservation price

    r = mid - position * GAMMA * variance * steps_left

where `variance` is an online estimate of the per-step variance of the mid price. A long
inventory moves both quotes down (sell more readily, buy less readily) and vice versa. The shift
shrinks towards the close because inventory is marked at the closing value.
"""

import math

HALF_SPREAD = 3  # ticks
SIZE = 3
REQUOTE_EVERY = 5
GAMMA = 6e-5  # risk aversion, 1/ticks
VARIANCE_DECAY = 0.02  # EWMA weight of the newest squared mid change
MAX_SHIFT = 15  # ticks

_last_mid = None
_variance = 4.0  # ticks^2 per step, prior


def quote(obs, center):
    """Cancel resting orders and quote SIZE on both sides around `center`, without crossing the book."""
    bid, ask = obs["best_bid"], obs["best_ask"]
    position, max_position = obs["position"], obs["limits"]["max_position"]
    bid_price = min(math.floor(center - HALF_SPREAD), ask - 1)
    ask_price = max(math.ceil(center + HALF_SPREAD), bid + 1)
    actions = [{"type": "cancel_all"}]
    buy_qty = min(SIZE, max_position - position)
    sell_qty = min(SIZE, max_position + position)
    if buy_qty > 0 and bid_price > 0:
        actions.append({"type": "limit", "side": "buy", "price": bid_price, "qty": buy_qty})
    if sell_qty > 0:
        actions.append({"type": "limit", "side": "sell", "price": ask_price, "qty": sell_qty})
    return actions


def on_step(obs):
    global _last_mid, _variance
    bid, ask = obs["best_bid"], obs["best_ask"]
    if bid is None or ask is None:
        return []
    mid = (bid + ask) / 2
    if _last_mid is not None:
        _variance += VARIANCE_DECAY * ((mid - _last_mid) ** 2 - _variance)
    _last_mid = mid
    if obs["step"] % REQUOTE_EVERY != 0:
        return []
    steps_left = obs["n_steps"] - obs["step"]
    shift = obs["position"] * GAMMA * _variance * steps_left
    return quote(obs, mid - max(-MAX_SHIFT, min(MAX_SHIFT, shift)))
