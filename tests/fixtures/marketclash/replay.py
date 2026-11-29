"""Replay deterministic policies against either migration source or destination.

Usage: python replay.py ARENA SCENARIOS_JSON OUTPUT_JSON
Only the standard library is required; no model, Docker, or network calls.
"""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path


class Bot:
    timeout = 1
    disabled = False

    def __init__(self, policy):
        self.policy = policy
        self.decisions = 0

    def send(self, observation, step):
        self.observation = observation
        self.decisions += 1

    def receive(self, *args):
        return self.policy(self.observation)

    def stats(self):
        return dict(decisions=self.decisions, timeouts=0, skipped_steps=0,
                    errors=0, disabled=False, error_samples=[])


def replay(arena, scenarios):
    sys.path.insert(0, str(arena / "runtime"))
    sys.path.insert(0, str(arena / "multi_baselines"))
    from market.multi_asset import MultiAssetTradingDay
    from market.simulation import TradingDay
    from multi_asset_strategy import Arbitrage, Momentum, market_maker

    results = {}
    for case in scenarios["cases"]:
        params = scenarios["markets"][case["market"]]
        if "symbols" in params:
            policies = {"maker": market_maker, "arbitrage": Arbitrage().on_step,
                        "momentum": Momentum().on_step, "idle": lambda obs: []}
            engine = MultiAssetTradingDay
            extra = {"audit": True}
        else:
            policies = {}
            for name in ("inventory_mm", "momentum", "mean_reversion", "noop"):
                spec = importlib.util.spec_from_file_location(name, arena / "baselines" / (name + ".py"))
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                policies[name] = module.on_step
            engine = TradingDay
            extra = {"rng_mode": case["rng_mode"]}
        result = engine(
            {name: Bot(policy) for name, policy in policies.items()},
            seed=case["seed"], n_steps=case["steps"], mark=case["mark"],
            market_params=params, reveal_fundamental=True, **extra,
        ).run()
        raw = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
        results[case["id"]] = {
            "full_log_sha256": hashlib.sha256(raw).hexdigest(),
            "pnl": {name: record["pnl"] for name, record in result["bots"].items()},
            "fills": {name: record["fills"] for name, record in result["bots"].items()},
        }
    return results


if __name__ == "__main__":
    arena, scenarios, output = map(Path, sys.argv[1:])
    output.write_text(json.dumps(replay(arena, json.loads(scenarios.read_text())), indent=2) + "\n")
