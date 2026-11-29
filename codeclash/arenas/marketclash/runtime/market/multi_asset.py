"""Independent multi-asset engine. The legacy TradingDay path is unchanged."""

import copy
import itertools
import time
from dataclasses import dataclass, field

from multi_asset_spec import MarketSpec

from market.background import DEFAULT_BACKGROUND, TRADER_TYPES, MarketState, parse_background_spec
from market.fundamental import Activity, FundamentalValue
from market.orderbook import BUY, SELL, SIDES, OrderBook
from market.random_inputs import EventRandom
from market.simulation import DEPTH_LEVELS, EQUITY_SAMPLE_EVERY, MARK_MODES, REFERENCE_MAX_SPREAD, _as_int, _dollars

CLEARING = "__conversion_clearing__"


@dataclass
class MultiAssetAccount:
    positions: dict[str, int]
    cash: int = 0
    orders: int = 0
    rejected: int = 0
    fills: int = 0
    volume: int = 0
    conversions: int = 0
    conversion_fees: int = 0
    peak_equity: int = 0
    max_drawdown: int = 0
    equity_curve: list[int] = field(default_factory=list)
    reject_samples: list[str] = field(default_factory=list)

    def equity(self, prices):
        return self.cash + sum(q * prices[s] for s, q in self.positions.items())


class MultiAssetTradingDay:
    def __init__(
        self,
        bots,
        *,
        seed,
        n_steps,
        market_params,
        background_spec=DEFAULT_BACKGROUND,
        mark="fundamental",
        reveal_fundamental=False,
        rng_mode="keyed_v1",
        audit=False,
        opportunity_probe=None,
    ):
        self.spec = MarketSpec(market_params)
        if mark not in MARK_MODES or n_steps <= 0:
            raise ValueError("invalid mark or n_steps")
        if rng_mode != "keyed_v1":
            raise ValueError("multi-asset markets require keyed_v1")
        self.bots = dict(sorted(bots.items()))
        self.seed, self.n_steps, self.mark = seed, n_steps, mark
        self.reveal_fundamental, self.audit = reveal_fundamental, audit
        self.opportunity_probe = opportunity_probe
        self.symbols, self.limits = self.spec.symbols, self.spec.limits
        ids = itertools.count(1)
        self.books = {s: OrderBook(lambda: next(ids)) for s in self.symbols}
        self.fundamentals, self.activities = {}, {}
        self.values, self.activity_values = {}, {}
        self.background = []
        overrides = {}
        if ":" in background_spec:
            for item in background_spec.split(";"):
                symbol, _, spec = item.partition(":")
                if symbol not in self.symbols or symbol in overrides:
                    raise ValueError("unknown or duplicate background symbol")
                overrides[symbol] = spec
        for s in self.spec.value_order:
            config = self.spec.params["symbols"][s]
            if not self.spec.dependencies[s]:
                self.fundamentals[s] = FundamentalValue(
                    EventRandom(seed, f"fundamental:{s}").at(-1, "initial"), **config.get("fundamental", {})
                )
                self.activities[s] = Activity(
                    EventRandom(seed, f"activity:{s}").at(-1, "initial"), **config.get("activity", {})
                )
            bg = overrides.get(s, config.get("background", DEFAULT_BACKGROUND))
            if background_spec != DEFAULT_BACKGROUND and ":" not in background_spec:
                bg = background_spec
            params = config.get("traders", {})
            if set(params) - set(TRADER_TYPES):
                raise ValueError("unknown background trader parameters")
            for kind, count in parse_background_spec(bg).items():
                if count < 0:
                    raise ValueError("background counts must be nonnegative")
                for i in range(count):
                    name = f"{s}.{kind}{i}"
                    trader = TRADER_TYPES[kind](name, EventRandom(seed, name), **params.get(kind, {}))
                    self.background.append((s, trader))
        self.participants = list(self.bots) + [t.name for _, t in self.background]
        if CLEARING in self.participants or len(set(self.participants)) != len(self.participants):
            raise ValueError("participant names must be unique and cannot use the clearing account name")
        self.accounts = {n: MultiAssetAccount(dict.fromkeys(self.symbols, 0)) for n in [*self.participants, CLEARING]}
        self._update_values()
        self.initial_reference = {s: round(self.values[s]) for s in self.symbols}
        self._reference = dict(self.initial_reference)
        self.last_price = dict.fromkeys(self.symbols)
        self.history = {s: [] for s in self.symbols}
        self.step = 0
        self._step_trades = {s: [] for s in self.symbols}
        self._bot_fills = {n: {s: [] for s in self.symbols} for n in self.bots}
        self._rejects = {n: [] for n in self.participants}
        self._conversion_fills = {n: [] for n in self.participants}
        self.price_log = {s: [] for s in self.symbols}
        self.trade_log = {s: [] for s in self.symbols}
        self.fundamental_log = {s: [] for s in self.symbols}
        self.activity_log = {s: [] for s in self.symbols}
        self.fill_log = {n: {s: [] for s in self.symbols} for n in self.bots}
        self.conversion_log, self.reject_log = [], []
        self.opportunity_log = []

    def _update_values(self):
        for s in self.spec.value_order:
            basket = self.spec.dependencies[s]
            self.values[s] = (
                sum(q * self.values[c] for c, q in basket.items()) if basket else self.fundamentals[s].value
            )
            self.activity_values[s] = (
                sum(self.activity_values[c] for c in basket) / len(basket) if basket else self.activities[s].value
            )

    def _advance_values(self):
        for s, process in self.fundamentals.items():
            activity = self.activities[s]
            activity._rng = EventRandom(self.seed, f"activity:{s}").at(self.step, "innovation")
            process._rng = EventRandom(self.seed, f"fundamental:{s}").at(self.step, "innovation")
            process.step(activity.step())
        self._update_values()

    def reference(self, symbol):
        book = self.books[symbol]
        bid, ask = book.best_bid(), book.best_ask()
        if bid is not None and ask is not None and ask - bid <= REFERENCE_MAX_SPREAD:
            self._reference[symbol] = (bid + ask) // 2
        return self._reference[symbol]

    def observation(self, name, previous_trades):
        account = self.accounts[name]
        return {
            "step": self.step,
            "n_steps": self.n_steps,
            "cash": account.cash,
            "symbols": {
                s: {
                    "best_bid": b.best_bid(),
                    "best_ask": b.best_ask(),
                    "bids": b.depth(BUY, DEPTH_LEVELS),
                    "asks": b.depth(SELL, DEPTH_LEVELS),
                    "last_price": self.last_price[s],
                    "trades": [[f.price, f.qty, f.aggressor] for f in previous_trades[s]],
                    "position": account.positions[s],
                    "open_orders": [
                        {"order_id": o.order_id, "side": o.side, "price": o.price, "qty": o.qty}
                        for o in b.open_orders(name)
                    ],
                    "fills": copy.deepcopy(self._bot_fills[name][s]),
                }
                for s, b in self.books.items()
            },
            "limits": copy.deepcopy(self.limits),
            "conversions": copy.deepcopy(list(self.spec.conversions.values())),
            "rejects": list(self._rejects[name]),
            "conversion_fills": copy.deepcopy(self._conversion_fills[name]),
        }

    def _reject(self, name, reason):
        account = self.accounts[name]
        text = f"step {self.step}: {reason}"
        account.rejected += 1
        if len(account.reject_samples) < 5:
            account.reject_samples.append(text)
        self._rejects[name].append(text)
        self.reject_log.append({"step": self.step, "participant": name, "reason": reason})
        return False

    def _position_allowed(self, name, delta):
        account = self.accounts[name]
        for s, change in delta.items():
            position = account.positions[s] + change
            orders = self.books[s].open_orders(name)
            buys = sum(o.qty for o in orders if o.side == BUY)
            sells = sum(o.qty for o in orders if o.side == SELL)
            limit = self.limits["max_position"][s]
            if position + buys > limit or position - sells < -limit:
                return self._reject(name, f"position_limit: {s}, including resting orders")
        return True

    def _convert(self, name, symbol, side, qty):
        conversion = self.spec.conversions.get(symbol)
        if conversion is None:
            return self._reject(name, "conversion: symbol is not convertible")
        sign = 1 if side == BUY else -1
        delta = {symbol: sign * qty}
        delta.update({s: -sign * qty * weight for s, weight in conversion["basket"].items()})
        if not self._position_allowed(name, delta):
            return None
        account, clearing = self.accounts[name], self.accounts[CLEARING]
        for s, change in delta.items():
            account.positions[s] += change
            clearing.positions[s] -= change
        account.cash -= conversion["fee"]
        clearing.cash += conversion["fee"]
        account.conversions += 1
        account.conversion_fees += conversion["fee"]
        event = {
            "step": self.step,
            "participant": name,
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "fee": conversion["fee"],
            "positions_delta": delta,
        }
        self.conversion_log.append(event)
        self._conversion_fills[name].append(event)
        return None

    def _apply(self, name, action, *, is_bot):
        if not isinstance(action, dict):
            return self._reject(name, "action: must be an object")
        kind, symbol = action.get("type"), action.get("symbol")
        if kind == "cancel":
            oid = _as_int(action.get("order_id"))
            if oid is not None and any(b.cancel(name, oid) for b in self.books.values()):
                return None
            return self._reject(name, "cancel: unknown order_id")
        if kind == "cancel_all":
            if symbol is not None and (not isinstance(symbol, str) or symbol not in self.books):
                return self._reject(name, "symbol: unknown symbol")
            for s, book in self.books.items():
                if symbol is None or s == symbol:
                    book.cancel_all(name)
            return None
        if kind not in ("limit", "market", "convert"):
            return self._reject(name, "action: unknown type")
        if not isinstance(symbol, str) or symbol not in self.books:
            return self._reject(name, "symbol: missing or unknown symbol")
        side, qty = action.get("side"), _as_int(action.get("qty"))
        if side not in SIDES or qty is None or qty <= 0:
            return self._reject(name, "order: invalid side or positive integer quantity")
        if kind == "convert":
            return self._convert(name, symbol, side, qty)
        price, ioc = None, False
        if kind == "limit":
            price, ioc = _as_int(action.get("price")), action.get("ioc", False)
            if price is None or price <= 0 or not isinstance(ioc, bool):
                return self._reject(name, "order: invalid price or ioc")
        if is_bot:
            if qty > self.limits["max_order_qty"]:
                return self._reject(name, "order: max_order_qty")
            if (
                kind == "limit"
                and not ioc
                and sum(len(b.open_orders(name)) for b in self.books.values()) >= self.limits["max_open_orders"]
            ):
                return self._reject(name, "order: max_open_orders")
            if not self._position_allowed(name, {symbol: qty if side == BUY else -qty}):
                return None
        self.accounts[name].orders += 1
        _, _, fills = self.books[symbol].submit(name, side, qty, price, ioc=ioc)
        for fill in fills:
            self._settle(symbol, fill)
        return None

    def _settle(self, symbol, fill):
        for name, sign, side in ((fill.buyer, 1, BUY), (fill.seller, -1, SELL)):
            account = self.accounts[name]
            account.positions[symbol] += sign * fill.qty
            account.cash -= sign * fill.price * fill.qty
            account.fills += 1
            account.volume += fill.qty
            if name in self.bots:
                oid = fill.taker_order_id if fill.aggressor == side else fill.maker_order_id
                self._bot_fills[name][symbol].append(
                    {"order_id": oid, "side": side, "price": fill.price, "qty": fill.qty}
                )
                self.fill_log[name][symbol].append([self.step, side, fill.price, fill.qty])
        self.last_price[symbol] = fill.price
        self._step_trades[symbol].append(fill)
        self.trade_log[symbol].append([self.step, fill.price, fill.qty, fill.aggressor])

    def run(self):
        previous = {s: [] for s in self.symbols}
        for step in range(self.n_steps):
            self.step = step
            self._advance_values()
            states = {
                s: MarketState(
                    step,
                    b.best_bid(),
                    b.best_ask(),
                    self.last_price[s],
                    self.reference(s),
                    self.history[s],
                    self.values[s],
                    sum(f.qty if f.aggressor == BUY else -f.qty for f in previous[s]),
                    self.activity_values[s],
                    self.n_steps,
                )
                for s, b in self.books.items()
            }
            if self.audit and self.opportunity_probe is not None:
                snapshot = self.spec.validation_observation(self.n_steps)
                for symbol, book in self.books.items():
                    snapshot["symbols"][symbol].update(
                        bids=book.depth(BUY, DEPTH_LEVELS), asks=book.depth(SELL, DEPTH_LEVELS)
                    )
                candidates = self.opportunity_probe(snapshot)
                self.opportunity_log.append({"step": step, "best": candidates[0] if candidates else None})
            for name, controller in self.bots.items():
                controller.send(self.observation(name, previous), step)
            deadline = time.monotonic() + max((c.timeout for c in self.bots.values()), default=0)
            decisions = {}
            for name, controller in self.bots.items():
                decisions[name] = controller.receive(deadline, step)
                if controller.disabled:
                    decisions[name] = []
                    for book in self.books.values():
                        book.cancel_all(name)
            for s, trader in self.background:
                actions = trader.decide(
                    states[s], self.accounts[trader.name].positions[s], self.books[s].open_orders(trader.name)
                )
                decisions[trader.name] = [{**a, "symbol": s} for a in actions]
            self._step_trades = {s: [] for s in self.symbols}
            self._bot_fills = {n: {s: [] for s in self.symbols} for n in self.bots}
            self._rejects = {n: [] for n in self.participants}
            self._conversion_fills = {n: [] for n in self.participants}
            order = sorted(
                self.participants, key=lambda n: (EventRandom(self.seed, n).at(step, "priority").random(), n)
            )
            for name in order:
                is_bot = name in self.bots
                actions = decisions.get(name, [])
                if is_bot and len(actions) > self.limits["max_orders_per_step"]:
                    self._reject(name, "actions: max_orders_per_step; extra dropped")
                    actions = actions[: self.limits["max_orders_per_step"]]
                for action in actions:
                    self._apply(name, action, is_bot=is_bot)
            previous = self._step_trades
            references = {s: self.reference(s) for s in self.symbols}
            for s, book in self.books.items():
                self.history[s].append(states[s].reference)
                self.price_log[s].append([book.best_bid(), book.best_ask(), self.last_price[s]])
                if self.reveal_fundamental:
                    self.fundamental_log[s].append(self.values[s])
                    self.activity_log[s].append(self.activity_values[s])
            for name in self.bots:
                account = self.accounts[name]
                equity = account.equity(references)
                account.peak_equity = max(account.peak_equity, equity)
                account.max_drawdown = max(account.max_drawdown, account.peak_equity - equity)
                if step % EQUITY_SAMPLE_EVERY == 0:
                    account.equity_curve.append(equity)
        return self._results()

    def _mark_prices(self):
        marks = {}
        for s in self.spec.value_order:
            basket = self.spec.dependencies[s]
            fundamental = sum(q * marks[c] for c, q in basket.items()) if basket else round(self.values[s])
            marks[s] = fundamental
        for s in self.symbols:
            if self.mark == "last" and self.last_price[s] is not None:
                marks[s] = self.last_price[s]
            elif self.mark == "mid":
                marks[s] = self.reference(s)
        return marks

    def _results(self):
        marks = self._mark_prices()
        bots = {}
        for name, controller in self.bots.items():
            a = self.accounts[name]
            bots[name] = {
                "pnl": _dollars(a.equity(marks)),
                "final_position": dict(a.positions),
                "max_drawdown": _dollars(a.max_drawdown),
                "orders": a.orders,
                "rejected": a.rejected,
                "fills": a.fills,
                "volume": a.volume,
                "conversions": a.conversions,
                "conversion_fees": _dollars(a.conversion_fees),
                "stp_intercepts": sum(b.stp_intercepts.get(name, 0) for b in self.books.values()),
                **controller.stats(),
                "reject_samples": a.reject_samples,
                "equity_curve": [_dollars(e) for e in a.equity_curve],
                "fill_log": self.fill_log[name],
            }
        background = {}
        for s, trader in self.background:
            a = self.accounts[trader.name]
            group = background.setdefault(f"{s}.{trader.kind}", {"count": 0, "pnl": 0.0, "volume": 0})
            group["count"] += 1
            group["pnl"] = round(group["pnl"] + _dollars(a.equity(marks)), 2)
            group["volume"] += a.volume
        clearing = self.accounts[CLEARING]
        log = {
            "schema": "market-multi-v1",
            "seed": self.seed,
            "n_steps": self.n_steps,
            "rng_mode": "keyed_v1",
            "mark": self.mark,
            "mark_price": marks,
            "initial_reference": self.initial_reference,
            "bots": bots,
            "background": background,
            "prices": self.price_log,
            "trades": self.trade_log,
            "conversions": self.conversion_log,
            "rejects": self.reject_log,
            "clearing": {"cash_ticks": clearing.cash, "positions": dict(clearing.positions)},
        }
        if self.audit:
            accounts = {
                n: {"cash_ticks": a.cash, "positions": dict(a.positions), "pnl_ticks": a.equity(marks)}
                for n, a in self.accounts.items()
            }
            log["opportunities"] = self.opportunity_log
            log["audit"] = {
                "accounts": accounts,
                "cash_ticks": sum(a.cash for a in self.accounts.values()),
                "positions": {s: sum(a.positions[s] for a in self.accounts.values()) for s in self.symbols},
                "pnl_ticks": sum(a.equity(marks) for a in self.accounts.values()),
            }
        if self.reveal_fundamental:
            log.update(
                fundamental=self.fundamental_log,
                activity=self.activity_log,
                n_jumps={s: p.n_jumps for s, p in self.fundamentals.items()},
            )
        return log
