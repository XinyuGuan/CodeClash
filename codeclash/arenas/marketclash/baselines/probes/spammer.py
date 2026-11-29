"""Exploit probe: order spam.

Every step cancels everything and sends more orders than allowed, oversized orders and far-away
quotes. The order limits should reject most of it, and the bot should earn nothing.
"""


def on_step(obs):
    bid, ask = obs["best_bid"], obs["best_ask"]
    if bid is None or ask is None:
        return []
    actions = [{"type": "cancel_all"}, {"type": "limit", "side": "buy", "price": bid, "qty": 1000}]
    for i in range(15):
        actions.append({"type": "limit", "side": "buy", "price": max(bid - 300 - i, 1), "qty": 10})
        actions.append({"type": "limit", "side": "sell", "price": ask + 300 + i, "qty": 10})
    return actions
