"""One simulated trading day.

Time advances in discrete steps. At every step all participants (submitted bots and background
traders) decide based on the same start-of-step snapshot; their actions are then applied in a
seeded random order. This removes wall-clock latency from the competition: a bot is never
"faster" than another, it can only decide better.
"""

import random
import time
from dataclasses import dataclass, field
from typing import Any

from market.background import DEFAULT_BACKGROUND, MarketState, build_background
from market.fundamental import Activity, FundamentalValue
from market.orderbook import BUY, SELL, SIDES, Fill, OrderBook
from market.sandbox import PolicyController

DEFAULT_LIMITS = {
    "max_position": 50,
    "max_order_qty": 10,
    "max_orders_per_step": 10,
    "max_open_orders": 20,
}
MARK_MODES = ("fundamental", "last", "mid")
MARKET_PARAM_GROUPS = ("fundamental", "activity", "traders")
"""market_params: keyword arguments for FundamentalValue and Activity, and per background trader type."""
DEPTH_LEVELS = 5
REFERENCE_MAX_SPREAD = 30
"""Ticks. While the quoted spread is wider than this, the reference price does not move."""
EQUITY_SAMPLE_EVERY = 10
MAX_REJECT_SAMPLES = 5


@dataclass
class Account:
    position: int = 0
    cash: int = 0
    """In ticks."""
    orders: int = 0
    rejected: int = 0
    fills: int = 0
    volume: int = 0
    peak_equity: int = 0
    max_drawdown: int = 0
    equity_curve: list[int] = field(default_factory=list)
    reject_samples: list[str] = field(default_factory=list)

    def reject(self, step: int, reason: str) -> None:
        self.rejected += 1
        if len(self.reject_samples) < MAX_REJECT_SAMPLES:
            self.reject_samples.append(f"step {step}: {reason}")

    def mark_equity(self, price: int) -> int:
        equity = self.cash + self.position * price
        self.peak_equity = max(self.peak_equity, equity)
        self.max_drawdown = max(self.max_drawdown, self.peak_equity - equity)
        return equity


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _dollars(ticks: float) -> float:
    return round(ticks / 100.0, 2)


class TradingDay:
    def __init__(
        self,
        bots: dict[str, PolicyController],
        *,
        seed: int,
        n_steps: int,
        background_spec: str = DEFAULT_BACKGROUND,
        limits: dict[str, int] | None = None,
        mark: str = "fundamental",
        reveal_fundamental: bool = False,
        market_params: dict | None = None,
        rng_mode: str = "legacy",
        audit: bool = False,
    ) -> None:
        if mark not in MARK_MODES:
            raise ValueError(f"mark must be one of {MARK_MODES}, got {mark!r}")
        self.bots = dict(sorted(bots.items()))
        self.seed = seed
        self.n_steps = n_steps
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}
        self.audit = audit
        self.rng_mode = rng_mode
        self.mark = mark
        self.reveal_fundamental = reveal_fundamental

        self.book = OrderBook()
        params = market_params or {}
        unknown = set(params) - set(MARKET_PARAM_GROUPS)
        if unknown:
            raise ValueError(f"Unknown market_params group(s) {sorted(unknown)}; expected {MARKET_PARAM_GROUPS}")
        self.fundamental = FundamentalValue(random.Random(f"{seed}:fundamental"), **params.get("fundamental", {}))
        self.activity = Activity(random.Random(f"{seed}:activity"), **params.get("activity", {}))
        self.background = build_background(background_spec, seed, params.get("traders"), rng_mode=rng_mode)
        self.participants = list(self.bots) + [t.name for t in self.background]
        self._priority_rngs = {name: random.Random(f"{seed}:order:{name}") for name in self.participants}
        """Each participant draws its own priority every step; the order is a uniformly random permutation,
        and adding or removing a participant does not reorder the others (common random numbers)."""
        self.accounts = {name: Account() for name in self.participants}

        self.initial_reference = round(self.fundamental.value)
        self._reference = self.initial_reference
        self.last_price: int | None = None
        self.history: list[int] = []
        self.step = 0
        self._step_trades: list[Fill] = []
        self._bot_fills: dict[str, list[dict]] = {name: [] for name in self.bots}
        self._bot_fill_log: dict[str, list[list]] = {name: [] for name in self.bots}
        """Every fill of each bot as [step, side, price, qty]; logged only with reveal_fundamental."""
        self.price_log: list[list[int | None]] = []
        self.trade_log: list[list] = []
        self.fundamental_log: list[float] = []
        self.activity_log: list[float] = []

    # --- Snapshot helpers ---

    def reference(self) -> int:
        """Mid price while the spread is at most REFERENCE_MAX_SPREAD, else the last such mid.

        Background traders quote around this price. When one side of a thin book is emptied, a lone
        far-away order becomes the best price; following that mid would re-center the whole market
        on the stub quote.
        """
        bid, ask = self.book.best_bid(), self.book.best_ask()
        if bid is not None and ask is not None and ask - bid <= REFERENCE_MAX_SPREAD:
            self._reference = (bid + ask) // 2
        return self._reference

    def observation(self, name: str, previous_trades: list[Fill]) -> dict:
        account = self.accounts[name]
        return {
            "step": self.step,
            "n_steps": self.n_steps,
            "best_bid": self.book.best_bid(),
            "best_ask": self.book.best_ask(),
            "bids": self.book.depth(BUY, DEPTH_LEVELS),
            "asks": self.book.depth(SELL, DEPTH_LEVELS),
            "last_price": self.last_price,
            "trades": [[f.price, f.qty, f.aggressor] for f in previous_trades],
            "position": account.position,
            "cash": account.cash,
            "open_orders": [
                {"order_id": o.order_id, "side": o.side, "price": o.price, "qty": o.qty}
                for o in self.book.open_orders(name)
            ],
            "fills": self._bot_fills[name],
            "limits": dict(self.limits),
        }

    # --- Action handling ---

    def _apply(self, name: str, action: Any, *, is_bot: bool) -> None:
        account = self.accounts[name]
        if not isinstance(action, dict):
            account.reject(self.step, f"action must be a dict, got {type(action).__name__}")
            return
        kind = action.get("type")
        if kind == "cancel":
            order_id = _as_int(action.get("order_id"))
            if order_id is None or not self.book.cancel(name, order_id):
                account.reject(self.step, f"cancel: unknown order_id {action.get('order_id')!r}")
            return
        if kind == "cancel_all":
            self.book.cancel_all(name)
            return
        if kind not in ("limit", "market"):
            account.reject(self.step, f"unknown action type {kind!r}")
            return

        side = action.get("side")
        qty = _as_int(action.get("qty"))
        price = None
        ioc = False
        if side not in SIDES:
            account.reject(self.step, f"side must be 'buy' or 'sell', got {side!r}")
            return
        if qty is None or qty <= 0:
            account.reject(self.step, f"qty must be a positive integer, got {action.get('qty')!r}")
            return
        if kind == "limit":
            price = _as_int(action.get("price"))
            if price is None or price <= 0:
                account.reject(self.step, f"price must be a positive integer (ticks), got {action.get('price')!r}")
                return
            ioc = action.get("ioc", False)
            if not isinstance(ioc, bool):
                account.reject(self.step, f"ioc must be true or false, got {ioc!r}")
                return
        if is_bot and not self._within_limits(name, side, qty, resting=kind == "limit" and not ioc):
            return

        account.orders += 1
        _, _, fills = self.book.submit(name, side, qty, price, ioc=ioc)
        for fill in fills:
            self._settle(fill)

    def _within_limits(self, name: str, side: str, qty: int, *, resting: bool) -> bool:
        account = self.accounts[name]
        limits = self.limits
        if qty > limits["max_order_qty"]:
            account.reject(self.step, f"qty {qty} exceeds max_order_qty {limits['max_order_qty']}")
            return False
        open_orders = self.book.open_orders(name)
        if resting and len(open_orders) >= limits["max_open_orders"]:
            account.reject(self.step, f"already {len(open_orders)} open orders (max_open_orders)")
            return False
        pending = sum(o.qty for o in open_orders if o.side == side)
        if side == BUY and account.position + pending + qty > limits["max_position"]:
            account.reject(self.step, f"buy {qty} could exceed max_position {limits['max_position']}")
            return False
        if side == SELL and account.position - pending - qty < -limits["max_position"]:
            account.reject(self.step, f"sell {qty} could exceed max_position {limits['max_position']}")
            return False
        return True

    def _settle(self, fill: Fill) -> None:
        notional = fill.price * fill.qty
        buyer, seller = self.accounts[fill.buyer], self.accounts[fill.seller]
        buyer.position += fill.qty
        buyer.cash -= notional
        seller.position -= fill.qty
        seller.cash += notional
        for name, account, side in ((fill.buyer, buyer, BUY), (fill.seller, seller, SELL)):
            account.fills += 1
            account.volume += fill.qty
            if name in self._bot_fills:
                is_taker = fill.aggressor == side
                order_id = fill.taker_order_id if is_taker else fill.maker_order_id
                self._bot_fills[name].append({"order_id": order_id, "side": side, "price": fill.price, "qty": fill.qty})
                self._bot_fill_log[name].append([self.step, side, fill.price, fill.qty])
        self.last_price = fill.price
        self._step_trades.append(fill)
        self.trade_log.append([self.step, fill.price, fill.qty, fill.aggressor])

    # --- Main loop ---

    def run(self) -> dict:
        previous_trades: list[Fill] = []
        for step in range(self.n_steps):
            self.step = step
            activity = self.activity.step()
            self.fundamental.step(activity)
            state = MarketState(
                step=step,
                best_bid=self.book.best_bid(),
                best_ask=self.book.best_ask(),
                last_price=self.last_price,
                reference=self.reference(),
                history=self.history,
                fundamental=self.fundamental.value,
                flow=sum(f.qty if f.aggressor == BUY else -f.qty for f in previous_trades),
                activity=activity,
                n_steps=self.n_steps,
            )

            for name, controller in self.bots.items():
                controller.send(self.observation(name, previous_trades), step)
            deadline = time.monotonic() + max(c.timeout for c in self.bots.values()) if self.bots else 0.0
            decisions: dict[str, list] = {}
            for name, controller in self.bots.items():
                decisions[name] = controller.receive(deadline, step)
                if controller.disabled and self.book.open_orders(name):
                    self.book.cancel_all(name)
            for trader in self.background:
                decisions[trader.name] = trader.decide(
                    state, self.accounts[trader.name].position, self.book.open_orders(trader.name)
                )

            self._step_trades = []
            self._bot_fills = {name: [] for name in self.bots}
            order = sorted(self.participants, key=lambda name: (self._priority_rngs[name].random(), name))
            for name in order:
                is_bot = name in self.bots
                actions = decisions.get(name, [])
                if is_bot and len(actions) > self.limits["max_orders_per_step"]:
                    self.accounts[name].reject(step, f"{len(actions)} actions > max_orders_per_step; extra dropped")
                    actions = actions[: self.limits["max_orders_per_step"]]
                for action in actions:
                    self._apply(name, action, is_bot=is_bot)
            previous_trades = self._step_trades

            reference = self.reference()
            self.history.append(state.reference)
            self.price_log.append([self.book.best_bid(), self.book.best_ask(), self.last_price])
            if self.reveal_fundamental:
                self.fundamental_log.append(round(self.fundamental.value, 2))
                self.activity_log.append(round(activity, 3))
            for name in self.bots:
                equity = self.accounts[name].mark_equity(reference)
                if step % EQUITY_SAMPLE_EVERY == 0:
                    self.accounts[name].equity_curve.append(equity)

        return self._results()

    def _mark_price(self) -> int:
        if self.mark == "last" and self.last_price is not None:
            return self.last_price
        if self.mark == "mid":
            return self.reference()
        return round(self.fundamental.value)

    def _results(self) -> dict:
        mark_price = self._mark_price()
        bots = {}
        for name, controller in self.bots.items():
            account = self.accounts[name]
            bots[name] = {
                "pnl": _dollars(account.cash + account.position * mark_price),
                "final_position": account.position,
                "max_drawdown": _dollars(account.max_drawdown),
                "orders": account.orders,
                "rejected": account.rejected,
                "fills": account.fills,
                "volume": account.volume,
                "stp_intercepts": self.book.stp_intercepts.get(name, 0),
                **controller.stats(),
                "reject_samples": account.reject_samples,
                "equity_curve": [_dollars(e) for e in account.equity_curve],
                **({"fill_log": self._bot_fill_log[name]} if self.reveal_fundamental else {}),
            }
        background: dict[str, dict] = {}
        for trader in self.background:
            account = self.accounts[trader.name]
            summary = background.setdefault(trader.kind, {"count": 0, "pnl": 0.0, "volume": 0})
            summary["count"] += 1
            summary["pnl"] = round(summary["pnl"] + _dollars(account.cash + account.position * mark_price), 2)
            summary["volume"] += account.volume
        log = {
            "seed": self.seed,
            "n_steps": self.n_steps,
            "mark": self.mark,
            "mark_price": mark_price,
            "initial_reference": self.initial_reference,
            "bots": bots,
            "background": background,
            "prices": self.price_log,
            "trades": self.trade_log,
        }
        if self.audit:
            accounts = {
                name: {"cash_ticks": a.cash, "position": a.position, "pnl_ticks": a.cash + a.position * mark_price}
                for name, a in self.accounts.items()
            }
            log["audit"] = {
                "rng_mode": self.rng_mode,
                "accounts": accounts,
                "cash_ticks": sum(a["cash_ticks"] for a in accounts.values()),
                "position": sum(a["position"] for a in accounts.values()),
                "pnl_ticks": sum(a["pnl_ticks"] for a in accounts.values()),
            }
        if self.reveal_fundamental:
            log["fundamental"] = self.fundamental_log
            log["activity"] = self.activity_log
            log["n_jumps"] = self.fundamental.n_jumps
        return log
