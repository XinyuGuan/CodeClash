"""Latent fundamental value of the traded asset.

Mean-reverting (discrete Ornstein-Uhlenbeck) process with Poisson-arriving jumps.
Values are floats in ticks; the long-run mean is drawn per trading day so that it
cannot be memorized across days.
"""

import math
import random


class FundamentalValue:
    def __init__(
        self,
        rng: random.Random,
        *,
        mean_range: tuple[float, float] = (8_000.0, 12_000.0),
        kappa: float = 0.005,
        sigma: float = 2.0,
        jump_prob: float = 0.002,
        jump_sd: float = 60.0,
    ) -> None:
        self._rng = rng
        self.mean = rng.uniform(*mean_range)
        self.kappa = kappa
        self.sigma = sigma
        self.jump_prob = jump_prob
        """Per-step jump probability (Bernoulli approximation of a Poisson process)."""
        self.jump_sd = jump_sd
        self.value = self.mean
        self.n_jumps = 0

    def step(self, activity: float = 1.0) -> float:
        """Advance one step. `activity` scales the diffusion variance and the jump rate."""
        rng = self._rng
        self.value += self.kappa * (self.mean - self.value) + self.sigma * math.sqrt(activity) * rng.gauss(0.0, 1.0)
        if rng.random() < self.jump_prob * activity:
            self.value += rng.gauss(0.0, self.jump_sd)
            self.n_jumps += 1
        self.value = max(self.value, 1.0)
        return self.value


class Activity:
    """Latent market activity: the rate of information arrival, a mean-one log-Ornstein-Uhlenbeck process.

    Under the mixture-of-distributions hypothesis (Clark, 1973) volatility and volume share one latent
    driver. It scales the fundamental's diffusion and jump rate and the noise traders' order rate, which
    produces persistent volatility clustering and a volume-volatility correlation. `sd=0` switches it off.
    """

    def __init__(self, rng: random.Random, *, sd: float = 0.0, half_life: float = 200.0) -> None:
        self._rng = rng
        self.sd = sd
        self.persistence = 0.5 ** (1 / half_life)
        self._x = rng.gauss(0.0, sd) if sd > 0 else 0.0  # start in the stationary distribution
        self.value = math.exp(self._x - sd**2 / 2)

    def step(self) -> float:
        if self.sd > 0:
            shock = self.sd * math.sqrt(1 - self.persistence**2) * self._rng.gauss(0.0, 1.0)
            self._x = self.persistence * self._x + shock
            self.value = math.exp(self._x - self.sd**2 / 2)
        return self.value
