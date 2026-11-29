"""Limit order book with price-time priority matching (continuous double auction).

Prices and quantities are integers. Prices are in ticks (1 tick = $0.01).
"""

import bisect
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

BUY = "buy"
SELL = "sell"
SIDES = (BUY, SELL)


@dataclass
class Order:
    order_id: int
    owner: str
    side: str
    price: int
    qty: int


@dataclass
class Fill:
    price: int
    qty: int
    buyer: str
    seller: str
    aggressor: str
    """Side of the incoming (taker) order."""
    maker_order_id: int
    taker_order_id: int


class OrderBook:
    def __init__(self, id_allocator: Callable[[], int] | None = None) -> None:
        self._levels: dict[str, dict[int, deque[Order]]] = {BUY: {}, SELL: {}}
        self._prices: dict[str, list[int]] = {BUY: [], SELL: []}
        """Sorted ascending. Best bid is the last bid price, best ask is the first ask price."""
        self._orders: dict[int, Order] = {}
        self._by_owner: dict[str, set[int]] = {}
        self._next_id = 1
        self._id_allocator = id_allocator
        self.stp_intercepts: dict[str, int] = {}
        """Number of incoming orders cut short by self-trade prevention, per owner."""

    # --- Queries ---

    def best_bid(self) -> int | None:
        return self._prices[BUY][-1] if self._prices[BUY] else None

    def best_ask(self) -> int | None:
        return self._prices[SELL][0] if self._prices[SELL] else None

    def depth(self, side: str, levels: int = 5) -> list[list[int]]:
        """Aggregated [price, qty] levels, best first."""
        prices = self._prices[side]
        chosen = list(reversed(prices[-levels:])) if side == BUY else prices[:levels]
        return [[p, sum(o.qty for o in self._levels[side][p])] for p in chosen]

    def open_orders(self, owner: str) -> list[Order]:
        return [self._orders[i] for i in sorted(self._by_owner.get(owner, ()))]

    def get(self, order_id: int) -> Order | None:
        return self._orders.get(order_id)

    # --- Mutations ---

    def submit(
        self, owner: str, side: str, qty: int, price: int | None = None, *, ioc: bool = False
    ) -> tuple[int, Order | None, list[Fill]]:
        """Submit a limit order (`price` given) or a market order (`price=None`).

        Returns (order id, resting order or None, fills). Unfilled market quantity is dropped, and so
        is unfilled quantity of an immediate-or-cancel (`ioc`) limit order.
        Self-trade prevention uses cancel-newest: if the incoming order would trade against a
        resting order of the same owner, the rest of the incoming order is cancelled.
        """
        if self._id_allocator is None:
            order_id = self._next_id
            self._next_id += 1
        else:
            order_id = self._id_allocator()
        opposite = SELL if side == BUY else BUY
        fills: list[Fill] = []
        remaining = qty
        while remaining > 0 and self._prices[opposite]:
            best = self._prices[opposite][0] if opposite == SELL else self._prices[opposite][-1]
            if price is not None and (best > price if side == BUY else best < price):
                break
            maker = self._levels[opposite][best][0]
            if maker.owner == owner:
                self.stp_intercepts[owner] = self.stp_intercepts.get(owner, 0) + 1
                return order_id, None, fills
            traded = min(remaining, maker.qty)
            fills.append(
                Fill(
                    price=maker.price,
                    qty=traded,
                    buyer=owner if side == BUY else maker.owner,
                    seller=maker.owner if side == BUY else owner,
                    aggressor=side,
                    maker_order_id=maker.order_id,
                    taker_order_id=order_id,
                )
            )
            maker.qty -= traded
            remaining -= traded
            if maker.qty == 0:
                self._remove(maker)
        if remaining > 0 and price is not None and not ioc:
            order = Order(order_id=order_id, owner=owner, side=side, price=price, qty=remaining)
            self._insert(order)
            return order_id, order, fills
        return order_id, None, fills

    def cancel(self, owner: str, order_id: int) -> bool:
        order = self._orders.get(order_id)
        if order is None or order.owner != owner:
            return False
        self._remove(order)
        return True

    def cancel_all(self, owner: str) -> int:
        ids = list(self._by_owner.get(owner, ()))
        for order_id in ids:
            self._remove(self._orders[order_id])
        return len(ids)

    # --- Internals ---

    def _insert(self, order: Order) -> None:
        levels = self._levels[order.side]
        if order.price not in levels:
            levels[order.price] = deque()
            bisect.insort(self._prices[order.side], order.price)
        levels[order.price].append(order)
        self._orders[order.order_id] = order
        self._by_owner.setdefault(order.owner, set()).add(order.order_id)

    def _remove(self, order: Order) -> None:
        queue = self._levels[order.side][order.price]
        if queue[0] is order:
            queue.popleft()
        else:
            queue.remove(order)
        if not queue:
            del self._levels[order.side][order.price]
            prices = self._prices[order.side]
            del prices[bisect.bisect_left(prices, order.price)]
        del self._orders[order.order_id]
        self._by_owner[order.owner].discard(order.order_id)
