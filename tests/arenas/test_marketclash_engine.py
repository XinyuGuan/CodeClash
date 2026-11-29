"""Tests for the MarketClash runtime (order book, trading day, bot sandbox, runner).

The runtime is the arena's /workspace and is not part of the codeclash package, so it is
imported from its directory. Runner tests spawn real bot processes but need no Docker.
"""

import json
import random
import sys
from pathlib import Path

import pytest

RUNTIME_DIR = Path(__file__).resolve().parents[2] / "codeclash" / "arenas" / "marketclash" / "runtime"
sys.path.insert(0, str(RUNTIME_DIR))

import run_market  # noqa: E402
from market.background import (  # noqa: E402
    FundamentalTrader,
    InstitutionalTrader,
    MarketMaker,
    MarketState,
    NoiseTrader,
)
from market.orderbook import BUY, SELL, OrderBook  # noqa: E402
from market.simulation import TradingDay  # noqa: E402


class TestOrderBook:
    def test_price_time_priority(self):
        book = OrderBook()
        book.submit("a", SELL, 2, 101)
        book.submit("b", SELL, 2, 101)
        book.submit("c", SELL, 2, 100)

        _, resting, fills = book.submit("taker", BUY, 5, None)

        assert resting is None
        assert [(f.seller, f.price, f.qty) for f in fills] == [("c", 100, 2), ("a", 101, 2), ("b", 101, 1)]
        assert book.depth(SELL) == [[101, 1]]

    def test_fills_at_maker_price_and_rests_remainder(self):
        book = OrderBook()
        book.submit("maker", SELL, 1, 101)

        order_id, resting, fills = book.submit("taker", BUY, 3, 105)

        assert [(f.price, f.qty, f.aggressor) for f in fills] == [(101, 1, BUY)]
        assert resting is not None and resting.qty == 2 and resting.price == 105
        assert book.best_bid() == 105 and book.best_ask() is None
        assert book.open_orders("taker")[0].order_id == order_id

    def test_market_order_drops_unfilled_quantity(self):
        book = OrderBook()
        book.submit("maker", BUY, 1, 99)

        _, resting, fills = book.submit("taker", SELL, 4, None)

        assert resting is None
        assert sum(f.qty for f in fills) == 1
        assert book.best_bid() is None and book.best_ask() is None

    def test_self_trade_prevention_cancels_incoming(self):
        book = OrderBook()
        book.submit("a", SELL, 2, 100)

        _, resting, fills = book.submit("a", BUY, 2, 100)

        assert resting is None and fills == []
        assert book.stp_intercepts == {"a": 1}
        assert book.depth(SELL) == [[100, 2]]

    def test_ioc_limit_drops_remainder(self):
        book = OrderBook()
        book.submit("maker", SELL, 1, 100)
        book.submit("maker", SELL, 1, 103)

        _, resting, fills = book.submit("taker", BUY, 3, 101, ioc=True)

        assert [(f.price, f.qty) for f in fills] == [(100, 1)]
        assert resting is None and book.best_bid() is None
        assert book.depth(SELL) == [[103, 1]]

    def test_cancel_requires_owner(self):
        book = OrderBook()
        order_id, _, _ = book.submit("a", BUY, 1, 99)

        assert book.cancel("b", order_id) is False
        assert book.cancel("a", order_id) is True
        assert book.best_bid() is None


class FakeController:
    """In-process stand-in for PolicyController that replays a fixed policy."""

    timeout = 0.05
    disabled = False

    def __init__(self, policy):
        self.policy = policy
        self._obs = None

    def send(self, observation, step):
        self._obs = observation

    def receive(self, deadline, step):
        return self.policy(self._obs)

    def stats(self):
        return {"decisions": 0, "timeouts": 0, "skipped_steps": 0, "errors": 0, "disabled": False, "error_samples": []}


class TestTradingDay:
    def test_same_seed_same_day(self):
        first = TradingDay({}, seed=3, n_steps=200).run()
        second = TradingDay({}, seed=3, n_steps=200).run()
        other = TradingDay({}, seed=4, n_steps=200).run()

        assert first == second
        assert first["trades"] and first["trades"] != other["trades"]

    def test_trading_is_zero_sum(self):
        day = TradingDay(
            {"bot": FakeController(lambda obs: [{"type": "market", "side": BUY, "qty": 1}])}, seed=1, n_steps=100
        )
        day.run()

        assert sum(a.position for a in day.accounts.values()) == 0
        assert sum(a.cash for a in day.accounts.values()) == 0

    def test_bot_limits_are_enforced(self):
        def policy(obs):
            return [{"type": "market", "side": BUY, "qty": 10}, {"type": "limit", "side": BUY, "price": 1.5, "qty": 1}]

        day = TradingDay({"bot": FakeController(policy)}, seed=1, n_steps=100)
        result = day.run()["bots"]["bot"]

        assert abs(day.accounts["bot"].position) <= day.limits["max_position"]
        assert result["rejected"] > 0
        assert any("price must be a positive integer" in s for s in result["reject_samples"])

    def test_ioc_orders_do_not_rest(self):
        def policy(obs):
            return [
                {"type": "limit", "side": BUY, "price": 1, "qty": 1, "ioc": True},
                {"type": "limit", "side": BUY, "price": 1, "qty": 1, "ioc": "yes"},
            ]

        day = TradingDay({"bot": FakeController(policy)}, seed=1, n_steps=50)
        result = day.run()["bots"]["bot"]

        assert day.book.open_orders("bot") == []
        assert result["orders"] == 50 and result["rejected"] == 50
        assert all("ioc must be true or false" in s for s in result["reject_samples"])

    def test_far_quotes_do_not_move_the_market(self):
        """Regression: a lone far-away quote on a thin book used to re-center the background on it."""

        def stub_quotes(obs):
            if obs["best_bid"] is None or obs["best_ask"] is None:
                return []
            return [
                {"type": "cancel_all"},
                {"type": "limit", "side": BUY, "price": obs["best_bid"] - 300, "qty": 10},
                {"type": "limit", "side": SELL, "price": obs["best_ask"] + 300, "qty": 10},
            ]

        result = TradingDay({"bot": FakeController(stub_quotes)}, seed=1_000_000, n_steps=1000).run()

        assert result["bots"]["bot"]["fills"] == 0

    def test_idle_bot_does_not_change_the_day(self):
        """Common random numbers across lineups: a participant that never trades changes nothing."""

        def quote(obs):
            if obs["step"] % 10 or obs["best_bid"] is None or obs["best_ask"] is None:
                return []
            return [
                {"type": "cancel_all"},
                {"type": "limit", "side": BUY, "price": obs["best_bid"], "qty": 2},
                {"type": "limit", "side": SELL, "price": obs["best_ask"], "qty": 2},
            ]

        alone = TradingDay({"bot": FakeController(quote)}, seed=5, n_steps=300).run()
        with_idle = TradingDay(
            {"bot": FakeController(quote), "idle": FakeController(lambda obs: [])}, seed=5, n_steps=300
        ).run()

        assert with_idle["bots"]["bot"] == alone["bots"]["bot"]
        assert with_idle["trades"] == alone["trades"]

    def test_noise_traders_replenish_the_consumed_side(self):
        def orders(flow, random_side):
            trader = NoiseTrader(
                "noise0", random.Random(1), rate=1.0, market_prob=0.0, replenish=1.0, replenish_random_side=random_side
            )
            state = MarketState(0, 990, 1010, None, 1000, [], 0.0, flow=flow)
            return [trader.decide(state, 0, [])[0] for _ in range(200)]

        after_buying = orders(3, False)
        assert all(o["side"] == SELL and 1001 <= o["price"] <= 1020 for o in after_buying)
        assert all(o["side"] == BUY and 980 <= o["price"] <= 999 for o in orders(-3, False))
        # The control rests the same orders on a random side.
        control = orders(3, True)
        assert {o["side"] for o in control} == {BUY, SELL}
        assert all(o["price"] > 1000 if o["side"] == SELL else o["price"] < 1000 for o in control)
        assert [o["qty"] for o in control] == [o["qty"] for o in after_buying]

    def test_learning_fundamental_traders_value_at_the_close(self):
        def resting_price(value_at_close):
            trader = FundamentalTrader(
                "fundamental0", random.Random(2), noise_sd=0.001, rate=1.0, learn=True, value_at_close=value_at_close
            )
            for step, value in ((0, 1000.0), (100, 1100.0)):
                state = MarketState(step, None, None, None, 1000, [], value, n_steps=1000)
                actions = trader.decide(state, 0, [])
            return actions[-1]["price"]

        # An almost exact observation at step 100 sets the estimate to 1100. The value at the close keeps only
        # (1 - 0.005) ** 899 of the gap to the daily mean of 1000, about 1 tick.
        assert resting_price(False) in (1100 - 6, 1100 + 6)
        assert resting_price(True) in (1001 - 6, 1001 + 6)

    def test_learning_fundamental_traders_with_a_random_walk_fundamental(self):
        trader = FundamentalTrader("fundamental0", random.Random(2), rate=1.0, learn=True, kappa=0.0)
        for step in (0, 100):
            trader.decide(MarketState(step, None, None, None, 1000, [], 1100.0, n_steps=1000), 0, [])

        # kappa = 0: over 100 steps the prior variance grows by 100 per-step variances (2^2 + 0.002 * 60^2),
        # and the observation (noise variance 30^2) is weighed against it.
        prior_variance = 100 * (2.0**2 + 0.002 * 60.0**2)
        assert trader.variance == pytest.approx(30.0**2 * prior_variance / (30.0**2 + prior_variance))
        # Nothing reverts, so the closing value is the estimate itself.
        assert trader._valuation(
            MarketState(100, None, None, None, 1000, [], 1100.0, n_steps=1000), trader.estimate
        ) == (pytest.approx(trader.estimate))

    def test_institutions_split_parent_orders(self):
        def children(shuffle):
            trader = InstitutionalTrader("institution0", random.Random(3), child_rate=1.0, shuffle_sides=shuffle)
            out = []
            for step in range(400):
                state = MarketState(step, None, None, None, 1000, [], 0.0)
                (order,) = trader.decide(state, 0, [])
                out.append((order["side"], order["qty"], order["ioc"], trader.remaining))
            return out

        split, shuffled = children(False), children(True)
        # One parent order at a time: its children share a side, and a new side is drawn only when it is done.
        for (side, qty, ioc, _), (next_side, _, _, _), (_, _, _, left) in zip(split, split[1:], split, strict=False):
            assert qty == 1 and ioc
            assert next_side == side or left == 0
        sizes = [left + 1 for i, (*_, left) in enumerate(split) if i == 0 or split[i - 1][3] == 0]
        assert len(sizes) > 3 and all(5 <= size <= 450 for size in sizes)
        # The control has the same schedule, but every child takes its own side.
        assert [left for *_, left in shuffled] == [left for *_, left in split]
        assert sum(a[0] != b[0] for a, b in zip(shuffled, shuffled[1:], strict=False)) > 100

    def test_belief_market_maker_moves_only_on_unexpected_flow(self):
        def beliefs(persistence, flows, reference=1000):
            maker = MarketMaker(
                "mm0", random.Random(0), requote_every=1, belief_impact=0.5, flow_persistence=persistence
            )
            out = []
            for step, flow in enumerate(flows):
                state = MarketState(step, None, None, None, reference + 7 * step, [], 0.0, flow=flow)
                actions = maker.decide(state, 0, [])
                out.append((maker.belief, actions[1]["price"], actions[2]["price"]))
            return out

        # Flow that the AR(1) forecast fully predicts leaves the belief in place after the first surprise.
        assert [b for b, _, _ in beliefs(1.0, [0, 4, 4, 4])] == [1000, 1002, 1002, 1002]
        # Without persistence every share is news.
        assert [b for b, _, _ in beliefs(0.0, [0, 4, 4, 4])] == [1000, 1002, 1004, 1006]
        # Quotes are centred on the belief, not on the moving reference price.
        assert beliefs(0.0, [0, 4])[-1][1:] == (1002 - 4, 1002 + 4)

    def test_market_params_default_to_the_original_market(self):
        explicit = {
            "activity": {"sd": 0.0},
            "traders": {
                "mm": {"flow_impact": 0.0, "value_weight": 0.0, "belief_impact": 0.0},
                "noise": {"replenish": 0.0},
                "fundamental": {"learn": False},
            },
        }
        default = TradingDay({}, seed=11, n_steps=200).run()

        assert TradingDay({}, seed=11, n_steps=200, market_params=explicit).run() == default
        assert TradingDay({}, seed=11, n_steps=200, market_params={"activity": {"sd": 1.0}}).run() != default

    def test_unknown_market_params_are_rejected(self):
        with pytest.raises(ValueError, match="market_params"):
            TradingDay({}, seed=1, n_steps=10, market_params={"fundamentals": {}})
        with pytest.raises(ValueError, match="trader type"):
            TradingDay({}, seed=1, n_steps=10, market_params={"traders": {"maker": {}}})

    def test_value_anchored_market_makers_track_the_fundamental(self):
        def gap(params):
            day = TradingDay({}, seed=5, n_steps=1000, reveal_fundamental=True, market_params=params).run()
            mids = [(b + a) / 2 for b, a, _ in day["prices"] if b is not None and a is not None]
            return sum(abs(m - f) for m, f in zip(mids, day["fundamental"], strict=False)) / len(mids)

        assert gap({"traders": {"mm": {"value_weight": 1.0, "value_noise_sd": 3.0}}}) < gap({})

    def test_fundamental_hidden_unless_revealed(self):
        hidden = TradingDay({}, seed=1, n_steps=20).run()
        revealed = TradingDay({}, seed=1, n_steps=20, reveal_fundamental=True).run()

        assert "fundamental" not in hidden
        assert len(revealed["fundamental"]) == 20


BOTS = {
    "good": (RUNTIME_DIR / "trader.py").read_text(),
    "crasher": "def on_step(obs):\n    raise ValueError('boom')\n",
    "sleeper": "import time\n\ndef on_step(obs):\n    time.sleep(0.2)\n    return []\n",
    "noimport": "import nonexistent_module_xyz\n",
}


def write_bots(tmp_path: Path, names: list[str]) -> list[str]:
    args = []
    for name in names:
        path = tmp_path / "bots" / name / "trader.py"
        path.parent.mkdir(parents=True)
        path.write_text(BOTS[name])
        args.append(f"--agent={name}={path}")
    return args


class TestRunner:
    def test_runner_simulates_the_shipped_market_by_default(self, tmp_path):
        agents = write_bots(tmp_path, ["good"])
        shipped = json.loads(run_market.DEFAULT_MARKET_PARAMS.read_text())

        run_market.main([*agents, "--sims=1", "--steps=20", f"--output={tmp_path / 'a' / 'r.json'}"])
        run_market.main(
            [*agents, "--sims=1", "--steps=20", "--market-params={}", f"--output={tmp_path / 'b' / 'r.json'}"]
        )

        assert json.loads((tmp_path / "a" / "r.json").read_text())["config"]["market_params"] == shipped
        assert json.loads((tmp_path / "b" / "r.json").read_text())["config"]["market_params"] == {}

    def test_misbehaving_bots_are_contained(self, tmp_path):
        output = tmp_path / "out" / "market_results.json"
        agents = write_bots(tmp_path, ["good", "crasher", "sleeper", "noimport"])

        assert run_market.main([*agents, "--sims=1", "--steps=60", f"--output={output}"]) == 0

        players = json.loads(output.read_text())["players"]
        assert players["good"]["decisions"] == 60 and players["good"]["errors"] == 0
        assert players["crasher"]["days_disabled"] == 1
        assert "ValueError: boom" in players["crasher"]["error_samples"][0]
        assert players["sleeper"]["timeouts"] >= 1
        assert players["noimport"]["days_disabled"] == 1
        assert "startup error" in players["noimport"]["error_samples"][0]
        assert (tmp_path / "out" / "days" / "day_0.json").exists()

    def test_seed_file_matches_seed(self, tmp_path):
        bot = write_bots(tmp_path, ["good"])
        (tmp_path / "seed").write_text("12345\n")

        run_market.main([*bot, "--sims=1", "--steps=50", "--seed=12345", f"--output={tmp_path / 'a' / 'r.json'}"])
        run_market.main(
            [
                *bot,
                "--sims=1",
                "--steps=50",
                f"--seed-file={tmp_path / 'seed'}",
                f"--output={tmp_path / 'b' / 'r.json'}",
            ]
        )

        assert (tmp_path / "a" / "days" / "day_0.json").read_text() == (
            tmp_path / "b" / "days" / "day_0.json"
        ).read_text()
        assert (tmp_path / "b").stat().st_mode & 0o777 != 0o700, "log directory permissions are restored"

    def test_each_bot_gets_its_own_uid(self):
        uids = run_market.bot_uids({"b": "/b/trader.py", "a": "/a/trader.py"})

        assert uids == {"a": run_market.BOT_UID_BASE, "b": run_market.BOT_UID_BASE + 1}

    def test_private_bot_dirs_leaves_directories_as_found(self, tmp_path):
        agents = {name: str(tmp_path / name / "trader.py") for name in ("a", "b")}
        for path in agents.values():
            Path(path).parent.mkdir()
            Path(path).write_text("")
        before = {p: (p.stat().st_uid, p.stat().st_mode) for p in tmp_path.rglob("*")}

        with run_market.private_bot_dirs(agents, run_market.bot_uids(agents)):
            pass

        assert {p: (p.stat().st_uid, p.stat().st_mode) for p in tmp_path.rglob("*")} == before

    def test_bots_do_not_get_the_day_seed(self):
        assert run_market.bot_seed(12345) != 12345
        assert run_market.bot_seed(12345) == run_market.bot_seed(12345) != run_market.bot_seed(12346)

    def test_agent_order_does_not_change_results(self, tmp_path):
        good = BOTS["good"]
        for name in ("a", "b"):
            (tmp_path / name).mkdir()
            (tmp_path / name / "trader.py").write_text(good)
        a, b = f"--agent=a={tmp_path / 'a' / 'trader.py'}", f"--agent=b={tmp_path / 'b' / 'trader.py'}"

        run_market.main([a, b, "--sims=1", "--steps=100", f"--output={tmp_path / 'r1' / 'r.json'}"])
        run_market.main([b, a, "--sims=1", "--steps=100", f"--output={tmp_path / 'r2' / 'r.json'}"])

        day1 = (tmp_path / "r1" / "days" / "day_0.json").read_text()
        day2 = (tmp_path / "r2" / "days" / "day_0.json").read_text()
        assert day1 == day2
