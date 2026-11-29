"""Background (non-LLM) traders.

Every trader returns actions in the same format as submitted bots (see README.md), so the
simulation applies them through one code path. Each trader owns a private RNG.
"""

import random
from dataclasses import dataclass

from market.orderbook import BUY, SELL, Order
from market.random_inputs import EventRandom

PROTECTION_TICKS = 20
"""Background "market" orders are immediate-or-cancel limits this far through the reference price, so
they are never filled against a far-away quote that is left alone on one side of a thin book."""


def protected_order(side: str, qty: int, limit_price: float) -> dict:
    """Immediate-or-cancel limit order: trades up to `limit_price`, the rest is dropped."""
    price = max(int(limit_price) if side == BUY else -int(-limit_price), 1)
    return {"type": "limit", "side": side, "price": price, "qty": qty, "ioc": True}


def protected_market_order(side: str, qty: int, reference: int) -> dict:
    return protected_order(side, qty, reference + PROTECTION_TICKS if side == BUY else reference - PROTECTION_TICKS)


@dataclass
class MarketState:
    """Start-of-step market snapshot shared by all background traders."""

    step: int
    best_bid: int | None
    best_ask: int | None
    last_price: int | None
    reference: int
    """Mid price if both sides are quoted, else last trade, else the opening reference."""
    history: list[int]
    """Reference price at the start of each previous step."""
    fundamental: float
    """True latent value. Only informed/fundamental traders may look at it."""
    flow: int = 0
    """Net aggressive volume of the previous step: shares bought by takers minus shares sold."""
    activity: float = 1.0
    """Latent market activity (mean one); scales how often noise traders act."""
    n_steps: int = 0
    """Steps in the day."""


class BackgroundTrader:
    kind: str = "base"

    def __init__(self, name: str, rng: random.Random) -> None:
        self.name = name
        self.rng = rng

    def random_input(self, step: int, event: str):
        return self.rng.at(step, event) if isinstance(self.rng, EventRandom) else self.rng

    def decide(self, state: MarketState, position: int, open_orders: list[Order]) -> list[dict]:
        raise NotImplementedError


class NoiseTrader(BackgroundTrader):
    """Zero-intelligence trader (Gode & Sunder, 1993): random side, price and size.

    With `replenish` = alpha > 0, after a step with net taker flow a limit order is, with probability
    alpha, a replenishing order: it goes to the side the takers consumed (an ask after net buying) and
    rests 1 to `max_offset` ticks from the reference (Mastromatteo, Toth & Bouchaud, 2014). With
    `replenish_random_side` its side is random instead (a control drawing the same random numbers).
    """

    kind = "noise"

    def __init__(
        self,
        name,
        rng,
        *,
        rate=0.3,
        max_offset=20,
        max_qty=3,
        max_open=5,
        market_prob=0.1,
        replenish=0.0,
        replenish_random_side=False,
    ):
        super().__init__(name, rng)
        self.rate = rate
        self.max_offset = max_offset
        self.max_qty = max_qty
        self.max_open = max_open
        self.market_prob = market_prob
        self.replenish = replenish
        self.replenish_random_side = replenish_random_side

    def decide(self, state, position, open_orders):
        if self.random_input(state.step, "activation").random() > self.rate * state.activity:
            return []
        actions = []
        if len(open_orders) >= self.max_open:
            actions.append({"type": "cancel", "order_id": open_orders[0].order_id})
        side = BUY if self.random_input(state.step, "side").random() < 0.5 else SELL
        qty = self.random_input(state.step, "order_size").randint(1, self.max_qty)
        if self.random_input(state.step, "order_type").random() < self.market_prob:
            actions.append(protected_market_order(side, qty, state.reference))
        elif (
            self.replenish > 0
            and state.flow != 0
            and self.random_input(state.step, "replenish").random() < self.replenish
        ):
            random_side = BUY if self.random_input(state.step, "replenish_side").random() < 0.5 else SELL
            consumed = SELL if state.flow > 0 else BUY
            side = random_side if self.replenish_random_side else consumed
            offset = self.random_input(state.step, "replenish_offset").randint(1, self.max_offset)
            price = state.reference + offset if side == SELL else state.reference - offset
            actions.append({"type": "limit", "side": side, "price": max(price, 1), "qty": qty})
        else:
            price = state.reference + self.random_input(state.step, "limit_offset").randint(
                -self.max_offset, self.max_offset
            )
            actions.append({"type": "limit", "side": side, "price": max(price, 1), "qty": qty})
        return actions


class MarketMaker(BackgroundTrader):
    """Quotes both sides around the reference price, skewed against its inventory.

    With `flow_impact` > 0 it also learns from order flow, as dealers do in Kyle (1985) and Glosten &
    Milgrom (1985): net taker buying suggests informed buying, so the quotes move up by `flow_impact`
    ticks per share of recent net flow (an exponential average with half-life `flow_half_life` steps).

    With `value_weight` > 0 it anchors on value instead of only the mid: the quote center moves towards
    its own estimate of the fundamental (the true value plus Gaussian noise of `value_noise_sd` ticks,
    redrawn at each requote). Dealers see the whole order flow and are among the best-informed
    participants about short-term value; quotes that only chase the mid feed back into trends.

    With `belief_impact` > 0 it anchors on its own belief about value instead of the mid (Madhavan,
    Richardson & Roomans, 1997). The belief starts at the opening reference price and moves at every
    step by `belief_impact` ticks per share of unexpected net taker flow: the previous step's flow
    minus `flow_persistence` times the flow of the step before it (an AR(1) forecast). Predictable flow
    leaves the quotes in place.
    """

    kind = "mm"

    def __init__(
        self,
        name,
        rng,
        *,
        half_spread=4,
        size=5,
        requote_every=5,
        skew=0.2,
        flow_impact=0.0,
        flow_half_life=10.0,
        value_weight=0.0,
        value_noise_sd=5.0,
        belief_impact=0.0,
        flow_persistence=0.0,
    ):
        super().__init__(name, rng)
        self.half_spread = half_spread
        self.size = size
        self.requote_every = requote_every
        self.skew = skew
        self.flow_impact = flow_impact
        self.flow_weight = 1 - 0.5 ** (1 / flow_half_life)
        self.flow = 0.0
        self.value_weight = value_weight
        self.value_noise_sd = value_noise_sd
        self.belief_impact = belief_impact
        self.flow_persistence = flow_persistence
        self.belief: float | None = None
        self.last_flow = 0
        self.offset = self.random_input(-1, "quote_offset").randrange(requote_every)

    def decide(self, state, position, open_orders):
        self.flow += self.flow_weight * (state.flow - self.flow)
        if self.belief_impact > 0:
            if self.belief is None:
                self.belief = float(state.reference)
            surprise = state.flow - self.flow_persistence * self.last_flow
            self.belief += self.belief_impact * surprise
            self.last_flow = state.flow
        if state.step % self.requote_every != self.offset:
            return []
        anchor = state.reference if self.belief is None else self.belief
        if self.value_weight > 0:
            estimate = state.fundamental + self.random_input(state.step, "observation_noise").gauss(
                0.0, self.value_noise_sd
            )
            anchor = (1 - self.value_weight) * state.reference + self.value_weight * estimate
        center = round(anchor + self.flow_impact * self.flow) - round(self.skew * position)
        return [
            {"type": "cancel_all"},
            {"type": "limit", "side": BUY, "price": max(center - self.half_spread, 1), "qty": self.size},
            {"type": "limit", "side": SELL, "price": center + self.half_spread, "qty": self.size},
        ]


class MomentumTrader(BackgroundTrader):
    """Trades in the direction of the recent price move."""

    kind = "momentum"

    def __init__(self, name, rng, *, window=20, threshold=8, rate=0.2, qty=2):
        super().__init__(name, rng)
        self.window = window
        self.threshold = threshold
        self.rate = rate
        self.qty = qty

    def decide(self, state, position, open_orders):
        if len(state.history) < self.window or self.random_input(state.step, "activation").random() > self.rate:
            return []
        move = state.reference - state.history[-self.window]
        if move > self.threshold:
            return [protected_market_order(BUY, self.qty, state.reference)]
        if move < -self.threshold:
            return [protected_market_order(SELL, self.qty, state.reference)]
        return []


class FundamentalTrader(BackgroundTrader):
    """Observes a noisy estimate of the fundamental; takes mispriced quotes, else rests passively.

    By default it uses each noisy observation on its own. With `learn` it keeps a Kalman estimate under
    the fundamental's mean-reverting model, as ABIDES's value agents do: the daily mean is the opening
    reference price, `kappa`, `sigma`, `jump_prob` and `jump_sd` must match the market's fundamental,
    and the per-step variance includes the jumps. With `value_at_close` (the default when learning) it
    values the asset at the expected closing fundamental, at which positions are marked.
    """

    kind = "fundamental"

    def __init__(
        self,
        name,
        rng,
        *,
        noise_sd=30.0,
        margin=6,
        rate=0.2,
        qty=2,
        learn=False,
        value_at_close=True,
        kappa=0.005,
        sigma=2.0,
        jump_prob=0.002,
        jump_sd=60.0,
    ):
        super().__init__(name, rng)
        self.noise_sd = noise_sd
        self.margin = margin
        self.rate = rate
        self.qty = qty
        self.learn = learn
        self.value_at_close = value_at_close
        self.kappa = kappa
        self.step_variance = sigma**2 + jump_prob * jump_sd**2
        self.mean: float | None = None
        self.estimate = 0.0
        self.variance = 0.0
        self.updated = 0

    def _valuation(self, state: MarketState, observation: float) -> float:
        """Kalman update of the estimate with one observation (ABIDES ValueAgent.updateEstimates)."""
        elapsed = state.step - self.updated
        keep = (1 - self.kappa) ** elapsed
        prior = (1 - keep) * self.mean + keep * self.estimate
        # Variance added over `elapsed` steps; at kappa = 0 (a random walk) the sum is just `elapsed`.
        added = (1 - keep**2) / (1 - (1 - self.kappa) ** 2) if self.kappa > 0 else elapsed
        prior_variance = keep**2 * self.variance + added * self.step_variance
        noise = self.noise_sd**2
        self.estimate = (noise * prior + prior_variance * observation) / (noise + prior_variance)
        self.variance = noise * prior_variance / (noise + prior_variance)
        self.updated = state.step
        if not self.value_at_close:
            return self.estimate
        remaining = (1 - self.kappa) ** max(state.n_steps - 1 - state.step, 0)
        return self.mean + (self.estimate - self.mean) * remaining

    def decide(self, state, position, open_orders):
        if self.learn and self.mean is None:
            self.mean = self.estimate = float(state.reference)  # the fundamental opens at its mean
        if self.random_input(state.step, "activation").random() > self.rate:
            return []
        observation = state.fundamental + self.random_input(state.step, "observation_noise").gauss(0.0, self.noise_sd)
        estimate = round(self._valuation(state, observation) if self.learn else observation)
        actions = [{"type": "cancel_all"}] if open_orders else []
        if state.best_ask is not None and state.best_ask < estimate - self.margin:
            actions.append({"type": "limit", "side": BUY, "price": state.best_ask, "qty": self.qty})
        elif state.best_bid is not None and state.best_bid > estimate + self.margin:
            actions.append({"type": "limit", "side": SELL, "price": state.best_bid, "qty": self.qty})
        elif self.random_input(state.step, "passive_side").random() < 0.5:
            actions.append({"type": "limit", "side": BUY, "price": max(estimate - self.margin, 1), "qty": self.qty})
        else:
            actions.append({"type": "limit", "side": SELL, "price": estimate + self.margin, "qty": self.qty})
        return actions


class InformedTrader(BackgroundTrader):
    """Sees the true fundamental and only trades when the market is clearly mispriced.

    Takes liquidity with immediate-or-cancel limits at the value minus (plus) its margin, so it never
    pays more than it believes the asset is worth.
    """

    kind = "informed"

    def __init__(self, name, rng, *, margin=10, rate=0.1, qty=3):
        super().__init__(name, rng)
        self.margin = margin
        self.rate = rate
        self.qty = qty

    def decide(self, state, position, open_orders):
        if self.random_input(state.step, "activation").random() > self.rate:
            return []
        value = state.fundamental
        if state.best_ask is not None and state.best_ask < value - self.margin:
            return [protected_order(BUY, self.qty, value - self.margin)]
        if state.best_bid is not None and state.best_bid > value + self.margin:
            return [protected_order(SELL, self.qty, value + self.margin)]
        return []


class InstitutionalTrader(BackgroundTrader):
    """Liquidity trader that splits parent orders into child orders (Lillo, Mike & Farmer, 2005).

    It always works one parent order, whose side is random and independent of prices and of the
    fundamental. The size follows a discrete Pareto law, P(size > x) = (x / min_size) ** -tail, capped at
    max_size. At each step it sends a one-share child order with probability `child_rate`, as a
    protected market order, and starts the next parent order once one is done.

    With `shuffle_sides`, every child order takes a fresh random side instead: a control with the same
    volume and no persistence. Both variants draw the same random numbers, so their schedules match.
    """

    kind = "institution"

    def __init__(self, name, rng, *, min_size=5, max_size=450, tail=1.5, child_rate=0.25, shuffle_sides=False):
        super().__init__(name, rng)
        self.min_size = min_size
        self.max_size = max_size
        self.tail = tail
        self.child_rate = child_rate
        self.shuffle_sides = shuffle_sides
        self.remaining = 0
        self.side = BUY

    def decide(self, state, position, open_orders):
        if self.remaining == 0:
            self.remaining = min(
                int(self.min_size * (1 - self.random_input(state.step, "parent_size").random()) ** (-1 / self.tail)),
                self.max_size,
            )
            self.side = BUY if self.random_input(state.step, "side").random() < 0.5 else SELL
        if self.random_input(state.step, "activation").random() > self.child_rate:
            return []
        fresh = BUY if self.random_input(state.step, "child_side").random() < 0.5 else SELL
        self.remaining -= 1
        return [protected_market_order(fresh if self.shuffle_sides else self.side, 1, state.reference)]


TRADER_TYPES: dict[str, type[BackgroundTrader]] = {
    cls.kind: cls
    for cls in (NoiseTrader, MarketMaker, MomentumTrader, FundamentalTrader, InformedTrader, InstitutionalTrader)
}

DEFAULT_BACKGROUND = "noise=10,mm=2,momentum=3,fundamental=5,informed=1"


def parse_background_spec(spec: str) -> dict[str, int]:
    """Parse e.g. "noise=10,mm=2" into {"noise": 10, "mm": 2}."""
    counts: dict[str, int] = {}
    for part in filter(None, (p.strip() for p in spec.split(","))):
        kind, _, count = part.partition("=")
        if kind not in TRADER_TYPES:
            raise ValueError(f"Unknown background trader type {kind!r}; choose from {sorted(TRADER_TYPES)}")
        counts[kind] = int(count)
    return counts


def build_background(
    spec: str, seed: int, params: dict[str, dict] | None = None, *, rng_mode: str = "legacy"
) -> list[BackgroundTrader]:
    """`params` maps a trader type to keyword arguments for its constructor."""
    if rng_mode not in ("legacy", "keyed_v1"):
        raise ValueError(f"Unknown rng_mode: {rng_mode}")
    params = params or {}
    unknown = set(params) - set(TRADER_TYPES)
    if unknown:
        raise ValueError(f"Unknown background trader type(s) in params: {sorted(unknown)}")
    traders = []
    for kind, count in parse_background_spec(spec).items():
        for i in range(count):
            name = f"{kind}{i}"
            rng = random.Random(f"{seed}:bg:{name}") if rng_mode == "legacy" else EventRandom(seed, name)
            traders.append(TRADER_TYPES[kind](name, rng, **params.get(kind, {})))
    return traders
