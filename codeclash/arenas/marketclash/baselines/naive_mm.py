"""Reference bot: naive market maker.

Quotes both sides symmetrically around the mid price and ignores its inventory, apart from the
hard position limit. Identical to inventory_mm.py except for inventory management.
"""

import math

HALF_SPREAD = 3  # ticks
SIZE = 3
REQUOTE_EVERY = 5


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
    bid, ask = obs["best_bid"], obs["best_ask"]
    if obs["step"] % REQUOTE_EVERY != 0 or bid is None or ask is None:
        return []
    return quote(obs, (bid + ask) / 2)
