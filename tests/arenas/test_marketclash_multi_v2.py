"""Existing multi-asset accounting and random-input regression checks."""
import copy
import json
import random

import pytest

from tests.arenas.test_marketclash_multi import ARENA, Bot, invariant, pair

# isort: split
# The shared fixture above initializes the standalone runtime import paths.
from market.multi_asset import MultiAssetTradingDay
from multi_asset_strategy import Momentum, opportunities


def test_audit_without_strategy_dependency_and_optional_trusted_probe():
    params = pair()
    plain = MultiAssetTradingDay({}, seed=7, n_steps=3, market_params=params, background_spec="", audit=True).run()
    called = []

    def probe(obs):
        called.append(obs)
        return opportunities(obs)

    audited = MultiAssetTradingDay(
        {}, seed=7, n_steps=3, market_params=params, background_spec="", audit=True, opportunity_probe=probe
    ).run()
    assert len(called) == 3
    assert plain["audit"] == audited["audit"]
    assert plain["prices"] == audited["prices"]


@pytest.mark.parametrize("mark", ["fundamental", "last", "mid"])
@pytest.mark.parametrize("kind", ["pair", "basket"])
def test_random_actions_preserve_accounts_limits_and_failed_conversions(kind, mark):
    params = json.loads((ARENA / "markets" / f"multi-{kind}-v1.json").read_text())
    rng = random.Random(807)
    symbols = sorted(params["symbols"])

    def policy(obs):
        return [
            {
                "type": rng.choice(("limit", "market", "convert", "cancel", "cancel_all")),
                "symbol": rng.choice([*symbols, "missing"]),
                "side": rng.choice(("buy", "sell", "bad")),
                "qty": rng.choice((1, 2, 31, True, "3", -1)),
                "price": rng.randrange(9900, 10100),
                "order_id": rng.randrange(1, 100),
            }
            for _ in range(6)
        ]

    day = MultiAssetTradingDay(
        {"A": Bot(policy), "B": Bot(policy)}, seed=91, n_steps=80, market_params=params, mark=mark
    )
    apply = day._apply
    counts = {"checks": 0, "conversions": 0}

    def checked(name, action, *, is_bot):
        before = {n: (a.cash, dict(a.positions)) for n, a in day.accounts.items()}
        previous = len(day.conversion_log)
        result = apply(name, action, is_bot=is_bot)
        invariant(day)
        for bot in day.bots:
            for symbol in day.symbols:
                position = day.accounts[bot].positions[symbol]
                orders = day.books[symbol].open_orders(bot)
                assert position + sum(o.qty for o in orders if o.side == "buy") <= day.limits["max_position"][symbol]
                assert position - sum(o.qty for o in orders if o.side == "sell") >= -day.limits["max_position"][symbol]
        if is_bot and action.get("type") == "convert":
            if len(day.conversion_log) == previous:
                assert before == {n: (a.cash, dict(a.positions)) for n, a in day.accounts.items()}
            else:
                counts["conversions"] += 1
        counts["checks"] += 1
        return result

    day._apply = checked
    result = day.run()
    assert counts["checks"] > 900 and counts["conversions"] > 0
    assert sum(v["rejected"] for v in result["bots"].values()) > 100
    if kind == "basket" and mark == "fundamental":
        assert result["mark_price"]["F"] == result["mark_price"]["A"] + result["mark_price"]["B"]


def test_unrelated_symbol_preserves_prices_for_a_policy_that_ignores_it():
    params = json.loads((ARENA / "markets/multi-pair-v1.json").read_text())

    def simulate(params):
        momentum = Momentum()

        def policy(obs):
            obs["symbols"] = {s: obs["symbols"][s] for s in ("A", "B")}
            return momentum.on_step(obs)

        return MultiAssetTradingDay(
            {"bot": Bot(policy)}, seed=19, n_steps=100, market_params=params, reveal_fundamental=True
        ).run()

    original = simulate(params)
    extra = copy.deepcopy(params)
    extra["symbols"]["C"] = {"background": "noise=2,mm=1"}
    extra["limits"]["max_position"]["C"] = 30
    expanded = simulate(extra)
    for key in ("prices", "trades", "fundamental"):
        assert all(original[key][s] == expanded[key][s] for s in ("A", "B"))
    assert original["bots"]["bot"]["pnl"] == expanded["bots"]["bot"]["pnl"]


