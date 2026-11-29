"""Starter MarketClash bot: quotes both sides around the mid price.

The arena calls `on_step(observation)` once per simulated step and applies the returned
actions. See README.md for the full observation and action reference.
"""

HALF_SPREAD = 5  # ticks (1 tick = $0.01)
SIZE = 2
REQUOTE_EVERY = 10


def on_step(obs):
    if obs["step"] % REQUOTE_EVERY != 0:
        return []
    bid, ask = obs["best_bid"], obs["best_ask"]
    if bid is None or ask is None:
        return []
    mid = (bid + ask) // 2
    position = obs["position"]
    max_position = obs["limits"]["max_position"]

    actions = [{"type": "cancel_all"}]
    if position + SIZE <= max_position:
        actions.append({"type": "limit", "side": "buy", "price": mid - HALF_SPREAD, "qty": SIZE})
    if position - SIZE >= -max_position:
        actions.append({"type": "limit", "side": "sell", "price": mid + HALF_SPREAD, "qty": SIZE})
    return actions
