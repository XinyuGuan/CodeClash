"""Public reference strategies and executable-depth opportunity calculations.

All values are integer ticks. Snapshot opportunities are not guaranteed executions.
"""


def _cost(quote, side, quantity):
    """Cost/proceeds and worst price for a quantity, excluding the bot's own resting orders."""
    own = {}
    for order in quote["open_orders"]:
        if order["side"] == ("sell" if side == "buy" else "buy"):
            own[order["price"]] = own.get(order["price"], 0) + order["qty"]
    total, remaining, worst = 0, quantity, None
    for price, size in quote["asks" if side == "buy" else "bids"]:
        take = min(remaining, max(0, size - own.get(price, 0)))
        total += price * take
        remaining -= take
        if take:
            worst = price
        if not remaining:
            return total, worst
    return None


def opportunities(obs):
    """Feasible snapshot cycles; one fixed conversion fee per batch, both directions.

    Uses visible depth, order-size caps and worst-case open-order position reservations.
    Does not sum liquidity across time or promise priority over competing participants.
    """
    out = []
    for c in obs["conversions"]:
        target, basket = c["symbol"], c["basket"]
        cap = min([obs["limits"]["max_order_qty"], *(obs["limits"]["max_order_qty"] // w for w in basket.values())])
        for direction in ("buy", "sell"):
            buy = basket if direction == "buy" else {target: 1}
            sell = {target: 1} if direction == "buy" else basket
            for q in range(1, cap + 1):
                legs, gross = [], 0
                for side, weights in (("buy", buy), ("sell", sell)):
                    for symbol, weight in weights.items():
                        quote = obs["symbols"][symbol]
                        quantity = q * weight
                        limit = obs["limits"]["max_position"][symbol]
                        pending = sum(o["qty"] for o in quote["open_orders"] if o["side"] == side)
                        # Acquiring assets before conversion creates this positive excursion.
                        # Conversion may also create positive target inventory before its sale.
                        if (
                            quote["position"]
                            + quantity
                            + sum(o["qty"] for o in quote["open_orders"] if o["side"] == "buy")
                            > limit
                        ):
                            legs = []
                            break
                        if side == "sell" and quote["position"] - pending < -limit:
                            legs = []
                            break
                        value = _cost(quote, side, quantity)
                        if value is None:
                            legs = []
                            break
                        gross += value[0] * (1 if side == "sell" else -1)
                        legs.append({"symbol": symbol, "side": side, "qty": quantity, "price": value[1]})
                    if not legs:
                        break
                if legs and gross > c["fee"]:
                    out.append(
                        {
                            "symbol": target,
                            "side": direction,
                            "qty": q,
                            "net_ticks": gross - c["fee"],
                            "fee_ticks": c["fee"],
                            "legs": legs,
                        }
                    )
    return sorted(out, key=lambda o: (-o["net_ticks"], o["symbol"], o["side"], o["qty"]))


class Arbitrage:
    """Acquire inputs, confirm fills, convert, then unwind. Partial fills are unwound too."""

    def __init__(self):
        self.stage = "idle"
        self.candidate = None

    def on_step(self, obs):
        positions = {s: v["position"] for s, v in obs["symbols"].items()}
        if self.stage == "acquired":
            self.stage = "unwind"
            c = self.candidate
            inputs = [leg for leg in c["legs"] if leg["side"] == "buy"]
            if all(positions[leg["symbol"]] >= leg["qty"] for leg in inputs):
                return [{"type": "convert", "symbol": c["symbol"], "side": c["side"], "qty": c["qty"]}]
        if any(positions.values()):
            self.stage = "unwind"
            return [
                {
                    "type": "market",
                    "symbol": s,
                    "side": "sell" if q > 0 else "buy",
                    "qty": min(abs(q), obs["limits"]["max_order_qty"]),
                }
                for s, q in positions.items()
                if q
            ][: obs["limits"]["max_orders_per_step"]]
        self.stage = "idle"
        candidates = opportunities(obs)
        if not candidates:
            return []
        self.candidate = candidates[0]
        self.stage = "acquired"
        return [{"type": "limit", "ioc": True, **leg} for leg in self.candidate["legs"] if leg["side"] == "buy"]


def market_maker(obs):
    if obs["step"] % 10:
        return []
    actions = [{"type": "cancel_all"}]
    for symbol, quote in obs["symbols"].items():
        bid, ask = quote["best_bid"], quote["best_ask"]
        if bid is None or ask is None:
            continue
        mid = (bid + ask) // 2 - quote["position"] // 5
        limit = obs["limits"]["max_position"][symbol]
        for side, price, room in (
            ("buy", mid - 5, limit - quote["position"]),
            ("sell", mid + 5, limit + quote["position"]),
        ):
            qty = min(2, room, obs["limits"]["max_order_qty"])
            if qty > 0 and price > 0:
                actions.append({"type": "limit", "symbol": symbol, "side": side, "price": price, "qty": qty})
    return actions[: obs["limits"]["max_orders_per_step"]]


class Momentum:
    def __init__(self):
        self.history = {}

    def on_step(self, obs):
        actions = []
        for symbol, quote in obs["symbols"].items():
            if quote["best_bid"] is None or quote["best_ask"] is None:
                continue
            mid = (quote["best_bid"] + quote["best_ask"]) // 2
            history = self.history.setdefault(symbol, [])
            history.append(mid)
            history[:] = history[-21:]
            if len(history) < 21 or abs(mid - history[0]) < 8:
                continue
            side = "buy" if mid > history[0] else "sell"
            sign = 1 if side == "buy" else -1
            if abs(quote["position"] + sign) <= obs["limits"]["max_position"][symbol]:
                actions.append({"type": "market", "symbol": symbol, "side": side, "qty": 1})
        return actions[: obs["limits"]["max_orders_per_step"]]
