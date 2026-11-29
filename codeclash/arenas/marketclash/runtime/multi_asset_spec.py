"""Validated public multi-asset contract. No simulator or sandbox imports."""

import copy
import re

LEGACY_MULTI_IMAGE = "codeclash/marketclash:multi-v1"
MULTI_IMAGE = "codeclash/marketclash:multi-v2"


def image_for_params(params):
    return MULTI_IMAGE if params.get("engine_version", "multi-v1") == "multi-v2" else LEGACY_MULTI_IMAGE


class MarketSpec:
    def __init__(self, params):
        self.params = copy.deepcopy(params)
        if not isinstance(params, dict) or set(params) - {"symbols", "conversions", "limits", "engine_version"}:
            raise ValueError("multi-asset parameters require symbols, conversions and optional limits")
        if params.get("engine_version", "multi-v1") not in ("multi-v1", "multi-v2"):
            raise ValueError("unknown multi-asset engine_version")
        symbols = params.get("symbols")
        if not isinstance(symbols, dict) or not symbols:
            raise ValueError("symbols must be a nonempty object")
        self.symbols = tuple(sorted(symbols))
        for symbol, config in symbols.items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", symbol) or not isinstance(config, dict):
                raise ValueError("invalid symbol or symbol configuration")
            if set(config) - {"fundamental", "activity", "traders", "background", "same_value_as"}:
                raise ValueError(f"unknown parameters for {symbol}")
        self.conversions = {}
        for c in params.get("conversions", []):
            if not isinstance(c, dict) or set(c) != {"symbol", "basket", "unit", "fee"}:
                raise ValueError("conversion requires symbol, basket, unit and fee")
            target, basket = c["symbol"], c["basket"]
            if target not in symbols or target in self.conversions:
                raise ValueError("unknown or duplicate conversion symbol")
            if type(c["unit"]) is not int or c["unit"] != 1:
                raise ValueError("multi-v1 supports unit=1 integer baskets")
            if type(c["fee"]) is not int or c["fee"] < 0:
                raise ValueError("conversion fee must be nonnegative integer ticks")
            if not isinstance(basket, dict) or not basket:
                raise ValueError("basket must be nonempty")
            if any(s not in symbols or s == target or type(q) is not int or q <= 0 for s, q in basket.items()):
                raise ValueError("invalid basket components")
            self.conversions[target] = copy.deepcopy(c)
        self.dependencies = {}
        for symbol, config in symbols.items():
            alias = config.get("same_value_as")
            basket = self.conversions.get(symbol, {}).get("basket")
            if alias is not None:
                if alias not in symbols or alias == symbol or (basket and basket != {alias: 1}):
                    raise ValueError("alias must match its conversion basket")
                basket = {alias: 1}
            if basket and ("fundamental" in config or "activity" in config):
                raise ValueError("derived assets cannot have independent fundamental/activity parameters")
            self.dependencies[symbol] = basket or {}
        self.value_order = []
        visiting = set()

        def visit(symbol):
            if symbol in visiting:
                raise ValueError("cyclic asset values")
            if symbol in self.value_order:
                return
            visiting.add(symbol)
            for component in self.dependencies[symbol]:
                visit(component)
            visiting.remove(symbol)
            self.value_order.append(symbol)

        for symbol in self.symbols:
            visit(symbol)
        limits = params.get("limits", {})
        if not isinstance(limits, dict) or set(limits) - {
            "max_position",
            "max_order_qty",
            "max_orders_per_step",
            "max_open_orders",
        }:
            raise ValueError("unknown limits")
        positions = limits.get("max_position", 50)
        if type(positions) is int:
            positions = dict.fromkeys(self.symbols, positions)
        if not isinstance(positions, dict) or set(positions) != set(self.symbols):
            raise ValueError("max_position must specify every symbol")
        self.limits = {
            "max_position": dict(positions),
            "max_order_qty": limits.get("max_order_qty", 10),
            "max_orders_per_step": limits.get("max_orders_per_step", 10),
            "max_open_orders": limits.get("max_open_orders", 20),
        }
        values = [*positions.values(), *(v for k, v in self.limits.items() if k != "max_position")]
        if any(type(v) is not int or v <= 0 for v in values):
            raise ValueError("limits must be positive integers")

    def validation_observation(self, steps=1000):
        return {
            "step": 0,
            "n_steps": steps,
            "cash": 0,
            "symbols": {
                s: {
                    "best_bid": 9995,
                    "best_ask": 10005,
                    "bids": [[9995, 5]],
                    "asks": [[10005, 5]],
                    "last_price": 10000,
                    "trades": [],
                    "position": 0,
                    "open_orders": [],
                    "fills": [],
                }
                for s in self.symbols
            },
            "limits": copy.deepcopy(self.limits),
            "conversions": list(self.conversions.values()),
            "rejects": [],
            "conversion_fills": [],
        }
